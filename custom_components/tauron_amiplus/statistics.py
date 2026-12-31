"""Append measurements to legacy recorder series. Never invent missing hours."""

from datetime import UTC, datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)

from .const import DEFAULT_NAME, STATISTICS_DOMAIN
from .model import DAY, HOUR, WARSAW, midnight

BATCH_DAYS = 4
GAP_GRACE_DAYS = 7


def series(draw, feed, generation, balanced, maps):
    streams = {"consumption": draw}
    if generation:
        streams["generation"] = feed
    if balanced:
        common = draw.keys() & feed.keys()
        streams["balanced_consumption"] = {
            t: (max(0, draw[t][0] - feed[t][0]), draw[t][1]) for t in common
        }
        streams["balanced_generation"] = {
            t: (max(0, feed[t][0] - draw[t][0]), feed[t][1]) for t in common
        }
    result = {}
    for suffix, hours in streams.items():
        direction = "generation" if suffix.endswith("generation") else "consumption"
        zones = maps.get(direction) or {}
        result[suffix] = {t: v for t, (v, _) in hours.items()}
        if len(zones) < 2:
            continue
        for zone in zones:
            values = {}
            for t, (v, code) in hours.items():
                # Same meter and interval. Use the other direction only when the zone is missing.
                if not code:
                    other = draw if direction == "generation" else feed
                    code = other.get(t, (None, ""))[1]
                if code in zones:
                    values[t] = v if code == zone else 0
                elif v == 0:
                    values[t] = 0
            result[f"{suffix}_zone_{zone}"] = values
    return result


def day_batch(hours, cursor, total, day, today):
    """Wait for fresh gaps. Leave old gaps empty and carry the measured sum forward."""
    batch = []
    gaps = 0
    last_gap = None
    while cursor < midnight(day + DAY):
        if cursor in hours:
            val = hours[cursor]
            total = round(total + val, 6)
            batch.append({"start": cursor, "state": val, "sum": total})
        elif day >= today - GAP_GRACE_DAYS * DAY:
            break
        else:
            gaps += 1
            last_gap = cursor.isoformat()
        cursor += HOUR
    return batch, cursor, gaps, last_gap


async def import_hours(
    hass,
    reports,
    meter,
    name,
    today,
    generation,
    balanced,
    state,
    save,
    *,
    recovering=False,
):
    recorder = get_instance(hass)
    maps = state.setdefault("zones", {})
    for direction in (
        ("consumption", "generation") if generation or balanced else ("consumption",)
    ):
        for (kind, _, dr), profile in reports.cache.items():
            if dr == direction and kind in ("month", "full time"):
                maps.setdefault(direction, {}).update(profile.get("zonesName") or {})
    if not maps.get("generation") and maps.get("consumption"):
        maps["generation"] = dict(maps["consumption"])
    saved = state.setdefault("series", {})
    points = {}
    statuses = {"rows_queued": 0, "days_checked": 0, "skipped_hours": 0}
    first = midnight(today - DAY)

    async def load_points(keys, default):
        for key in keys:
            if key in points:
                continue
            stat_id = f"{STATISTICS_DOMAIN}:{meter}_{key}".lower()
            previous = await recorder.async_add_executor_job(
                get_last_statistics, hass, 1, stat_id, False, {"sum"}
            )
            last, total = None, 0
            if previous.get(stat_id):
                row = previous[stat_id][0]
                last = row["start"]
                if isinstance(last, (int, float)):
                    last = datetime.fromtimestamp(last, UTC)
                total = row["sum"]
                if total is None:
                    continue
            cursor = last + HOUR if last else default
            progress = saved.get(key, {})
            anchor = last.isoformat() if last else None
            if progress.get("anchor") == anchor and progress.get("next"):
                cursor = datetime.fromisoformat(progress["next"])
                if last:
                    cursor = max(cursor, last + HOUR)
            points[key] = [stat_id, cursor, total, anchor]

    await load_points(series({}, {}, generation, balanced, maps), first)
    visited = set()
    # A single larger batch after a long outage. Each day is committed separately.
    for _ in range(BATCH_DAYS * (2 if recovering else 1)):
        keys = sorted(points)
        pivot = state.get("turn", "")
        order = [k for k in keys if k > pivot] + [k for k in keys if k <= pivot]
        for key in order:
            day = points[key][1].astimezone(WARSAW).date()
            if day < today and day not in visited:
                break
        else:
            break
        state["turn"] = key
        visited.add(day)
        draw, draw_names = await reports.hours(day, "consumption")
        feed, feed_names = {}, {}
        if generation or balanced:
            feed, feed_names = await reports.hours(day, "generation")
        maps.setdefault("consumption", {}).update(draw_names)
        maps.setdefault("generation", {}).update(feed_names or draw_names)
        streams = series(draw, feed, generation, balanced, maps)
        await load_points(streams, midnight(day))
        statuses["days_checked"] += 1
        for suffix, data in streams.items():
            if suffix not in points:
                continue
            stat_id, cursor, total, anchor = points[suffix]
            if cursor.astimezone(WARSAW).date() != day:
                continue
            required = (
                ("consumption", "generation")
                if suffix.startswith("balanced")
                else (suffix.split("_")[0],)
            )
            if any(("full time", day, d) in reports.errors for d in required):
                continue
            batch, next_time, gaps, last_gap = day_batch(
                data, cursor, total, day, today
            )
            if batch:
                async_add_external_statistics(
                    hass,
                    {
                        "has_sum": True,
                        "mean_type": StatisticMeanType.NONE,
                        "name": f"{DEFAULT_NAME} {name} {suffix}",
                        "source": STATISTICS_DOMAIN,
                        "statistic_id": stat_id,
                        "unit_class": "energy",
                        "unit_of_measurement": "kWh",
                    },
                    batch,
                )
                total = batch[-1]["sum"]
                anchor = batch[-1]["start"].isoformat()
                statuses["rows_queued"] += len(batch)
            points[suffix] = [stat_id, next_time, total, anchor]
            record = saved.setdefault(suffix, {})
            record.update(next=next_time.isoformat(), anchor=anchor)
            if gaps:
                record["last_gap_utc"] = last_gap
                record["skipped_hours"] = record.get("skipped_hours", 0) + gaps
                statuses["skipped_hours"] += gaps
        await recorder.async_block_till_done()
        await save()
    statuses["recovery_batch"] = recovering
    statuses["oldest_pending_day"] = min(
        (
            cursor.astimezone(WARSAW).date().isoformat()
            for _, cursor, _, _ in points.values()
            if cursor < midnight(today)
        ),
        default=None,
    )
    return statuses
