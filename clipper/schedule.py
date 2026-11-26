"""Planning de publication : créneaux fixes + aléa, écart minimum,
et parties d'une série toujours publiées dans l'ordre."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore


def _tz(cfg: dict):
    name = cfg["schedule"].get("timezone") or "UTC"
    try:
        return ZoneInfo(name) if ZoneInfo else timezone.utc
    except Exception:
        return timezone.utc


def next_slots(cfg: dict, after: datetime, count: int) -> list[datetime]:
    sc = cfg["schedule"]
    tz = _tz(cfg)
    slots = sorted(sc["slots"])
    jitter = int(sc.get("jitter_minutes", 0))
    gap = timedelta(hours=float(sc.get("min_gap_hours", 2)))
    out: list[datetime] = []
    cursor = after.astimezone(tz)
    last = after.astimezone(tz)
    day = cursor.date()
    while len(out) < count:
        for hhmm in slots:
            h, m = map(int, hhmm.split(":"))
            base = datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
            t = base + timedelta(minutes=random.randint(-jitter, jitter) if jitter else 0)
            if t <= cursor or (out and t - out[-1] < gap) or (not out and t - last < gap):
                continue
            out.append(t)
            if len(out) >= count:
                break
        day += timedelta(days=1)
    return [t.astimezone(timezone.utc) for t in out]


def order_for_posting(clips: list[dict]) -> list[dict]:
    """Séries triées par score (meilleure d'abord), parties dans l'ordre 1,2,3."""
    series: dict[str, list[dict]] = {}
    for c in clips:
        series.setdefault(c["series_id"], []).append(c)
    groups = sorted(series.values(), key=lambda g: max(c["score"] for c in g), reverse=True)
    ordered: list[dict] = []
    for g in groups:
        ordered += sorted(g, key=lambda c: c["part"])
    return ordered


def assign(cfg: dict, clips: list[dict], last_scheduled_iso: str | None) -> list[dict]:
    now = datetime.now(timezone.utc)
    after = now
    if last_scheduled_iso:
        last = datetime.fromisoformat(last_scheduled_iso)
        after = max(now, last)
    ordered = order_for_posting(clips)
    times = next_slots(cfg, after, len(ordered))
    for c, t in zip(ordered, times):
        c["scheduled_at"] = t.isoformat(timespec="seconds")
    return ordered


def fmt_local(cfg: dict, iso: str | None) -> str:
    if not iso:
        return "—"
    return datetime.fromisoformat(iso).astimezone(_tz(cfg)).strftime("%a %d/%m %H:%M")
