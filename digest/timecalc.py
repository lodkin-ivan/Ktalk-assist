"""Время на встречах: объединение интервалов по дням."""
from __future__ import annotations

import datetime as dt
from collections import OrderedDict
from typing import Iterable, List, Optional, Tuple

Interval = Tuple[int, int]


def merge_intervals(items: Iterable[Interval]) -> List[Interval]:
    out: List[list] = []
    for s, e in sorted(items):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def total_ms(items: Iterable[Interval]) -> int:
    return sum(e - s for s, e in merge_intervals(items))


def fmt_dur(ms: int) -> str:
    m = int(round(ms / 60000))
    return f"{m // 60} ч {m % 60:02d} мин" if m >= 60 else f"{m} мин"


def in_range(d: dt.date, date_from: Optional[dt.date], date_to: Optional[dt.date]) -> bool:
    return (date_from is None or d >= date_from) and (date_to is None or d <= date_to)


def my_meetings(meetings, me: str, date_from=None, date_to=None):
    return [m for m in meetings if me in m.participants and in_range(m.date, date_from, date_to)]


def days_report(meetings, me: str, date_from=None, date_to=None) -> List[dict]:
    """Список дней: суммарное время (объединение), пересечения, встречи, доля моей речи."""
    by_day: "OrderedDict[dt.date, list]" = OrderedDict()
    for m in my_meetings(meetings, me, date_from, date_to):
        by_day.setdefault(m.date, []).append(m)

    days = []
    for day, ms in by_day.items():
        ivs = [(m.start, m.end) for m in ms]
        union = total_ms(ivs)
        raw = sum(e - s for s, e in ivs)
        my_chars = sum(m.speech_chars.get(me, 0) for m in ms)
        all_chars = sum(sum(m.speech_chars.values()) for m in ms) or 1
        days.append({
            "date": day.isoformat(),
            "weekday": ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][day.weekday()],
            "week": "%d-W%02d" % day.isocalendar()[:2],
            "total_ms": union,
            "total": fmt_dur(union),
            "overlap_ms": raw - union,
            "my_speech_share": round(my_chars / all_chars, 3),
            "meetings": [m.summary() for m in ms],
        })
    return days


def weeks_report(days: List[dict]) -> List[dict]:
    weeks: "OrderedDict[str, dict]" = OrderedDict()
    for d in days:
        w = weeks.setdefault(d["week"], {"week": d["week"], "total_ms": 0, "days": 0, "meetings": 0})
        w["total_ms"] += d["total_ms"]
        w["days"] += 1
        w["meetings"] += len(d["meetings"])
    for w in weeks.values():
        w["total"] = fmt_dur(w["total_ms"])
    return list(weeks.values())
