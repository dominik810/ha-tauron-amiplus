"""Offline HA recovery with synthetic profiles and a temporary SQLite database."""

import asyncio
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "tauron_amiplus"
METER = "123_456_789"
STAT = f"tauron_importer:{METER}_consumption"
ENTRY = "01J00000000000000000000000"
RENAMED = "sensor.dom_energia_oddana"
DAY = date(2026, 12, 5)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, cls.day, 2, tzinfo=UTC).astimezone(tz)


async def run(folder):
    from homeassistant import bootstrap, config_entries, loader
    from homeassistant.components.recorder import get_instance
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import entity_registry as er
    from homeassistant.setup import async_setup_component

    hass = HomeAssistant(folder)
    hass.config.skip_pip = True
    hass.config.language = "pl"
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    assert await bootstrap.async_load_base_functionality(hass)
    assert await async_setup_component(hass, "network", {})
    from homeassistant.helpers.recorder import async_initialize_recorder

    async_initialize_recorder(hass)
    assert await async_setup_component(
        hass, "recorder", {"recorder": {"commit_interval": 0}}
    )
    rec = get_instance(hass)
    registry = er.async_get(hass)

    def identities():
        return {
            e.unique_id: [e.entity_id, e.id, e.device_id]
            for e in er.async_entries_for_config_entry(registry, ENTRY)
        }

    try:
        from custom_components.tauron_amiplus import coordinator as coord
        from custom_components.tauron_amiplus.client import Portal, ServiceDown
        from calendar import monthrange

        Clock.day = 2

        async def profile(self, kind, start, end, dr):
            k = 1 if dr == "consumption" else 0.25
            if kind == "full time":
                return {"allData": [{"Hour": h, "EC": k} for h in range(1, 25)]}
            if kind == "month":
                rows = [
                    {"Period": str(start.replace(day=n)), "Sum": 24 * k}
                    for n in range(1, monthrange(start.year, start.month)[1] + 1)
                    if start.replace(day=n) < Clock.now(UTC).date()
                ]
            else:
                rows = [
                    {
                        "Period": f"{start.year}-{n:02}",
                        "Sum": 24 * k * monthrange(start.year, n)[1],
                    }
                    for n in range(1, 13)
                ]
            return {
                "allData": rows,
                "sum": sum(row["Sum"] for row in rows),
                "tariff": "G11",
            }

        async def readings(self, start, end, dr):
            return [{"C": 700 + Clock.day, "Date": "01.12.2026 23:00:00"}]

        with (
            patch.object(Portal, "select", new_callable=AsyncMock) as select,
            patch.object(Portal, "profile", profile),
            patch.object(Portal, "readings", readings),
            patch.object(coord, "datetime", Clock),
        ):
            entry = config_entries.ConfigEntry(
                entry_id=ENTRY,
                version=3,
                minor_version=1,
                domain=DOMAIN,
                source="user",
                title="Test",
                unique_id=None,
                discovery_keys=MappingProxyType({}),
                subentries_data=(),
                data={
                    "username": "offline",
                    "password": "offline",
                    "energy_meter_id": METER,
                    "energy_meter_name": "Dom",
                    "tariff": "unknown",
                },
                options={
                    key: True
                    for key in (
                        "show_generation_sensors",
                        "show_12_months_sensors",
                        "show_balanced_sensors",
                        "show_balanced_year_sensors",
                        "store_statistics",
                    )
                }
                | {
                    "net_metering_billing": True,
                    "billing_start": "2026-12-01",
                    "opening_credits": "2026-11=10",
                    "credit_ratio": 0.8,
                },
            )
            select.side_effect = ServiceDown(False)
            Clock.day = 1
            await hass.config_entries.async_add(entry)
            await hass.async_start()
            await hass.async_block_till_done()
            co = entry.runtime_data
            await co.first_task
            ids = identities()

            def state(key):
                return hass.states.get(ids[f"tauron-{METER}-{key}"][0])

            assert len(ids) == 26, len(ids)
            assert state("service_status").state == "unavailable_service"
            assert state("last_success_at").state == "unknown"
            assert state("consumption_reading").state == "unavailable"
            assert not co.using_cache
            assert co.import_task is None
            Clock.day = 2
            select.side_effect = None
            await co.async_refresh()
            await co.import_task
            await rec.async_block_till_done()
            print("Cold start during 503 and first read OK")
            assert state("service_status").state == "online"
            assert state("profile_date").state == "2026-12-01"
            stamp = state("last_success_at").state
            assert stamp.startswith("2026-12-02")
            assert float(state("consumption_reading").state) == 702
            assert state("estimated_bill").state not in ("unknown", "unavailable")
            print("Online incl. billing", len(ids))
            Clock.day = 12
            select.side_effect = ServiceDown(True)
            assert await hass.config_entries.async_reload(ENTRY)
            await hass.async_block_till_done()
            co = entry.runtime_data
            await co.first_task
            assert co.using_cache and not co.last_update_success
            assert co.last_exception.retry_after == 10800
            assert state("service_status").state == "maintenance", state(
                "service_status"
            )
            assert state("last_success_at").state == stamp
            assert float(state("consumption_reading").state) == 702
            assert state("estimated_bill").attributes["stale"]
            assert state("profile_date").state == "2026-12-01"
            assert co.import_task is None
            before = select.await_count
            assert await hass.config_entries.async_reload(ENTRY)
            await hass.async_block_till_done()
            co = entry.runtime_data
            await co.first_task
            assert select.await_count == before and co.using_cache
            assert state("service_status").state == "maintenance"
            print("10-day cache, status and persistent pause OK")
            Clock.day = 13
            select.side_effect = TimeoutError()
            await co.async_refresh()
            assert state("service_status").state == "connection_error"
            select.side_effect = None
            for expected in [8, 3, 0]:
                await co.async_refresh()
                await co.import_task
                await rec.async_block_till_done()
                print("catchup", co.import_status)
                assert co.import_status["rows_queued"] == expected * 24 * 4
            assert state("service_status").state == "online"
            assert state("last_success_at").state != stamp
            assert not state("consumption_reading").attributes.get("cached")
            assert float(state("consumption_reading").state) == 713
            assert ids == identities()
            assert state("profile_date").state == "2026-12-12"
            assert co.import_status["oldest_pending_day"] is None
            assert co.import_status["skipped_hours"] == 0
            assert co.data["billing_import"].attrs["complete_days"] == 12
            assert co.data["billing_import"].attrs["missing_days"] == 0
            assert float(state("billing_import").state) == 216
            print("Recovery and billing OK")
    finally:
        await hass.async_stop(force=True)


with TemporaryDirectory() as folder:
    asyncio.run(run(folder))
    with sqlite3.connect(Path(folder, "home-assistant_v2.db")) as db:
        rows = db.execute(
            "select statistic_id, count(*), count(distinct start_ts), max(sum) from statistics join statistics_meta on statistics_meta.id=metadata_id where statistic_id like 'tauron_importer:%' group by statistic_id"
        ).fetchall()
        assert len(rows) == 4 and all(
            count == unique == 288 for key, count, unique, total in rows
        ), rows
        assert dict((k, v) for k, n, u, v in rows)[STAT] == 288
        print("SQLite verified: 4 x 288 distinct hours and correct sum")
