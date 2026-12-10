"""Regression tests requiring the same Home Assistant dependencies as the component."""

import unittest
from datetime import date
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

if find_spec("homeassistant") is None:
    raise unittest.SkipTest("Run under Home Assistant Core 2026.12.0")

from aiohttp import ClientOSError
from homeassistant.exceptions import ConfigEntryAuthFailed

from custom_components.tauron_amiplus import balances
from custom_components.tauron_amiplus import statistics as stats
from custom_components.tauron_amiplus.client import (
    LoginDeferred,
    LoginRateLimited,
    Portal,
    PortalError,
    PortalPage,
    ReportUnavailable,
)
from custom_components.tauron_amiplus.const import (
    CONST_URL_ENERGY,
    CONST_URL_LOGIN,
    CONST_URL_SERVICE,
)
from custom_components.tauron_amiplus.model import DAY, HOUR, Value, midnight
from custom_components.tauron_amiplus.profiles import Reports, snapshot

D = date(2026, 12, 5)


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    async def test_asymmetric_publication_and_branch_isolation(self):
        async def profile(kind, start, end, dr):
            days = [1, 2, 3, 4] if dr == "consumption" else [1, 2, 3]
            if kind == "month":
                return {
                    "allData": [{"Period": f"2026-12-{n:02}", "Sum": 3} for n in days],
                    "sum": len(days) * 3,
                }
            if kind == "year":
                raise ReportUnavailable("no annual report")
            return {
                "allData": [
                    {"Hour": 1, "EC": 3},
                    {"Hour": 2, "EC": 2 if dr == "consumption" else None},
                ]
            }

        portal = SimpleNamespace(
            tariff="G11", readings=AsyncMock(return_value=[]), profile=profile
        )
        reports = Reports(portal)
        values = await snapshot(reports, D, ("consumption", "generation"), False, None)
        self.assertEqual(values["consumption_daily"].attrs["date"], "04.12.2026")
        self.assertEqual(
            values["balanced_daily"].attrs["data_range"], "2026-12-03 - 2026-12-03"
        )
        self.assertEqual(values["balanced_daily"].attrs["reported_hours"], 1)
        self.assertEqual(values["consumption_monthly"].value, 12)
        self.assertEqual(values["generation_monthly"].value, 9)
        self.assertEqual(values["balanced_monthly"].value, 0)
        self.assertIn(("year", date(2026, 1, 1), "generation"), reports.errors)

    async def test_calendar_totals_share_cutoff_on_last_day_of_month(self):
        from calendar import monthrange

        today = date(2026, 5, 1)
        end = today - DAY

        async def profile(kind, start, last, direction):
            draw = direction == "consumption"
            if kind == "year":
                # April is stale in the annual chart and may also differ from the headline.
                rows = [
                    {"Period": f"2026-{m:02}", "Sum": 100 if draw else 25}
                    for m in range(1, 5)
                ]
                return {"allData": rows, "sum": 401 if draw else 100}
            if kind == "month":
                if start.month == 5:
                    return {}
                rows = [
                    {"Period": str(start.replace(day=n)), "Sum": 3 if draw else 1}
                    for n in range(1, monthrange(start.year, start.month)[1] + 1)
                ]
                return {"allData": rows, "sum": 90 if draw else 30}
            return {
                "allData": [
                    {"Hour": h, "EC": (3 if draw else 1) / 24} for h in range(1, 25)
                ]
            }

        reports = Reports(
            SimpleNamespace(
                profile=profile, readings=AsyncMock(return_value=[]), tariff=None
            )
        )
        v = await snapshot(reports, today, ("consumption", "generation"), False, None)
        self.assertEqual(v["consumption_yearly"].value, 390)
        self.assertEqual(v["generation_yearly"].value, 105)
        self.assertEqual(v["balanced_yearly"].value, 285)
        for k in ("consumption_yearly", "generation_yearly", "balanced_yearly"):
            self.assertEqual(v[k].attrs["data_range"], f"2026-01-01 - {end}")
        self.assertNotIn("balanced_monthly", v)

    async def test_archive_corrects_old_day_and_keeps_portal_readings(self):
        month = D.replace(day=1)
        days = [month + i * DAY for i in range(4)]

        def values(draw, feed):
            return {"sum_consumption": draw, "sum_generation": -feed}

        def daily(n):
            return {"allData": [{"Period": str(d), "Sum": n} for d in days]}

        async def hours(day, direction):
            self.assertEqual(day, days[0])
            n = 1 if direction == "consumption" else 0
            return {midnight(day) + h * HOUR: (n, "") for h in range(24)}, {}

        reports = SimpleNamespace(
            cache={
                ("month", month, "consumption"): daily(24),
                ("month", month, "generation"): daily(0),
            },
            balance_ranges={},
            tail_balance=None,
            hours=AsyncMock(side_effect=hours),
        )
        state = {"balances": {str(days[0]): values(20, 0), str(days[1]): values(25, 1)}}
        recorder = SimpleNamespace(
            async_add_executor_job=AsyncMock(
                return_value={str(d): values(24, 0) for d in days}
            )
        )
        with patch.object(balances, "get_instance", return_value=recorder):
            await balances.fill_archive(None, "example", reports, state, D, month)
            await balances.fill_archive(None, "example", reports, state, D, month)
        self.assertEqual(state["balances"][str(days[0])]["sum_consumption"], 24)
        self.assertEqual(state["balances"][str(days[1])], values(25, 1))
        self.assertEqual(reports.hours.await_count, 2)
        recorder.async_add_executor_job.assert_awaited_once()

    async def test_empty_new_year(self):
        async def profile(kind, start, end, dr):
            if kind == "month" and start.year == 2026:
                return {
                    "allData": [
                        {"Period": f"2026-12-{n:02}", "Sum": 1} for n in range(1, 32)
                    ],
                    "sum": 31,
                }
            if kind == "year" and start.year == 2026:
                return {
                    "allData": [
                        {"Period": f"2026-{n:02}", "Sum": 31} for n in range(1, 13)
                    ]
                }
            if kind == "full time":
                return {"allData": [{"Hour": 1, "EC": 1}]}
            return {}

        reports = Reports(
            SimpleNamespace(
                profile=profile, readings=AsyncMock(return_value=[]), tariff=None
            )
        )
        values = await snapshot(
            reports, date(2027, 1, 1), ("consumption", "generation"), True, None
        )
        self.assertEqual(values["consumption_last_12_months"].value, 372)
        self.assertTrue(
            values["balanced_last_12_months"].attrs["data_range"].endswith("2026-12-31")
        )
        self.assertNotIn("balanced_yearly", values)

    async def test_failed_generation_leaves_consumption(self):
        calls = []

        async def profile(kind, start, end, dr):
            calls.append((kind, dr))
            if dr == "generation":
                raise ReportUnavailable("unavailable")
            return {
                "allData": [{"Hour": 1, "EC": 1, "Period": "2026-12-04", "Sum": 1}],
                "sum": 1,
            }

        p = SimpleNamespace(
            profile=profile, readings=AsyncMock(return_value=[]), tariff=None
        )
        data = await snapshot(Reports(p), D, ("consumption", "generation"), False, None)
        self.assertEqual(data["consumption_daily"].value, 1)
        self.assertNotIn("generation_daily", data)
        self.assertLessEqual(calls.count(("full time", "generation")), 1)

    def test_archived_attributes_only_with_full_coverage(self):
        key = "balanced_monthly"
        r = SimpleNamespace(
            tail_balance=(D, Value(1, {"sum_consumption": 2, "sum_generation": -1})),
            balance_ranges={key: D - DAY},
        )
        data = {key: Value(3)}
        self.assertFalse(
            balances.enrich(data, r, {})[key].attrs["hourly_breakdown_complete"]
        )
        archive = {
            "balances": {str(D - DAY): {"sum_consumption": 5, "sum_generation": -3}}
        }
        attrs = balances.enrich(data, r, archive)[key].attrs
        self.assertEqual((attrs["sum_consumption"], attrs["sum_generation"]), (7, -4))

    def test_corrected_archive_clears_stale_hourly_attributes(self):
        key = "balanced_monthly"
        reports = SimpleNamespace(
            tail_balance=(
                D,
                Value(
                    0,
                    {
                        "sum_consumption": 2,
                        "sum_generation": -2,
                        "peak_consumption": 1,
                        "peak_generation": -1,
                    },
                ),
            ),
            balance_ranges={key: D - DAY},
        )
        entry = {key: Value(3, {"data_range": "example"})}
        state = {
            "balances": {
                str(D - DAY): {
                    "sum_consumption": 4,
                    "sum_generation": -1,
                    "peak_consumption": 4,
                    "peak_generation": -1,
                }
            }
        }
        original = balances.enrich(entry, reports, state)
        self.assertEqual(original[key].attrs["sum_consumption"], 6)
        self.assertNotIn("peak_consumption", original[key].attrs)
        state["balances"][str(D - DAY)]["sum_consumption"] = 5
        corrected = balances.enrich(original, reports, state)
        self.assertEqual(
            corrected[key].attrs,
            {"data_range": "example", "hourly_breakdown_complete": False},
        )

    async def test_one_annual_outage_recovers_all_four_sensors(self):
        attempts = 0

        async def profile(kind, start, end, direction):
            nonlocal attempts
            if kind == "year":
                if direction == "generation" and start.year == D.year:
                    attempts += 1
                    if attempts == 1:
                        raise TimeoutError
                rows = [
                    {"Period": f"{start.year}-{n:02}", "Sum": 30} for n in range(1, 13)
                ]
            elif kind == "month":
                from calendar import monthrange

                rows = [
                    {"Period": str(start.replace(day=n)), "Sum": 1}
                    for n in range(
                        1,
                        (
                            4
                            if start == D.replace(day=1)
                            else monthrange(start.year, start.month)[1]
                        )
                        + 1,
                    )
                ]
            else:
                return {"allData": [{"Hour": h, "EC": 1} for h in range(1, 25)]}
            return {"allData": rows, "sum": sum(r["Sum"] for r in rows)}

        portal = SimpleNamespace(
            tariff="G11", readings=AsyncMock(return_value=[]), profile=profile
        )
        reports = Reports(portal)
        data = await snapshot(reports, D, ("consumption", "generation"), True, None)
        self.assertEqual(attempts, 2)
        self.assertFalse(reports.errors)
        for key in (
            "generation_yearly",
            "generation_last_12_months",
            "balanced_yearly",
            "balanced_last_12_months",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["balanced_yearly"].value, 0)

    async def test_failed_year_keeps_archive_and_bounds_retries(self):
        from custom_components.tauron_amiplus.coordinator import archive_boundary
        from custom_components.tauron_amiplus.const import CONF_SHOW_BALANCED_YEAR

        portal = SimpleNamespace(profile=AsyncMock(side_effect=TimeoutError))
        reports = Reports(portal)
        for _ in range(2):
            self.assertEqual(await reports.profile("year", D, "generation"), {})
        self.assertEqual(portal.profile.await_count, 2)
        self.assertEqual(list(reports.error_reasons.values()), ["TimeoutError"])
        reports.balance_ranges = {"balanced_monthly": D.replace(day=1)}
        reports.tail_balance = (D.replace(day=1), Value(0))
        state = {"balances": {"2026-06-01": {}, "2025-01-01": {}}}
        await balances.fill_archive(
            None,
            "meter",
            reports,
            state,
            D,
            retain_from=archive_boundary({CONF_SHOW_BALANCED_YEAR: True}, D),
        )
        self.assertEqual(list(state["balances"]), ["2026-06-01"])


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def portal(self):
        jar = Mock()
        jar.__len__ = Mock(return_value=0)
        with patch(
            "custom_components.tauron_amiplus.client.async_create_clientsession",
            return_value=SimpleNamespace(cookie_jar=jar),
        ):
            return Portal(None, "user", "pw")

    def test_option_whitespace(self):
        html = """<option value="one" data-data='{"type":"x"}'>My <b>first</b> meter</option>"""
        self.assertEqual(PortalPage(html).meters["one"]["meter_name"], "My first meter")

    async def test_login_confirmation_and_transient_form(self):
        form = f'<form id="kc-form-login" action="{CONST_URL_LOGIN}">'
        for text, exception in (
            ("Please try again", PortalError),
            ("Invalid username or password", ConfigEntryAuthFailed),
        ):
            p = self.portal()
            p.request = AsyncMock(
                side_effect=[
                    (form, CONST_URL_LOGIN, None, 200),
                    (form + text, CONST_URL_LOGIN, None, 200),
                ]
            )
            with self.assertRaises(exception):
                await p.meters()

    async def test_selection_timeout_retries_once(self):
        p = self.portal()
        p.meters = AsyncMock(return_value={"one": {"meter_type": "X"}})
        p._request_once = AsyncMock(side_effect=[
            TimeoutError(), ("<html/>", CONST_URL_SERVICE, None, 200)])
        await p.select("one")
        self.assertTrue(p.confirmed)
        self.assertEqual(p._request_once.await_count, 2)
        self.assertFalse(p.select_retry)
        p._request_once = AsyncMock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            await p.select("one")
        self.assertEqual(p._request_once.await_count, 2)
        self.assertFalse(p.confirmed)
        self.assertFalse(p.select_retry)

    async def test_timeout_does_not_resubmit_credentials(self):
        p = self.portal()
        p.select_retry = True
        p._request_once = AsyncMock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            await p.request("POST", CONST_URL_LOGIN, data={"username":"test"})
        self.assertEqual(p.request_stage, "submit_login")
        p._request_once.assert_awaited_once()

    async def test_connection_error_during_selection(self):
        portal = self.portal()
        portal.meters = AsyncMock(return_value={"one": {"meter_type": "X"}})
        portal._request_once = AsyncMock(side_effect=[
            ClientOSError(104, "connection reset"), ("<html/>", CONST_URL_SERVICE, None, 200)
        ])
        await portal.select("one")
        self.assertTrue(portal.confirmed)
        self.assertEqual(portal._request_once.await_count, 2)
        portal.select_retry = True
        portal._request_once = AsyncMock(side_effect=ClientOSError(104, "connection reset"))
        with self.assertRaises(ClientOSError):
            await portal.request("POST", CONST_URL_LOGIN, data={"username": "test"})
        portal._request_once.assert_awaited_once()

    async def test_multiple_meters_fail_closed(self):
        p = self.portal()
        p.meters = AsyncMock(
            return_value={"one": {"meter_type": "X"}, "two": {"meter_type": "X"}}
        )
        p.request = AsyncMock(return_value=("<html/>", CONST_URL_SERVICE, None, 200))
        with self.assertRaises(PortalError):
            await p.select("one")
        with self.assertRaises(PortalError):
            await p.data(CONST_URL_ENERGY, {})
        p.request.assert_awaited_once()

    async def test_session_expiry_reselects_once(self):
        p = self.portal()
        p.meters = AsyncMock(return_value={"one": {"meter_type": "X"}})
        reply = ("<html/>", CONST_URL_SERVICE, None, 200)
        form = ('<form id="kc-form-login" action="/login">', CONST_URL_LOGIN, None, 200)
        p.request = AsyncMock(
            side_effect=[
                reply,
                form,
                reply,
                ('{"success":true,"data":[1]}', CONST_URL_ENERGY, None, 200),
            ]
        )
        await p.select("one")
        self.assertEqual(await p.data(CONST_URL_ENERGY, {}), [1])
        self.assertEqual(p.meters.await_count, 2)
        p.session.cookie_jar.clear.assert_called_once()

    async def test_login_limit_page_is_detected(self):
        p = self.portal()
        page = "<p>Przekroczono  maksymalną liczbę logowań. Spróbuj później.</p>"
        p.request = AsyncMock(return_value=(page, CONST_URL_LOGIN, None, 200))
        p._request_once = Portal._request_once.__get__(p)

        class Response:
            status = 200
            url = CONST_URL_LOGIN
            headers = {}

            async def text(self):
                return page

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        p.session = SimpleNamespace(
            request=Mock(return_value=Response()), cookie_jar=p.session.cookie_jar
        )
        with self.assertRaises(LoginRateLimited):
            await p._request_once("GET", CONST_URL_SERVICE)
        p.confirmed = True
        p.request = AsyncMock(side_effect=LoginRateLimited("limit"))
        with self.assertRaises(LoginRateLimited):
            await p.data(CONST_URL_ENERGY, {})

    async def test_guard_runs_before_login_and_blocks_quick_renewal(self):
        p = self.portal()
        p.login_guard = Mock(side_effect=LoginDeferred("wait", 60))
        p.request = AsyncMock()
        with self.assertRaises(LoginDeferred):
            await p.meters()
        p.request.assert_not_awaited()
        # A session that expires right after a login is not renewed by logging in again.
        p.login_guard = Mock()
        p.meters = AsyncMock(return_value={"one": {"meter_type": "X"}})
        p.last_login = __import__("time").monotonic()
        form = ('<form id="kc-form-login" action="/login">', CONST_URL_LOGIN, None, 200)
        p.request = AsyncMock(return_value=form)
        with self.assertRaises(PortalError):
            await p.select("one")
        p.meters.assert_awaited_once()


class LoginBudgetTests(unittest.IsolatedAsyncioTestCase):
    def coordinator(self, progress):
        from custom_components.tauron_amiplus.coordinator import Coordinator

        c = Coordinator.__new__(Coordinator)
        c.progress = progress
        return c

    def test_budget_and_gap_survive_restarts(self):
        from datetime import datetime, timedelta

        from custom_components.tauron_amiplus.model import WARSAW

        now = datetime.now(WARSAW)
        stamp = lambda m: (now - timedelta(minutes=m)).isoformat(timespec="seconds")
        c = self.coordinator({"login": {"attempts": [stamp(5)]}})
        with self.assertRaises(LoginDeferred) as ctx:
            c._login_guard()
        self.assertTrue(500 <= ctx.exception.retry_after <= 601)
        c = self.coordinator({"login": {"attempts": [stamp(m) for m in range(1500, 0, -100)]}})
        with self.assertRaises(LoginDeferred):
            c._login_guard()
        c = self.coordinator({"login": {"attempts": [stamp(2000), stamp(60)]}})
        c._login_guard()
        self.assertEqual(len(c.progress["login"]["attempts"]), 2)

    def test_limit_backoff_grows_and_persists(self):
        from datetime import datetime

        from custom_components.tauron_amiplus.model import WARSAW

        c = self.coordinator({})
        self.assertEqual(
            [c._record_limit() for _ in range(4)], [21600, 43200, 86400, 86400]
        )
        self.assertGreater(c._blocked_for(datetime.now(WARSAW)), 86000)


class StatisticsTests(unittest.IsolatedAsyncioTestCase):
    def test_zones_and_gaps(self):
        t = midnight(D)
        series = stats.series(
            {t: (0, "2")},
            {t: (5, "")},
            True,
            True,
            {"consumption": {"1": "I", "2": "II"}, "generation": {"1": "I", "2": "II"}},
        )
        self.assertEqual(series["balanced_generation_zone_2"][t], 5)
        self.assertEqual(series["generation_zone_1"][t], 0)
        data = {t: 2, t + 2 * HOUR: 3}
        rows, cursor, _, _ = stats.day_batch(data, t, 100, D, D + DAY)
        self.assertEqual((rows[-1]["sum"], cursor), (102, t + HOUR))
        rows, cursor, gaps, _ = stats.day_batch(data, cursor, 102, D, D + 8 * DAY)
        self.assertEqual([(r["start"], r["sum"]) for r in rows], [(t + 2 * HOUR, 105)])
        self.assertEqual(gaps, 22)
        self.assertEqual(cursor, midnight(D + DAY))

    async def test_empty_old_days_resume_across_restarts(self):
        db = {
            "tauron_importer:m_consumption": [{"start": midnight(D) - HOUR, "sum": 100}]
        }
        writes = []

        class Recorder:
            async def async_add_executor_job(self, fn, hass, n, key, units, fields):
                return {key: db.get(key, [])}

            async def async_block_till_done(self):
                pass

        async def hours(day, dr):
            return ({midnight(day): (5, "1")} if day == D + 5 * DAY else {}, {})

        def write(hass, meta, rows):
            writes.extend(rows)
            db[meta["statistic_id"]] = [rows[-1]]

        reports = SimpleNamespace(cache={}, errors=set(), hours=hours)
        import json

        state = {}
        with (
            patch.object(stats, "get_instance", return_value=Recorder()),
            patch.object(stats, "async_add_external_statistics", side_effect=write),
        ):
            for _ in range(3):
                await stats.import_hours(
                    None,
                    reports,
                    "m",
                    "Home",
                    D + 20 * DAY,
                    False,
                    False,
                    state,
                    AsyncMock(),
                )
                state = json.loads(json.dumps(state))
        self.assertEqual(
            [(r["start"], r["sum"]) for r in writes], [(midnight(D + 5 * DAY), 105)]
        )
        self.assertGreater(state["series"]["consumption"]["skipped_hours"], 0)
