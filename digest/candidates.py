"""Алгоритмический отбор фрагментов, где вероятны договорённости.

В LLM уходят только эти фрагменты, а не весь текст встречи.
"""
from __future__ import annotations

import re
from typing import List, Tuple

from .clean import Turn

# (вес, регэксп). Реплика — кандидат, если сумма весов сработавших шаблонов >= HIT_SCORE.
_MARKERS = [
    (2, r"договорил|договорим|договоримся|договорённост|договоренност|условились"),
    (2, r"беру на себя|на себя возьм|\bвозьм[уё]\b|\bберу\b"),
    (2, r"\bсделаю\b|\bсделаем\b|\bсделаешь\b|\bсделаете\b|\bсделай(?:те)?\b"),
    (2, r"\bскину\b|\bскинь(?:те)?\b|\bпришлю\b|\bпришли(?:те)?\b|\bотправлю\b|\bотправь(?:те)?\b|\bнапишу\b|\bнапиши(?:те)?\b|\bперешлю\b"),
    (2, r"созвонимся|созвон[а-я]* (?:завтра|в |на )|встретимся|синканемся|сверимся"),
    (2, r"\bк (?:понедельник|вторник|сред[уе]|четверг|пятниц[уе]|суббот[уе]|воскресень|концу)"),
    (2, r"до (?:конца (?:дня|недели|месяца|спринта)|понедельника|вторника|среды|четверга|пятницы|завтра)"),
    (2, r"дедлайн|\bсрок[а-я]*\b|ответственн|тикет|\bзаведу\b|\bзаведи\b|поставлю задач|поставь задач"),
    (2, r"\bитого\b|резюмир|подытож|фиксируем|зафиксир|\bрешили\b|\bрешено\b"),
    (2, r"\b(?:уточн|выясн|узна|провер|подготов|соглас|опиш|распиш|оформ|добав|поправ|исправ|допиш|запущ|подним)[а-я]*(?:ю|у)\b"),
    (1, r"\bдавай(?:те)?\b"),
    (1, r"\bзавтра\b|\bпослезавтра\b|на (?:этой|следующей) неделе|\bсегодня до\b"),
    (1, r"\b\d{1,2}[./]\d{1,2}\b|\b\d{1,2} (?:январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|октябр|ноябр|декабр)"),
    (1, r"\bзадач[уиа]?\b"),
    (1, r"\b(?:нужно|надо|необходимо)\s+(?:будет\s+)?\w+(?:ть|ти)\b"),
    (1, r"\b(?:уточн|выясн|узна|провер|посмотр|подготов|соглас|обсуд|добав|поправ|исправ)[а-я]*(?:ем|им|ешь|ишь|ете|ите|й|йте)\b"),
]
_COMPILED = [(w, re.compile(p, re.I)) for w, p in _MARKERS]
MARKER_RX = re.compile("|".join(f"(?:{p})" for _, p in _MARKERS), re.I)
HIT_SCORE = 2
CONTEXT_MAX_CHARS = 300  # реплики контекста (не сработавшие) обрезаются

WINDOW_BEFORE = 1
WINDOW_AFTER = 2
TAIL_TURNS = 8  # конец встречи — там обычно подводят итоги


def score(text: str) -> int:
    return sum(w for w, rx in _COMPILED if rx.search(text))


def hits(turns: List[Turn]) -> List[int]:
    return [i for i, t in enumerate(turns) if score(t.text) >= HIT_SCORE]


def windows(turns: List[Turn], before: int = WINDOW_BEFORE, after: int = WINDOW_AFTER,
            tail: int = TAIL_TURNS) -> List[Tuple[int, int]]:
    """Окна [i0, i1] (включительно) вокруг срабатываний, слитые при пересечении/стыке."""
    if not turns:
        return []
    raw = [(max(0, i - before), min(len(turns) - 1, i + after)) for i in hits(turns)]
    if tail:
        raw.append((max(0, len(turns) - tail), len(turns) - 1))
    raw.sort()
    merged: List[list] = []
    for s, e in raw:
        if merged and s <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def window_lines(turns: List[Turn], s: int, e: int, hit_set=None) -> List[str]:
    """Строки окна; реплики без маркеров укорачиваются до CONTEXT_MAX_CHARS."""
    hit_set = hit_set if hit_set is not None else set(hits(turns))
    out = []
    for i in range(s, e + 1):
        line = turns[i].line()
        if i not in hit_set and len(line) > CONTEXT_MAX_CHARS:
            line = line[:CONTEXT_MAX_CHARS].rsplit(" ", 1)[0] + " […]"
        out.append(line)
    return out
