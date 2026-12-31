"""Serialize portal access and keep recorder jobs outside config-entry setup."""

import asyncio
import logging
import hashlib
import json
from datetime import UTC, date, datetime, timedelta

from aiohttp import ClientError, ClientOSError, ClientSSLError
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .balances import enrich, fill_archive
from .billing import DATE_KEY, ENABLED, START, billing_values
from .client import LoginDeferred, LoginRateLimited, Portal, PortalError, ServiceDown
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
)
from .model import WARSAW, Value, anniversary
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
            always_update=True,
        )
        self.entry = entry
        self.portal = Portal(
            hass,
            entry.data["username"],
            entry.data["password"],
            entry.data[CONF_METER_ID],
        )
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
        self.using_cache = False
        self.service_status = "checking"
        self.retry_at = None
        self.scope = hashlib.sha256(
            json.dumps(
                [
                    entry.data[CONF_METER_ID],
                    entry.data["username"].strip().casefold(),
                    dict(entry.options),
                ],
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()

    def _set_status(self, status, delay=None):
        self.service_status = status
        self.retry_at = (
            datetime.fromtimestamp(
                datetime.now(UTC).timestamp() + delay, WARSAW
            ).isoformat(timespec="seconds")
            if delay
            else None
        )
        # HA suppresses listener updates on consecutive failed refreshes.
        if not self.last_update_success and not self.closed:
            self.async_update_listeners()

    async def _record_outage(self, err):
        self.progress["outage"] = {
            "until": datetime.now(UTC).timestamp() + err.retry_after,
            "maintenance": err.maintenance,
        }
        try:
            await self._save()
        except Exception as exc:
            _LOGGER.warning("Nie zapisano przerwy serwisowej (%s)", type(exc).__name__)

    async def restore(self):
        """Read a local snapshot without contacting the portal or changing its budget."""
        self.progress = await self.store.async_load() or {}
        saved = self.progress.get("last_snapshot")
        if not isinstance(saved, dict) or saved.get("scope") != self.scope:
            return
        try:
            stamp = saved["at"]
            when = datetime.fromisoformat(stamp)
            if when.tzinfo is None or when.timestamp() > datetime.now(UTC).timestamp():
                return
            data = {}
            for key, row in saved["values"].items():
                val, attrs = row
                if not isinstance(attrs, dict):
                    return
                if key in ("profile_date", DATE_KEY):
                    val = date.fromisoformat(val)
                elif key == "tariff":
                    if not isinstance(val, str):
                        return
                elif type(val) not in (float, int):
                    return
                data[key] = Value(val, attrs)
            if data:
                self.last_success_at = stamp
                self.data = data
                self.using_cache = True
                self.last_update_success = False
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
        ):
            _LOGGER.warning("Pominięto wadliwą kopię odczytu Tauron")

    async def _remember(self, data):
        self.progress["last_snapshot"] = {
            "scope": self.scope,
            "at": self.last_success_at,
            "values": {
                key: [
                    v.value.isoformat() if isinstance(v.value, date) else v.value,
                    v.attrs,
                ]
                for key, v in data.items()
            },
        }
        try:
            await self._save()
        except Exception as err:
            _LOGGER.warning(
                "Nie zapisano kopii odczytu Tauron (%s)", type(err).__name__
            )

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
                # A deferred import may already have set a block for this account.
                stage = "login_limit_wait"
                account = self.portal.account
                async with account.lock:
                    await account.load()
                    account.check(now.timestamp())
                stage = "service_wait"
                pause = self.progress.get("outage") or {}
                remaining = pause.get("until", 0) - datetime.now(UTC).timestamp()
                if remaining > 0:
                    err = ServiceDown(bool(pause.get("maintenance")))
                    err.retry_after = int(remaining) + 1
                    raise err
                self.progress.pop("outage", None)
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
                await account.successful_read()
                recovering = bool(
                    self.last_success_at
                    and now.timestamp()
                    - datetime.fromisoformat(self.last_success_at).timestamp()
                    >= 36 * 3600
                )
                self.last_success_at = datetime.now(WARSAW).isoformat(
                    timespec="seconds"
                )
                self.using_cache = False
                self.service_status = "partial" if self.report_errors else "online"
                self.retry_at = None
                await self._remember(data)
        except ConfigEntryAuthFailed:
            self.using_cache = False
            self._set_status("auth_error")
            raise
        except (ClientError, TimeoutError, ValueError, PortalError) as err:
            message = str(err) if isinstance(err, PortalError) else type(err).__name__
            self.failures += 1
            # Most failures happen after a full login, so retry slowly.
            delay = min(1800 * 2 ** min(self.failures - 1, 4), 21600)
            if stage == "portal_selection":
                stage = self.portal.request_stage or stage
            status = "connection_error"
            if isinstance(err, ServiceDown):
                delay = err.retry_after
                status = "maintenance" if err.maintenance else "unavailable_service"
                if stage != "service_wait":
                    await self._record_outage(err)
                message += f" ({stage}). Kolejna próba za {(delay + 59) // 60} min."
            elif isinstance(err, (LoginRateLimited, LoginDeferred)):
                status = (
                    "rate_limited"
                    if isinstance(err, LoginRateLimited)
                    or self.portal.account.diagnostics().get("blocked_until")
                    else "login_deferred"
                )
                if isinstance(err, LoginDeferred):
                    self.failures -= 1
                delay = err.retry_after
                message = f"{message}. Kolejna próba za {(delay + 59) // 60} min."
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
            self.using_cache = bool(self.data) and bool(self.last_success_at)
            self._set_status(status, delay)
            raise UpdateFailed(message, retry_after=delay) from None
        self.failures = 0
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
                self._import(reports, today, data, recovering),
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

    async def _import(self, reports, today, original, recovering=False):
        opts = self.entry.options
        meter = self.entry.data[CONF_METER_ID]
        try:
            async with self.lock:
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
                        recovering=recovering,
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
                    updated = enrich(original, reports, self.progress)
                    if billing:
                        updated.update(
                            billing_values(opts, self.progress["balances"], today)
                        )
                    if self.data is original and self.last_update_success:
                        await self._remember(updated)
                    else:
                        await self._save()
                    if (
                        self.data is original
                        and original != updated
                        and self.last_update_success
                    ):
                        self.async_set_updated_data(updated)
        except ConfigEntryAuthFailed:
            self.import_status = {"error": "invalid_auth"}
            self.entry.async_start_reauth_if_available(self.hass)
        except ServiceDown as err:
            self.import_status = {"error": type(err).__name__}
            await self._record_outage(err)
            self.service_status = (
                "maintenance" if err.maintenance else "unavailable_service"
            )
            self.async_update_listeners()
        except LoginRateLimited as err:
            self.import_status = {"error": type(err).__name__}
            _LOGGER.warning(
                "eLicznik ograniczył liczbę logowań podczas importu historii"
            )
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
