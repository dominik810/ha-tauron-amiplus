"""Serialize portal access and keep recorder jobs outside config-entry setup."""

import asyncio
import logging
from datetime import date, datetime, timedelta

from aiohttp import ClientError, ClientOSError, ClientSSLError
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .balances import enrich, fill_archive
from .billing import ENABLED, START, billing_values
from .client import LoginDeferred, LoginRateLimited, Portal, PortalError
from .const import (
    CONF_METER_ID,
    CONF_METER_NAME,
    CONF_SHOW_12_MONTHS,
    CONF_SHOW_BALANCED,
    CONF_SHOW_BALANCED_YEAR,
    CONF_SHOW_CONFIGURABLE,
    CONF_SHOW_CONFIGURABLE_DATE,
    CONF_SHOW_GENERATION,
    CONF_STORE_STATISTICS,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    LOGIN_LIMIT_DELAYS,
    MAX_LOGINS_PER_DAY,
    MIN_LOGIN_GAP,
)
from .model import WARSAW, anniversary
from .profiles import Reports, snapshot
from .statistics import import_hours

_LOGGER = logging.getLogger(__name__)


def archive_boundary(options, today):
    """Keep the configured windows even when a report for one window fails."""
    starts = [today.replace(day=1)]
    if options.get(CONF_SHOW_BALANCED_YEAR):
        starts.append(today.replace(month=1, day=1))
    if options.get(CONF_SHOW_BALANCED):
        if options.get(CONF_SHOW_12_MONTHS):
            starts.append(anniversary(today))
        if options.get(CONF_SHOW_CONFIGURABLE) and options.get(
            CONF_SHOW_CONFIGURABLE_DATE
        ):
            starts.append(date.fromisoformat(options[CONF_SHOW_CONFIGURABLE_DATE]))
    if options.get(ENABLED):
        starts.append(date.fromisoformat(options[START]))
    return min(starts)


class Coordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry):
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=DEFAULT_UPDATE_INTERVAL,
            always_update=False,
        )
        self.entry = entry
        self.portal = Portal(hass, entry.data["username"], entry.data["password"])
        self.portal.login_guard = self._login_guard
        self.lock = asyncio.Lock()
        self.store = Store(hass, 1, f"{DOMAIN}.progress.{entry.entry_id}")
        self.progress = None
        self.import_task = self.first_task = None
        self.active = set()
        self.closed = False
        self.import_status = {}
        self.report_errors = []
        self.report_error_details = []
        self.partial_failures = 0
        self.failures = 0
        self.data = {}
        self.last_attempt_at = None
        self.last_success_at = None
        self.last_failure = None

    def _login_state(self):
        return self.progress.setdefault("login", {})

    def _login_guard(self):
        """Spend the persisted login budget, also across restarts and reloads."""
        now = datetime.now(WARSAW)
        state = self._login_state()
        logins = [
            t
            for t in state.get("attempts", [])
            if now - datetime.fromisoformat(t) < timedelta(days=1)
        ]
        wait = timedelta(0)
        if logins:
            wait = datetime.fromisoformat(logins[-1]) + MIN_LOGIN_GAP - now
        if len(logins) >= MAX_LOGINS_PER_DAY:
            wait = max(
                wait,
                datetime.fromisoformat(logins[-MAX_LOGINS_PER_DAY])
                + timedelta(days=1)
                - now,
            )
        if wait > timedelta(0):
            state["attempts"] = logins
            raise LoginDeferred(
                "Wstrzymano logowanie, aby nie przekroczyć limitu eLicznika",
                int(wait.total_seconds()) + 1,
            )
        state["attempts"] = [*logins, now.isoformat(timespec="seconds")]

    def _record_limit(self):
        """Block every login until TAURON had time to lift the limit."""
        state = self._login_state()
        hits = state.get("limit_hits", 0) + 1
        wait = LOGIN_LIMIT_DELAYS[min(hits, len(LOGIN_LIMIT_DELAYS)) - 1]
        state["limit_hits"] = hits
        state["blocked_until"] = (datetime.now(WARSAW) + wait).isoformat(
            timespec="seconds"
        )
        return int(wait.total_seconds())

    def _blocked_for(self, now):
        until = self._login_state().get("blocked_until")
        if until is None:
            return 0
        return max(0, int((datetime.fromisoformat(until) - now).total_seconds()))

    async def _async_update_data(self):
        if self.closed:
            raise asyncio.CancelledError
        task = asyncio.current_task()
        self.active.add(task)
        try:
            return await self._fetch()
        finally:
            self.active.discard(task)

    async def _fetch(self):
        opts = self.entry.options
        need_feed = any(
            opts.get(key)
            for key in (
                CONF_SHOW_GENERATION,
                CONF_SHOW_BALANCED,
                CONF_SHOW_BALANCED_YEAR,
                ENABLED,
            )
        )
        directions = ("consumption", "generation") if need_feed else ("consumption",)
        start = (
            opts.get(CONF_SHOW_CONFIGURABLE_DATE)
            if opts.get(CONF_SHOW_CONFIGURABLE)
            else None
        )
        try:
            async with self.lock:
                now = datetime.now(WARSAW)
                self.last_attempt_at = now.isoformat(timespec="seconds")
                today = now.date()
                stage = "load_progress"
                if self.progress is None:
                    self.progress = await self.store.async_load() or {}
                if blocked := self._blocked_for(now):
                    stage = "login_limit_wait"
                    raise LoginDeferred(
                        "Portal ograniczył liczbę logowań, czekam przed kolejną próbą",
                        blocked,
                    )
                stage = "portal_selection"
                async with asyncio.timeout(60):
                    await self.portal.select(self.entry.data[CONF_METER_ID])
                stage = "reports"
                reports = Reports(self.portal)
                reports.deadline = asyncio.get_running_loop().time() + 90
                data = await snapshot(
                    reports,
                    today,
                    directions,
                    opts.get(CONF_SHOW_12_MONTHS),
                    date.fromisoformat(start) if start else None,
                )
                self.report_errors = sorted(
                    {f"{kind}/{dr}" for kind, _, dr in reports.errors}
                )
                self.report_error_details = [
                    {
                        "profile": kind,
                        "period_start": str(first),
                        "direction": dr,
                        "reason": reason,
                    }
                    for (kind, first, dr), reason in sorted(
                        reports.error_reasons.items()
                    )
                ]
                if not any(k.startswith("consumption_") for k in data):
                    raise PortalError("Brak danych o poborze")
                reports.balance_ranges = {
                    key: val
                    for key, val in reports.balance_ranges.items()
                    if opts.get(
                        CONF_SHOW_BALANCED_YEAR
                        if key == "balanced_yearly"
                        else CONF_SHOW_BALANCED
                    )
                }
                data = enrich(data, reports, self.progress)
                if self._billing_enabled(data):
                    data.update(
                        billing_values(opts, self.progress.get("balances", {}), today)
                    )
                reports.deadline = None
        except (ClientError, TimeoutError, ValueError, PortalError) as err:
            message = str(err) if isinstance(err, PortalError) else type(err).__name__
            self.failures += 1
            # Most failures happen after a full login, so retry slowly.
            delay = min(1800 * 2 ** min(self.failures - 1, 4), 21600)
            if stage == "portal_selection":
                stage = self.portal.request_stage or stage
            if isinstance(err, LoginRateLimited) and self.progress is not None:
                delay = self._record_limit()
                message = f"{message}; kolejna próba za {delay // 3600} h"
                _LOGGER.warning(
                    "eLicznik ograniczył liczbę logowań. Kolejna próba za %s h",
                    delay // 3600,
                )
            elif isinstance(err, LoginDeferred):
                # No request was sent. Do not count it as a portal failure.
                self.failures -= 1
                delay = err.retry_after
            elif isinstance(err, (TimeoutError, ClientOSError)) and not isinstance(
                err, ClientSSLError
            ):
                network_delays = (120, 300, 900, 1800, 3600, 7200, 14400)
                delay = network_delays[min(self.failures, len(network_delays)) - 1]
                message = f"{type(err).__name__} ({stage})"
            self.last_failure = {
                "at": datetime.now(WARSAW).isoformat(timespec="seconds"),
                "stage": stage,
                "type": type(err).__name__,
                "retry_after_seconds": delay,
            }
            if isinstance(err, ClientOSError) and isinstance(err.errno, int):
                self.last_failure["errno"] = err.errno
                message += f" errno={err.errno}"
            if self.progress is not None:
                await self._save()
            raise UpdateFailed(message, retry_after=delay) from None
        self.last_success_at = datetime.now(WARSAW).isoformat(timespec="seconds")
        self.failures = 0
        login = self._login_state()
        login.pop("blocked_until", None)
        login.pop("limit_hits", None)
        await self._save()
        if any(kind == "year" for kind, _, _ in reports.errors):
            # Each early retry may need another login. Start at one hour.
            self.partial_failures = min(4, self.partial_failures + 1)
            self.update_interval = min(
                DEFAULT_UPDATE_INTERVAL,
                timedelta(minutes=60 * 2 ** (self.partial_failures - 1)),
            )
        else:
            self.partial_failures = 0
            self.update_interval = DEFAULT_UPDATE_INTERVAL
        if (
            opts.get(CONF_STORE_STATISTICS)
            or reports.balance_ranges
            or self._billing_enabled(data)
        ) and (self.import_task is None or self.import_task.done()):
            self.import_task = self.entry.async_create_background_task(
                self.hass,
                self._import(reports, today, data),
                "tauron-hourly-statistics",
            )
        return data

    async def _save(self):
        await self.store.async_save(self.progress)

    def _billing_enabled(self, data):
        tariff = data.get("tariff")
        return (
            self.entry.options.get(ENABLED)
            and tariff
            and str(tariff.value).upper() == "G11"
        )

    async def _import(self, reports, today, original):
        opts = self.entry.options
        meter = self.entry.data[CONF_METER_ID]
        try:
            async with self.lock:
                self.portal.can_renew = True
                if opts.get(CONF_STORE_STATISTICS):
                    self.import_status = await import_hours(
                        self.hass,
                        reports,
                        meter,
                        self.entry.data.get(CONF_METER_NAME) or meter,
                        today,
                        opts.get(CONF_SHOW_GENERATION),
                        opts.get(CONF_SHOW_BALANCED),
                        self.progress,
                        self._save,
                    )
                billing = self._billing_enabled(original)
                if reports.balance_ranges or billing:
                    start = date.fromisoformat(opts[START]) if billing else None
                    await fill_archive(
                        self.hass,
                        meter,
                        reports,
                        self.progress,
                        today,
                        start,
                        retain_from=archive_boundary(opts, today),
                    )
                    await self._save()
                    updated = enrich(original, reports, self.progress)
                    if billing:
                        updated.update(
                            billing_values(opts, self.progress["balances"], today)
                        )
                    if (
                        self.data is original
                        and original != updated
                        and self.last_update_success
                    ):
                        self.async_set_updated_data(updated)
        except ConfigEntryAuthFailed:
            self.import_status = {"error": "invalid_auth"}
            self.entry.async_start_reauth_if_available(self.hass)
        except LoginRateLimited as err:
            self.import_status = {"error": type(err).__name__}
            self._record_limit()
            await self._save()
            _LOGGER.warning("eLicznik ograniczył liczbę logowań podczas importu historii")
        except (ClientError, PortalError, TimeoutError, ValueError) as err:
            self.import_status = {"error": type(err).__name__}
            _LOGGER.warning("Nie udało się uzupełnić historii (%s)", type(err).__name__)
        except Exception:
            self.import_status = {"error": "recorder_error"}
            _LOGGER.exception("Błąd uzupełniania historii Tauron")

    async def close(self):
        self.closed = True
        tasks = {
            t
            for t in (*self.active, self.first_task, self.import_task)
            if t and not t.done()
        }
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.portal.close()
