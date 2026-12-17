"""Coordinate login attempts across all meters of one eLicznik account."""

import asyncio
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from math import ceil

from homeassistant.helpers.storage import Store

from .const import DOMAIN, LOGIN_LIMIT_DELAYS, MAX_LOGINS_PER_DAY, MIN_LOGIN_GAP
from .model import WARSAW


class PortalError(Exception):
    """A temporary portal or protocol error, without account details."""


class LoginRateLimited(PortalError):
    def __init__(self, message, retry_after=0):
        super().__init__(message)
        self.retry_after = retry_after


class LoginDeferred(PortalError):
    def __init__(self, message, retry_after):
        super().__init__(message)
        self.retry_after = retry_after


def retry_seconds(value):
    """Parse both forms of HTTP Retry-After."""
    if not value:
        return 0
    try:
        if value.strip().isascii() and value.strip().isdigit():
            return min(int(value), 365 * 86400)
        when = parsedate_to_datetime(value)
        return max(0, ceil((when - datetime.now(UTC)).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        return 0


def account_key(username):
    return sha256(username.strip().casefold().encode()).hexdigest()


def account_for(hass, username):
    key = account_key(username)
    accounts = hass.data.setdefault(f"{DOMAIN}.login", {})
    if key not in accounts:
        accounts[key] = Account(hass, key)
    return accounts[key]


class Account:
    def __init__(self, hass, key):
        self.hass = hass
        self.key = key
        self.store = Store(hass, 1, f"{DOMAIN}.login.{key}", private=True)
        self.lock = asyncio.Lock()
        self.state = None
        self.setup_sessions = {}

    def handoff(self, meter, jar):
        """Pass the setup session once, only to the selected meter in this HA."""
        self.setup_sessions[meter] = jar

        def expire():
            if self.setup_sessions.get(meter) is jar:
                self.setup_sessions.pop(meter)

        self.hass.loop.call_later(300, expire)

    async def load(self):
        """Called with the account lock held. Migrate the per-entry 3.1.3 limits."""
        if self.state is not None:
            return
        saved = await self.store.async_load()
        if saved is not None:
            self.state = saved
            return
        attempts = []
        blocked = 0
        hits = 0
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            username = entry.data.get("username", "")
            if account_key(username) != self.key:
                continue
            old = Store(self.hass, 1, f"{DOMAIN}.progress.{entry.entry_id}")
            login = ((await old.async_load()) or {}).get("login", {})
            attempts.extend(
                datetime.fromisoformat(t).timestamp() for t in login.get("attempts", [])
            )
            if login.get("blocked_until"):
                old_end = datetime.fromisoformat(login["blocked_until"]).timestamp()
                count = login.get("limit_hits", 1)
                # Reconstruct the start of the old 6/12/24 hour pause, even
                # if the shorter deadline has already passed.
                extension = 6 if count == 1 else 12 if count == 2 else 0
                blocked = max(blocked, old_end + extension * 3600)
                hits = max(hits, count)
        state = {
            "attempts": sorted(attempts),
            "blocked_until": blocked,
            "limit_hits": hits,
        }
        await self.store.async_save(state)
        self.state = state

    def recent(self, now):
        return [t for t in self.state["attempts"] if t > now - 86400]

    def check(self, now):
        wait = ceil(self.state["blocked_until"] - now)
        if wait > 0:
            raise LoginDeferred("Trwa przerwa po ograniczeniu logowań eLicznika", wait)

    def login_deadline(self, attempts):
        """Earliest full login allowed by both the portal pause and local budget."""
        deadline = self.state["blocked_until"]
        if attempts:
            deadline = max(deadline, attempts[-1] + MIN_LOGIN_GAP.total_seconds())
        if len(attempts) >= MAX_LOGINS_PER_DAY:
            deadline = max(deadline, attempts[-MAX_LOGINS_PER_DAY] + 86400)
        return deadline

    async def reserve(self):
        async with self.lock:
            await self.load()
            now = datetime.now(UTC).timestamp()
            self.check(now)
            attempts = self.recent(now)
            deadline = self.login_deadline(attempts)
            if deadline > now:
                raise LoginDeferred(
                    "Wstrzymano logowanie eLicznika", ceil(deadline - now)
                )
            self.state["attempts"] = [*attempts, now]
            # Write before the first network call, including cancelled refreshes.
            await self.store.async_save(self.state)

    async def request(self, send, *args, **kwargs):
        # A concurrent meter must see a rejection before it can contact the portal.
        async with self.lock:
            await self.load()
            self.check(datetime.now(UTC).timestamp())
            try:
                reply = await send(*args, **kwargs)
            except LoginRateLimited as err:
                hits = self.state["limit_hits"] + 1
                delay = LOGIN_LIMIT_DELAYS[min(hits, len(LOGIN_LIMIT_DELAYS)) - 1]
                err.retry_after = max(int(delay.total_seconds()), err.retry_after)
                self.state.update(
                    limit_hits=hits,
                    blocked_until=datetime.now(UTC).timestamp() + err.retry_after,
                )
                await self.store.async_save(self.state)
                raise
            return reply

    async def successful_read(self):
        async with self.lock:
            if (
                self.state
                and self.state["limit_hits"]
                and self.state["blocked_until"] <= datetime.now(UTC).timestamp()
            ):
                self.state.update(limit_hits=0, blocked_until=0)
                await self.store.async_save(self.state)

    def diagnostics(self):
        if self.state is None:
            return {}
        now = datetime.now(UTC).timestamp()
        end = self.state["blocked_until"]
        deadline = self.login_deadline(self.recent(now))
        return {
            "next_login_allowed_at": datetime.fromtimestamp(deadline, WARSAW).isoformat(
                timespec="seconds"
            )
            if deadline > now
            else None,
            "attempts_last_24h": len(self.recent(now)),
            "limit_hits": self.state["limit_hits"],
            "blocked_until": datetime.fromtimestamp(end, WARSAW).isoformat(
                timespec="seconds"
            )
            if end > now
            else None,
        }
