"""UTC event-time reporting. The UI, data endpoint and downloads use the same snapshot."""

import re
from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from .catalog import Batch
from .history import Counts, History, events
from .models import InputError

METRICS = {"records": "Records received", "letters": "Letters generated", "invalid": "Invalid records",
           "batches": "Batches validated"}
PRESETS = {"today": 1, "7d": 7, "30d": 30, "365d": 365}
GRAINS = ("auto", "hour", "day", "week", "month", "year")


def midnight(day: date) -> datetime:
    return datetime.combine(day, time(), UTC)


def parse_date(value: str) -> date:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise InputError("Custom dates must use YYYY-MM-DD.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise InputError("Choose a real calendar date.") from None


@dataclass(frozen=True)
class Window:
    start: date
    end: date
    preset: str
    grain: str
    fmt: str
    compare: bool

    @classmethod
    def parse(cls, args: Mapping[str, str], now: datetime) -> "Window":
        today = now.astimezone(UTC).date()
        preset = args.get("range", "today")
        if preset == "custom":
            start, end = parse_date(args.get("start", "")), parse_date(args.get("end", ""))
        elif preset in PRESETS:
            end = today
            start = end - timedelta(days=PRESETS[preset]-1)
        else:
            raise InputError("Choose one of the listed date ranges.")
        if not date(1973, 1, 1) <= start <= end <= today or (end-start).days >= 730:
            raise InputError("Choose a range of 1 to 730 days, from 1973 onward, ending no later than today (UTC).")
        grain, fmt, compare = args.get("grain", "auto"), args.get("format", "all"), args.get("compare", "previous")
        if grain not in GRAINS or fmt not in {"all", "csv", "xlsx"} or compare not in {"previous", "off"}:
            raise InputError("Choose a supported interval, input format, and comparison.")
        result = cls(start, end, preset, grain, fmt, compare == "previous")
        if result.interval == "hour" and result.days > 14 or result.interval == "day" and result.days > 400:
            raise InputError("Too many data points. Choose a coarser interval or shorten the range.")
        return result

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def interval(self) -> str:
        if self.grain != "auto":
            return self.grain
        return "hour" if self.days == 1 else "day" if self.days <= 60 else "week" if self.days <= 366 else "month"

    def query(self) -> dict[str, str]:
        result = {"range": self.preset, "grain": self.grain, "format": self.fmt,
                  "compare": "previous" if self.compare else "off"}
        if self.preset == "custom":
            result.update(start=self.start.isoformat(), end=self.end.isoformat())
        return result

    def edges(self, now: datetime) -> list[datetime]:
        finish = min(midnight(self.end + timedelta(days=1)), now)
        edges = [midnight(self.start)]
        while edges[-1] < finish:
            t = edges[-1]
            if self.interval == "hour":
                nxt = t + timedelta(hours=1)
            elif self.interval == "day":
                nxt = t + timedelta(days=1)
            elif self.interval == "week":
                nxt = t + timedelta(days=7-t.weekday())
            elif self.interval == "month":
                nxt = (t.replace(day=28) + timedelta(days=4)).replace(day=1)
            else:
                nxt = t.replace(year=t.year+1, month=1, day=1)
            edges.append(min(nxt, finish))
        return edges


def values(count: Counts) -> dict[str, int]:
    return {**asdict(count), "records": count.records}


def period(start: datetime, end: datetime, counts: Counts, coverage: float, tracking: bool) -> dict:
    availability = "complete" if tracking and start.timestamp() >= coverage else "partial" if (
        end.timestamp() > coverage or counts.batches or counts.published) else "unavailable"
    return {"start": start.isoformat(), "end_exclusive": end.isoformat(), "coverage": availability,
            "values": values(counts) if availability != "unavailable" else None}


def change(current: dict, previous: dict | None, key: str) -> dict:
    value = current["values"][key] if current["values"] is not None else None
    prior = previous["values"][key] if previous and previous["values"] is not None else None
    pct = None
    if not previous:
        reason = "Comparison off"
    elif current["coverage"] != "complete" or previous["coverage"] != "complete":
        reason = "Incomplete coverage"
    elif not prior:
        reason = "No nonzero baseline"
    else:
        pct = round((value-prior)*100/prior, 1)
        reason = "Up" if value > prior else "Down" if value < prior else "Unchanged"
    return {"key": key, "title": METRICS[key], "value": value, "previous": prior,
            "percent": pct, "trend": reason}


def build_report(window: Window, now: datetime, live: list[Batch], archive: History | None,
                 owner: str, ttl: int, selected: int | None = None) -> tuple[dict, list[dict]]:
    edges = window.edges(now)
    n = len(edges)-1
    if selected is not None and not 0 <= selected < n:
        raise InputError("That interval is not in this report.")
    shift = timedelta(days=window.days)
    coverage = archive.coverage(now.timestamp()) if archive else now.timestamp()-ttl
    details: list[dict] = []

    def collect(offset: timedelta, drill: bool):
        bounds = [edge-offset for edge in edges]
        stamps = [t.timestamp() for t in bounds]
        counts = [Counts() for _ in range(n)]
        total = Counts()

        def add(stamp: float, count: Counts) -> int | None:
            index = bisect_right(stamps, stamp)-1
            if 0 <= index < n:
                counts[index].add(count)
                total.add(count)
                return index
            return None

        if archive and n:
            # SQL filters exact instants first. Bucket starts align to UTC hours or midnight.
            resolution = 3600 if window.interval == "hour" else 86400
            for stamp, count in archive.grouped(owner, stamps[0], stamps[-1], window.fmt, resolution, now.timestamp()):
                add(stamp, count)
        for batch in live:
            if window.fmt != "all" and Path(batch.filename).suffix.lower() != "." + window.fmt:
                continue
            for stamp, count in events(batch):
                index = add(stamp, count)
                if drill and selected is not None and index == selected:
                    details.append({"key": batch.key, "event": "Validated" if count.batches else "Published",
                                    "period": "Current" if not offset else "Previous",
                                    "time": datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d %H:%M UTC"),
                                    "records": count.records, "letters": count.letters})
        return ([period(bounds[i], bounds[i+1], c, coverage, archive is not None) for i, c in enumerate(counts)],
                period(bounds[0], bounds[-1], total, coverage, archive is not None))

    current, totals = collect(timedelta(), True)
    previous, baseline = collect(shift, True) if window.compare else ([], None)
    buckets = [{"label": t.strftime("%d %b %H:%M" if window.interval == "hour" else "%d %b %Y"),
                "current": current[i], "previous": previous[i] if previous else None}
               for i, t in enumerate(edges[:-1])]
    return {"as_of": now.isoformat(), "coverage_start": datetime.fromtimestamp(coverage, UTC).isoformat(),
            "interval": window.interval, "format": window.fmt, "history_days": archive.days if archive else 0,
            "current": totals, "previous": baseline, "buckets": buckets,
            "metrics": [change(totals, baseline, key) for key in METRICS]}, details
