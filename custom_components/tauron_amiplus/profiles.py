"""Read each report once and align balances to measured hours."""

import asyncio
from collections import defaultdict
from datetime import date

from aiohttp import ClientError

from .client import ReportUnavailable
from .model import (
    DAY,
    HOUR,
    Value,
    aligned_balance,
    anniversary,
    hourly,
    midnight,
    month_end,
    number,
    range_parts,
    reading,
    slice_profile,
    summary,
)


class Reports:
    def __init__(self, portal):
        self.portal = portal
        self.cache = {}
        self.deadline = None
        self.errors = set()
        self.error_reasons = {}
        self.year_retry_available = True
        self.balance_ranges = {}
        self.tail_balance = None

    async def profile(self, kind, day, direction):
        start = end = day
        if kind == "month":
            start, end = day.replace(day=1), month_end(day)
        elif kind == "year":
            start, end = date(day.year, 1, 1), date(day.year, 12, 31)
        key = (kind, start, direction)
        if key not in self.cache:
            while True:
                try:
                    async with asyncio.timeout_at(self.deadline):
                        result = await self.portal.profile(kind, start, end, direction)
                    break
                except (ReportUnavailable, ClientError, TimeoutError) as err:
                    reason = type(err).__name__
                    if isinstance(err, ReportUnavailable) and str(err) in {
                        "HTTP 500",
                        "HTTP 502",
                        "HTTP 503",
                        "HTTP 504",
                    }:
                        reason = str(err)
                    time_left = (
                        self.deadline is None
                        or self.deadline - asyncio.get_running_loop().time() >= 15
                    )
                    if kind == "year" and self.year_retry_available and time_left:
                        self.year_retry_available = False
                        continue
                    self.errors.add(key)
                    self.error_reasons[key] = reason
                    result = {}
                    break
            self.cache[key] = result
        return self.cache[key]

    async def period(self, start, end, direction):
        if start > end:
            return None
        totals = defaultdict(float)
        grand_total = 0
        for kind, first, last in range_parts(start, end):
            profile = await self.profile(kind, first, direction)
            part = slice_profile(profile, kind, first, last)
            if part is None:
                return None
            grand_total += part.value
            for zone, val in part.attrs.items():
                totals[zone] += val
        return Value(
            round(grand_total, 3),
            {z: round(v, 3) for z, v in totals.items()}
            | {"data_range": f"{start} - {end}"},
        )

    async def candidates(self, today, direction):
        """Use reported dates rather than querying seven empty day charts."""
        first = today - 7 * DAY
        dates = set()
        for month in sorted({today.replace(day=1), first.replace(day=1)}, reverse=True):
            p = await self.profile("month", month, direction)
            for row in p.get("allData") or []:
                if not isinstance(row, dict) or number(row.get("Sum")) is None:
                    continue
                try:
                    day = date.fromisoformat(row["Period"])
                except (ValueError, TypeError, KeyError):
                    continue
                if first <= day <= today:
                    dates.add(day)
        if not dates:
            dates.add(today - DAY)
        return sorted(dates, reverse=True)

    async def hours(self, day, direction):
        p = await self.profile("full time", day, direction)
        return hourly(p, day), p.get("zonesName") or {}


async def snapshot(reports, today, directions, rolling, configurable):
    values = {}
    dates = {}
    periods = {}
    if rolling:
        periods["last_12_months"] = anniversary(today)
    if configurable:
        periods["configurable"] = configurable
    for direction in directions:
        try:
            async with asyncio.timeout_at(reports.deadline):
                rows = await reports.portal.readings(today - 7 * DAY, today, direction)
            values[f"{direction}_reading"] = reading(rows)
        except (ReportUnavailable, ClientError, TimeoutError):
            reports.errors.add(("reading", today, direction))
        for kind, suffix in (("month", "monthly"), ("year", "yearly")):
            p = await reports.profile(kind, today, direction)
            values[f"{direction}_{suffix}"] = summary(p)
            if p.get("tariff"):
                values.setdefault("tariff", Value(p["tariff"]))
        dates[direction] = await reports.candidates(today, direction)
        for day in dates[direction]:
            if day >= today:
                continue
            hours, names = await reports.hours(day, direction)
            if not hours:
                continue
            zones = defaultdict(float)
            for val, zone in hours.values():
                if zone:
                    zones[names.get(zone, zone)] += val
            attrs = {k: round(v, 3) for k, v in zones.items()}
            attrs.update(
                date=day.strftime("%d.%m.%Y"),
                data_range=f"{day} - {day}",
                reported_hours=len(hours),
                expected_hours=int((midnight(day + DAY) - midnight(day)) / HOUR),
            )
            values[f"{direction}_daily"] = Value(
                round(sum(x[0] for x in hours.values()), 3), attrs
            )
            if direction == "consumption":
                values["profile_date"] = Value(day)
                values["reported_hours"] = Value(len(hours))
            break
        end = max(dates[direction])
        for name, first in periods.items():
            values[f"{direction}_{name}"] = await reports.period(first, end, direction)
    if "generation" in dates:
        common_days = sorted(
            set(dates["consumption"]) & set(dates["generation"]), reverse=True
        )
        for day in common_days:
            draw, names = await reports.hours(day, "consumption")
            feed, _ = await reports.hours(day, "generation")
            matched = draw.keys() & feed.keys()
            if not matched:
                continue
            balance = aligned_balance(
                {t: draw[t] for t in matched}, {t: feed[t] for t in matched}, names
            )
            balance.attrs.update(
                data_range=f"{day} - {day}",
                reported_hours=len(matched),
                expected_hours=int((midnight(day + DAY) - midnight(day)) / HOUR),
            )
            if reports.tail_balance is None:
                reports.tail_balance = day, balance
                starts = {
                    "monthly": today.replace(day=1),
                    "yearly": today.replace(month=1, day=1),
                    **periods,
                }
                for suffix, start in starts.items():
                    if start > day:
                        continue
                    net = balance.value
                    if start < day:
                        a = await reports.period(start, day - DAY, "consumption")
                        b = await reports.period(start, day - DAY, "generation")
                        if a is None or b is None:
                            continue
                        net += a.value - b.value
                    values[f"balanced_{suffix}"] = Value(
                        round(net, 3),
                        {
                            "data_range": f"{start} - {day}",
                            "last_day_reported_hours": len(matched),
                        },
                    )
                    reports.balance_ranges[f"balanced_{suffix}"] = start
            if day < today:
                values["balanced_daily"] = balance
                break
    if "tariff" not in values and reports.portal.tariff:
        values["tariff"] = Value(reports.portal.tariff)
    return {k: v for k, v in values.items() if v is not None}
