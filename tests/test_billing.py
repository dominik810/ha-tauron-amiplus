"""Regression cases for monthly G11 settlement and forecasts."""

import json
import unittest
from datetime import date
from importlib.util import find_spec

if find_spec("homeassistant") is None:
    raise unittest.SkipTest("Requires Home Assistant")

from custom_components.tauron_amiplus import billing as b
from custom_components.tauron_amiplus.model import DAY


def days(first, count, draw, feed):
    return {
        (first + n * DAY).isoformat(): {
            "sum_consumption": draw,
            "sum_generation": -feed,
        }
        for n in range(count)
    }


class BillingTest(unittest.TestCase):
    def setUp(self):
        self.start = date(2025, 12, 1)
        self.opts = {
            b.START: self.start.isoformat(),
            b.RATIO: "0.8",
            b.BUCKETS: "2025-09=10\n2025-11=40",
        }

    def test_fifo_rounding_and_depletion(self):
        archive = days(self.start, 2, 10, 0)
        result = b.billing_values(self.opts, archive, self.start + 2 * DAY)
        bank = result["credit_balance"]
        self.assertEqual(bank.value, 30)
        self.assertEqual(
            bank.attrs["credits"],
            [{"month": "2025-11", "kwh": 30, "expires": "2026-11-30"}],
        )
        self.assertEqual(result[b.DATE_KEY].value, self.start + 4 * DAY)
        self.assertEqual(result["forecast_bill"].attrs["sample_7d_days"], 2)
        self.assertEqual(result["estimated_bill"].value, 53.65)
        self.assertEqual(result["payable_energy"].value, 0)
        result = b.billing_values(
            self.opts, days(self.start, 6, 10, 0), self.start + 6 * DAY
        )
        self.assertEqual(result["payable_energy"].value, 10)
        self.assertEqual(result[b.DATE_KEY].value, self.start + 4 * DAY)

    def test_month_closure_rounds_once_and_survives_reload(self):
        archive = days(self.start, 31, 1, 0.2)
        archive.update(days(date(2026, 1, 1), 1, 2, 0))
        opts = self.opts | {b.BUCKETS: "2024-12=45"}
        data = b.billing_values(opts, json.loads(json.dumps(archive)), date(2026, 1, 2))
        # December's unused old credits expire. Its new 6 kWh of export yield 5 kWh.
        self.assertEqual(data["credit_balance"].value, 3)
        self.assertEqual(data["billing_import"].value, 2)
        self.assertEqual(data["billing_export"].value, 0)
        self.assertEqual(data["forecast_bill"].attrs["sample_28d_days"], 28)

    def test_missing_days_do_not_reset_bank_or_create_free_energy(self):
        archive = days(self.start, 3, 4, 0)
        del archive[(self.start + DAY).isoformat()]
        data = b.billing_values(self.opts, archive, self.start + 3 * DAY)
        self.assertEqual(data["billing_import"].value, 4)
        self.assertEqual(data["estimated_bill"].attrs["missing_days"], 2)
        self.assertNotIn("forecast_bill", data)
        self.assertFalse(b.billing_values(self.opts, archive, date(2026, 1, 2)))
        self.assertFalse(b.billing_values(self.opts, {}, self.start + DAY))

    def test_round_vat_per_line_and_all_rates_override(self):
        rates = dict.fromkeys(b.RATES, b.dec(0))
        rates.update(
            sales_fee=b.dec("1.50"),
            network_fee=b.dec("1.50"),
            vat_percent=b.dec(23),
            quality_price=b.dec(".333"),
        )
        bill = b.invoice(100, 3, rates)
        self.assertEqual(bill.value, 4.93)
        self.assertEqual(bill.attrs["vat_pln"], 0.93)

    def test_invalid_seed(self):
        for seed in ("2025-11=-1", "2025-12=1", "2024-11=1", "2025-10=1\n2025-10=2"):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                b.opening_credits(seed, self.start)
        self.assertEqual(
            b.opening_credits("2025-10=2,5", self.start),
            {date(2025, 10, 1): b.dec("2.5")},
        )
