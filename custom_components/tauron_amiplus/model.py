"""Interpret eLicznik calendar profiles and hourly intervals without HA or I/O."""

from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

WARSAW = ZoneInfo("Europe/Warsaw")
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


@dataclass
class Value:
    value: object
    attrs: dict = field(default_factory=dict)


def number(raw):
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw)
    except (ValueError, TypeError):
        return None
    return val if isfinite(val) and val >= 0 else None


def reading(rows):
    candidates = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        val = number(row.get("C"))
        if val is None:
            continue
        try:
            stamp = datetime.strptime(row["Date"], "%d.%m.%Y %H:%M:%S")
        except (KeyError, ValueError, TypeError):
            continue
        candidates.append((stamp, val, row))
    if not candidates:
        return None
    _, val, row = max(candidates, key=lambda item: item[0])
    return Value(
        val,
        {k: v for k in ("S1", "S2", "S3") if (v := number(row.get(k))) is not None}
        | {"date": row["Date"]},
    )


def month_end(day):
    return day.replace(day=monthrange(day.year, day.month)[1])


def anniversary(day):
    year = day.year - 1
    return day.replace(year=year, day=min(day.day, monthrange(year, day.month)[1]))


def summary(profile):
    if not profile or not profile.get("allData"):
        return None
    total = number(profile.get("sum"))
    if total is None:
        return None
    names = profile.get("zonesName") or {}
    zones = {
        names.get(k, k): round(v, 3)
        for k, raw in (profile.get("zones") or {}).items()
        if (v := number(raw)) is not None
    }
    return Value(round(total, 3), zones)


def range_parts(start, end):
    """Only whole months may be read from the year chart."""
    day = start
    while day <= end:
        if day.day != 1 or month_end(day) > end:
            last = min(month_end(day), end)
            yield "month", day, last
        else:
            full_end = end if end == month_end(end) else end.replace(day=1) - DAY
            last = min(date(day.year, 12, 31), full_end)
            yield "year", day, last
        if last == end:
            break
        day = last + DAY


def slice_profile(profile, kind, start, end):
    if not profile or not profile.get("allData"):
        return None
    totals = defaultdict(float)
    seen = set()
    names = profile.get("zonesName") or {}
    for row in profile["allData"]:
        if not isinstance(row, dict):
            return None
        stamp = str(row.get("Period", ""))
        try:
            period = date.fromisoformat(stamp + "-01" if kind == "year" else stamp)
        except ValueError:
            return None
        if start <= period <= end:
            zone = str(row.get("Zone") or "")
            key = (period, zone)
            val = number(row.get("Sum"))
            if val is None or key in seen:
                return None
            seen.add(key)
            totals[names.get(zone, zone)] += val
    if not seen:
        return None
    expected = start
    dates = {period for period, _ in seen}
    while expected <= end:
        if expected not in dates:
            return None
        expected = month_end(expected) + DAY if kind == "year" else expected + DAY
    return Value(sum(totals.values()), dict(totals))


def midnight(day):
    return datetime.combine(day, time(), WARSAW).astimezone(UTC)


def hourly(profile, day):
    """Map hours to UTC. Reject ambiguous DST layouts instead of shifting usage."""
    if not isinstance(profile, dict):
        return {}
    start = midnight(day)
    count = int((midnight(day + DAY) - start) / HOUR)
    rows = profile.get("allData")
    if rows is None:
        # A chart alone proves positive energy, but its zero may be padding.
        values = profile.get("values")
        if count != 24 or not isinstance(values, list) or len(values) != 24:
            return {}
        names = profile.get("zonesName") or {}
        zones = profile.get("chartZones") or {}
        result = {}
        for i, raw in enumerate(values):
            if (v := number(raw)) is None or v == 0:
                continue
            active = [
                z
                for z, flags in zones.items()
                if isinstance(flags, list) and len(flags) > i and flags[i]
            ]
            zone = (
                active[0]
                if len(active) == 1
                else next(iter(names))
                if len(names) == 1
                else ""
            )
            result[start + i * HOUR] = (v, zone)
        return result
    if not isinstance(rows, list):
        return {}
    records = [r for r in rows if isinstance(r, dict) and r.get("Hour") is not None]
    labels = [str(r["Hour"]).strip().lower() for r in records]
    if count != 24:
        normal = [str(n) for n in range(1, count + 1)]
        layouts = [normal]
        if count == 23:
            layouts.append(["1", "2", *map(str, range(4, 25))])
        else:
            for repeated in (2, 3):
                head = list(map(str, range(1, repeated)))
                tail = list(map(str, range(repeated + 1, 25)))
                for pair in (
                    (str(repeated), str(repeated)),
                    (str(repeated), f"{repeated}a"),
                    (f"{repeated}a", f"{repeated}b"),
                ):
                    layouts.append([*head, *pair, *tail])
        if labels not in layouts:
            return {}
        labels = normal
    if len(set(labels)) != len(labels):
        return {}
    result = {}
    for label, row in zip(labels, records, strict=True):
        if (
            not label.isascii()
            or not label.isdigit()
            or len(label) > 2
            or not 1 <= int(label) <= count
        ):
            return {}
        slot = start + (int(label) - 1) * HOUR
        raw = row.get("Date")
        if raw not in (None, day.isoformat(), day.strftime("%d.%m.%Y")):
            try:
                stamp = datetime.fromisoformat(raw)
            except (ValueError, TypeError):
                return {}
            local = (
                stamp.astimezone(WARSAW)
                if stamp.tzinfo
                else stamp.replace(tzinfo=WARSAW)
            )
            if local.date() != day and not (
                slot + HOUR == midnight(day + DAY) == local.astimezone(UTC)
            ):
                return {}
        if "Status" in row and row["Status"] is None:
            continue
        if (val := number(row.get("EC"))) is not None:
            if slot in result:
                return {}
            result[slot] = (val, str(row.get("Zone") or ""))
    return result


def aligned_balance(draw, feed, names):
    if not draw or draw.keys() != feed.keys():
        return None
    incoming = outgoing = 0.0
    zones = defaultdict(float)
    for t, (energy, zone) in draw.items():
        diff = energy - feed[t][0]
        incoming += max(0, diff)
        outgoing += min(0, diff)
        if diff and zone:
            zones[
                f"{names.get(zone, zone)}_{'consumption' if diff > 0 else 'generation'}"
            ] += diff
    return Value(
        round(incoming + outgoing, 3),
        {
            "sum_consumption": round(incoming, 3),
            "sum_generation": round(outgoing, 3),
            **{k: round(v, 3) for k, v in zones.items()},
        },
    )
