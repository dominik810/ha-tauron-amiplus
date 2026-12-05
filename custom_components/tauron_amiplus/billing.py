"""Estimate a single-zone monthly net-metering invoice from complete Warsaw days."""

from calendar import monthrange
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
import re

from .model import DAY, Value, month_end

ENABLED = "net_metering_billing"
START = "billing_start"
BUCKETS = "opening_credits"
RATIO = "credit_ratio"
RATES = {
    "energy_price": "0.50300",
    "network_price": "0.24640",
    "quality_price": "0.03320",
    "renewable_price": "0.00730",
    "cogeneration_price": "0.00300",
    "sales_fee": "8.50",
    "capacity_fee": "24.05",
    "network_fee": "10.86",
    "subscription_fee": "0.00",
    "vat_percent": "23",
}
ENERGY_KEYS = ("credit_balance", "billing_import", "billing_export", "payable_energy")
MONEY_KEYS = ("estimated_bill", "forecast_bill")
DATE_KEY = "credit_depletion_date"


def dec(value):
    return Decimal(str(value))


def rounded(value, step="0.01"):
    return value.quantize(Decimal(step), rounding=ROUND_HALF_UP)


def expiry(month):
    return month_end(month.replace(year=month.year + 1))


def opening_credits(text, start):
    """Read dated credits already reduced by the utility's ratio."""
    result = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(
            r"\s*(\d{4}-\d{2})\s*=\s*(\d{1,9}(?:[.,]\d{1,3})?)\s*", line
        )
        if not match:
            raise ValueError("credit_format")
        month = date.fromisoformat(match[1] + "-01")
        if month in result or month >= start or expiry(month) < start:
            raise ValueError("credit_month")
        result[month] = dec(match[2].replace(",", "."))
    return result


def settle(opening, month, draw, feed, ratio, close=False):
    credits = {m: v for m, v in opening.items() if expiry(m) >= month}
    if close:
        draw, feed = rounded(draw, "1"), rounded(feed, "1")
    addition = feed * ratio
    credits[month] = rounded(addition, "1") if close else addition
    remaining = draw
    for vintage in sorted(credits):
        used = min(remaining, credits[vintage])
        credits[vintage] -= used
        remaining -= used
    return {m: v for m, v in credits.items() if v}, remaining


def invoice(draw, payable, rates):
    """Round net and VAT separately for every printed invoice line."""
    quantities = {
        "energy_price": payable,
        "network_price": payable,
        "quality_price": payable,
        "renewable_price": draw,
        "cogeneration_price": draw,
        "sales_fee": 1,
        "capacity_fee": 1,
        "network_fee": 1,
        "subscription_fee": 1,
    }
    sales = distribution = tax = dec(0)
    for key, qty in quantities.items():
        net = rounded(dec(qty) * rates[key])
        vat = rounded(net * rates["vat_percent"] / 100)
        if key in ("energy_price", "sales_fee"):
            sales += net + vat
        else:
            distribution += net + vat
        tax += vat
    return Value(
        float(sales + distribution),
        {
            "sales_pln": float(sales),
            "distribution_pln": float(distribution),
            "net_pln": float(sales + distribution - tax),
            "vat_pln": float(tax),
        },
    )


def billing_values(options, archive, today):
    """Replay measured days from the invoice anchor. Stop at the first gap."""
    start = date.fromisoformat(options[START])
    current = today.replace(day=1)
    credits = opening_credits(options.get(BUCKETS, ""), start)
    ratio = dec(options[RATIO])
    rates = {key: dec(options.get(key, default)) for key, default in RATES.items()}
    draw = feed = dec(0)
    recent = []
    depleted_on = None
    opening_total = dec(0)
    day = start
    while day < today:
        row = archive.get(day.isoformat())
        if row is None:
            break
        imported, exported = dec(row["sum_consumption"]), -dec(row["sum_generation"])
        if day == current:
            opening_total = sum(v for m, v in credits.items() if expiry(m) >= current)
        previous_balance = opening_total + feed * ratio - draw
        draw += imported
        feed += exported
        if (
            day >= current
            and previous_balance > 0
            and opening_total + feed * ratio <= draw
        ):
            depleted_on = day
        recent.append((imported, exported))
        if len(recent) > 28:
            recent.pop(0)
        if day < current and day == month_end(day):
            credits, _ = settle(credits, day.replace(day=1), draw, feed, ratio, True)
            draw = feed = dec(0)
        day += DAY
    if day < current or start > current or (day == current and today > current):
        return {}
    days = (day - current).days
    attrs = {
        "period_start": current.isoformat(),
        "data_through": (day - DAY).isoformat(),
        "complete_days": days,
        "missing_days": (today - day).days,
    }
    bank, payable = settle(credits, current, draw, feed, ratio)
    balance = sum(bank.values(), dec(0))

    def kwh(n):
        return float(rounded(n, "0.001"))

    result = {
        "credit_balance": Value(
            kwh(balance),
            attrs
            | {
                "credits": [
                    {
                        "month": m.strftime("%Y-%m"),
                        "kwh": kwh(v),
                        "expires": expiry(m).isoformat(),
                    }
                    for m, v in sorted(bank.items())
                ]
            },
        ),
        "billing_import": Value(kwh(draw), attrs),
        "billing_export": Value(kwh(feed), attrs),
        "payable_energy": Value(kwh(payable), attrs),
    }

    def price(p, e):
        _, billed = settle(credits, current, p, e, ratio, True)
        return invoice(rounded(p, "1"), billed, rates)

    bill = price(draw, feed)
    result["estimated_bill"] = Value(bill.value, attrs | bill.attrs)
    if not balance and depleted_on:
        result[DATE_KEY] = Value(depleted_on, attrs | {"basis": "measured_days"})
    if not recent or (today - day).days > 2:
        return result
    if any(
        (day + offset * DAY).isoformat() in archive
        for offset in range(1, (today - day).days)
    ):
        return result
    left = monthrange(current.year, current.month)[1] - days
    scenarios = {}
    for window in (7, 28):
        sample = recent[-window:]
        avg_draw = sum(p for p, _ in sample) / len(sample)
        avg_feed = sum(e for _, e in sample) / len(sample)
        estimate = price(draw + avg_draw * left, feed + avg_feed * left)
        scenarios[f"forecast_{window}d_pln"] = estimate.value
        scenarios[f"sample_{window}d_days"] = len(sample)
        if window == 7:
            drain = avg_draw - ratio * avg_feed
            if drain > 0 and balance > 0 and balance <= left * drain:
                offset = int(
                    (balance / drain).to_integral_value(rounding=ROUND_CEILING)
                )
                result[DATE_KEY] = Value(
                    day + (offset - 1) * DAY, attrs | {"basis": "forecast"}
                )
            result["forecast_bill"] = Value(estimate.value, attrs | estimate.attrs)
    result["forecast_bill"].attrs.update(scenarios)
    return result
