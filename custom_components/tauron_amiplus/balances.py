"""Recover hourly balance attributes from complete days, with bounded background work."""

from collections import defaultdict
from datetime import UTC, datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period

from .const import STATISTICS_DOMAIN
from .model import DAY, HOUR, WARSAW, Value, aligned_balance, midnight, number


def recorder_days(hass, meter, start, end):
    ids = [
        f"{STATISTICS_DOMAIN}:{meter}_{dr}".lower()
        for dr in ("consumption", "generation")
    ]
    rows = statistics_during_period(
        hass, midnight(start), midnight(end), set(ids), "hour", None, {"state"}
    )
    by_day = {}
    for dr, stat_id in enumerate(ids):
        for row in rows.get(stat_id, []):
            t = row["start"]
            if isinstance(t, (int, float)):
                t = datetime.fromtimestamp(t, UTC)
            t = t.astimezone(UTC)
            v = number(row.get("state"))
            if v is not None:
                by_day.setdefault(t.astimezone(WARSAW).date(), ({}, {}))[dr][t] = (
                    v,
                    "",
                )
    result = {}
    for day, (a, b) in by_day.items():
        expected = (midnight(day + DAY) - midnight(day)) / HOUR
        if len(a) == expected and (balance := aligned_balance(a, b, {})):
            result[day.isoformat()] = balance.attrs
    return result


async def fill_archive(
    hass, meter, reports, state, today, billing_start=None, *, retain_from=None
):
    """Read at most one month from SQLite and two older day profiles per cycle."""
    archive = state.setdefault("balances", {})
    deferred = state.setdefault("retry_balance", {})
    starts = list(reports.balance_ranges.values())
    if billing_start is not None:
        starts.append(billing_start)
        end = today
        if reports.tail_balance:
            tail_day, tail = reports.tail_balance
            if (
                tail_day < today
                and tail.attrs["reported_hours"] == tail.attrs["expected_hours"]
            ):
                archive[tail_day.isoformat()] = tail.attrs
    else:
        end, _ = reports.tail_balance
    start = min(starts)
    prune_before = min(start, retain_from or start).isoformat()
    for cache in (archive, deferred):
        for key in list(cache):
            if key < prune_before:
                del cache[key]
    missing = []
    day = end - DAY
    while day >= start:
        key = day.isoformat()
        if key not in archive and deferred.get(key, "") <= today.isoformat():
            missing.append(day)
        day -= DAY
    if not missing:
        return
    high = missing[0] + DAY
    records = await get_instance(hass).async_add_executor_job(
        recorder_days, hass, meter, max(start, high - 31 * DAY), high
    )
    archive.update(records)
    for day in [d for d in missing if d.isoformat() not in archive][:2]:
        a, names = await reports.hours(day, "consumption")
        b, _ = await reports.hours(day, "generation")
        expected = (midnight(day + DAY) - midnight(day)) / HOUR
        key = day.isoformat()
        if len(a) == expected and (balance := aligned_balance(a, b, names)):
            archive[key] = balance.attrs
            deferred.pop(key, None)
        else:
            retry_days = 1 if billing_start and day >= today - 3 * DAY else 7
            deferred[key] = (today + retry_days * DAY).isoformat()


def enrich(values, reports, state):
    """Publish sign-separated hourly sums only when all source days are known."""
    result = dict(values)
    if not reports.tail_balance:
        return result
    end, tail = reports.tail_balance
    archive = state.get("balances", {})
    for key, start in reports.balance_ranges.items():
        current = result[key]
        attrs = dict(current.attrs)
        draw, feed = tail.attrs["sum_consumption"], tail.attrs["sum_generation"]

        def zone_values(attrs):
            return {
                k: v
                for k, v in attrs.items()
                if not k.startswith("sum_")
                and k.endswith(("_consumption", "_generation"))
            }

        zones = defaultdict(float, zone_values(tail.attrs))
        classified = abs(sum(zones.values()) - tail.value) < 0.001
        day = end - DAY
        while day >= start and (entry := archive.get(day.isoformat())) is not None:
            draw += entry["sum_consumption"]
            feed += entry["sum_generation"]
            parts = zone_values(entry)
            classified &= (
                abs(
                    sum(v for k, v in parts.items() if k.endswith("_consumption"))
                    - entry["sum_consumption"]
                )
                < 0.001
            )
            classified &= (
                abs(
                    sum(v for k, v in parts.items() if k.endswith("_generation"))
                    - entry["sum_generation"]
                )
                < 0.001
            )
            for k, v in parts.items():
                zones[k] += v
            day -= DAY
        complete = day < start and abs(draw + feed - current.value) < 0.002
        attrs["hourly_breakdown_complete"] = complete
        if complete:
            if classified:
                attrs.update({k: round(v, 3) for k, v in zones.items()})
            attrs.update(sum_consumption=round(draw, 3), sum_generation=round(feed, 3))
        result[key] = Value(current.value, attrs)
    return result
