"""Check the per-entry cache without network calls."""

import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, Mock

from importlib.util import find_spec

if find_spec("homeassistant") is None:
    raise unittest.SkipTest("Requires Home Assistant Core")

from custom_components.tauron_amiplus.coordinator import Coordinator


class RestartTests(unittest.IsolatedAsyncioTestCase):
    async def test_restore_scope_and_long_outage(self):
        co = object.__new__(Coordinator)
        co.scope = "current"
        co.hass = Mock()
        now = datetime.now(UTC)
        record = {
            "scope": "current",
            "at": now.isoformat(),
            "values": {
                "profile_date": ["2026-01-01", {}],
                "credit_depletion_date": ["2026-01-03", {}],
                "credit_balance": [2.4, {"complete_days": 1}],
            },
        }
        co.store = Mock()
        co.store.async_load = AsyncMock(return_value={"last_snapshot": record})
        for change in (
            {"scope": "different"},
            {"at": "bad"},
            {"at": (now + timedelta(hours=1)).isoformat()},
            {"values": {"profile_date": ["unknown", {}]}},
            {},
        ):
            co.data = {}
            co.using_cache = False
            co.store.async_load.return_value = {"last_snapshot": record | change}
            await co.restore()
            self.assertEqual(co.using_cache, not change)
            self.assertEqual(bool(co.data), not change)
        self.assertFalse(co.last_update_success)
        self.assertEqual(co.data["credit_depletion_date"].value, date(2026, 1, 3))
        self.assertEqual(co.data["credit_balance"].attrs["complete_days"], 1)
        co.data = {}
        co.store.async_load.return_value = record_store = {
            "last_snapshot": record | {"at": (now - timedelta(days=19)).isoformat()}
        }
        await co.restore()
        self.assertEqual(co.last_success_at, record_store["last_snapshot"]["at"])
        self.assertTrue(co.using_cache)
        self.assertEqual(co.data["credit_balance"].value, 2.4)
