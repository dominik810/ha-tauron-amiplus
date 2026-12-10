"""Recover hourly balance attributes from complete days, with bounded background work."""

from collections import defaultdict
from datetime import UTC, datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period

from .const import STATISTICS_DOMAIN
from .model import (
    DAY,
    HOUR,
    WARSAW,
    Value,
    aligned_balance,
    midnight,
    number,
    slice_profile,
)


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
    if missing:
        high = missing[0] + DAY
        records = await get_instance(hass).async_add_executor_job(
            recorder_days, hass, meter, max(start, high - 31 * DAY), high
        )
        for key, record in records.items():
            archive.setdefault(key, record)

    # Recheck existing billing days when newly published calendar totals differ
    # from the saved hourly net. Reuse only month profiles already in this refresh.
    corrections = []
    if billing_start is not None:
        for (kind, month, direction), profile in reports.cache.items():
            if kind != "month" or direction != "consumption":
                continue
            feed_profile = reports.cache.get(("month", month, "generation"))
            day = max(month, billing_start)
            while day < today and day.month == month.month:
                key = day.isoformat()
                row = archive.get(key)
                if row is not None and deferred.get(key, "") <= today.isoformat():
                    a = slice_profile(profile, "month", day, day)
                    b = slice_profile(feed_profile, "month", day, day)
                    if a is not None and b is not None:
                        calendar_net = round(a.value - b.value, 3)
                        hourly_net = row["sum_consumption"] + row["sum_generation"]
                        if abs(hourly_net - calendar_net) > 0.0015:
                            corrections.append((day, calendar_net))
                day += DAY
    pending = [(d, None) for d in missing if d.isoformat() not in archive]
    for day, calendar_net in (corrections + pending)[:2]:
        a, names = await reports.hours(day, "consumption")
        b, _ = await reports.hours(day, "generation")
        expected = (midnight(day + DAY) - midnight(day)) / HOUR
        key = day.isoformat()
        if len(a) == expected and (balance := aligned_balance(a, b, names)):
            archive[key] = balance.attrs
            if calendar_net is not None and abs(balance.value - calendar_net) > 0.0015:
                # Both original reports were checked. Keep the measured hours for billing.
                deferred[key] = (today + 7 * DAY).isoformat()
            else:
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
        # The background refresh may receive a value enriched before the archive
        # was corrected. Only retain breakdowns that reconcile on this pass.
        attrs = {
            k: v
            for k, v in current.attrs.items()
            if not k.endswith(("_consumption", "_generation"))
        }
        draw, feed = tail.attrs["sum_consumption"], tail.attrs["sum_generation"]

        def zone_values(attrs):
            return {
                k: v
                for k, v in attrs.items()
                if not k.startswith("sum_")
                and k.endswith(("_consumption", "_generation"))
            }

        def zones_complete(parts, entry):
            return all(
                abs(
                    sum(v for k, v in parts.items() if k.endswith("_" + direction))
                    - entry["sum_" + direction]
                )
                < 0.001
                for direction in ("consumption", "generation")
            )

        zones = defaultdict(float, zone_values(tail.attrs))
        classified = zones_complete(zones, tail.attrs)
        day = end - DAY
        while day >= start and (entry := archive.get(day.isoformat())) is not None:
            draw += entry["sum_consumption"]
            feed += entry["sum_generation"]
            parts = zone_values(entry)
            classified &= zones_complete(parts, entry)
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
