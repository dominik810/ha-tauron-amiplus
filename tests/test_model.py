"""Run with python -m unittest discover -s tests."""

import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path

source = (
    Path(__file__).resolve().parents[1] / "custom_components/tauron_amiplus/model.py"
)
spec = importlib.util.spec_from_file_location("tauron_model", source)
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)


class ModelTest(unittest.TestCase):
    def test_dst(self):
        for day, labels in (
            (date(2026, 3, 29), [1, 2, *range(4, 25)]),
            (date(2026, 10, 25), [1, 2, 3, 3, *range(4, 25)]),
        ):
            rows = [{"Hour": h, "EC": 1} for h in labels]
            hours = m.hourly({"allData": rows}, day)
            self.assertEqual(len(hours), len(labels))
            self.assertEqual(max(hours) + m.HOUR, m.midnight(day + m.DAY))
            self.assertEqual(m.hourly({"allData": rows[:4]}, day), {})

    def test_unknown_chart_zeros_and_malformed_row(self):
        d = date(2026, 12, 4)
        p = {
            "values": [1] + [0] * 23,
            "allData": [
                None,
                {"Hour": 1, "EC": 1},
                {"Hour": 2, "EC": None},
                {"Hour": 3, "EC": 0},
            ],
        }
        self.assertEqual(
            m.hourly(p, d),
            {m.midnight(d): (1, ""), m.midnight(d) + 2 * m.HOUR: (0, "")},
        )
        self.assertFalse(m.hourly({"values": "0" * 24}, d))
        self.assertIsNone(m.reading([None]))
        self.assertNotIn(
            "S1", m.reading([{"Date": "04.12.2026 12:00:00", "C": 1, "S1": ""}]).attrs
        )

    def test_offset_iso_and_dst_letters(self):
        d = date(2026, 12, 4)
        for stamp in ("2026-12-03T23:00:00Z", "2026-12-04T01:00:00.000+01:00"):
            self.assertEqual(
                len(m.hourly({"allData": [{"Hour": 1, "Date": stamp, "EC": 2}]}, d)), 1
            )
        self.assertFalse(
            m.hourly(
                {"allData": [{"Hour": 1, "Date": "2026-12-03T05:00:00Z", "EC": 2}]}, d
            )
        )
        for n in (2, 3):
            labels = [*range(1, n + 1), f"{n}a", *range(n + 1, 25)]
            self.assertEqual(
                len(
                    m.hourly(
                        {"allData": [{"Hour": h, "EC": 0} for h in labels]},
                        date(2026, 10, 25),
                    )
                ),
                25,
            )

    def test_closed_ranges(self):
        a, b = date(2026, 5, 1), date(2026, 5, 15)
        self.assertEqual(list(m.range_parts(a, b)), [("month", a, b)])
        self.assertEqual(list(m.range_parts(b, a)), [])
        self.assertIsNone(
            m.slice_profile(
                {"allData": [{"Period": "2026-05-01", "Sum": 1}]}, "month", a, b
            )
        )

    def test_buckets(self):
        today = date(2024, 2, 29)
        self.assertEqual(m.anniversary(today), date(2023, 2, 28))
        self.assertEqual(
            list(m.range_parts(m.anniversary(today), today)),
            [
                ("month", date(2023, 2, 28), date(2023, 2, 28)),
                ("year", date(2023, 3, 1), date(2023, 12, 31)),
                ("year", date(2024, 1, 1), today),
            ],
        )
        self.assertIsNone(m.summary({"sum": 0, "allData": []}))
        self.assertIsNone(m.number("nan"))
        self.assertEqual(m.number("0"), 0)
        self.assertIsNone(
            m.slice_profile(
                {"allData": [{"Period": "2026-03", "Sum": 2}]},
                "year",
                date(2026, 1, 1),
                date(2026, 4, 1),
            )
        )

    def test_balance_alignment(self):
        self.assertIsNone(m.aligned_balance({1: (2, "1")}, {2: (0, "1")}, {}))
        b = m.aligned_balance(
            {1: (2, "1"), 2: (0, "X")}, {2: (3, "X"), 1: (0, "1")}, {}
        )
        self.assertEqual((b.value, b.attrs["sum_generation"]), (-1, -3))

    def test_partial_source_profile(self):
        profile = {"values": [0, 0.25, None] + [None] * 21, "zonesName": {"1": "T1"}}
        h = m.hourly(profile, date(2026, 12, 4))
        self.assertEqual([v[0] for v in h.values()], [0.25])
