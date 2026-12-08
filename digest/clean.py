"""Очистка ASR-текста и склейка чанков в реплики."""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import List

MERGE_GAP_MS = 20_000

_LETTERS = re.compile(r"[A-Za-zА-Яа-яЁё]")
_FILLERS = [
    re.compile(r"(?<![\w-])[эЭ]+(?:-+[эЭ]*)*-*(?![\w])"),        # э, э-э, э-э-э-
    re.compile(r"(?<![\w-])[аА]+(?:-+[аА]*)+-*(?![\w])"),         # а-а, а-а-а
    re.compile(r"(?<![\w-])[иИ]+(?:-+[иИ]*)+-*(?![\w])"),         # и-и-и
    re.compile(r"(?<![\w-])[мМ]+[хХ]*[мМ]+(?![\w])"),             # мм, ммм, мхмм
    re.compile(r"(?<![\w-])[мМ]-*[мМ]+(?![\w])"),
    re.compile(r"(?<![\w-])(?:угу|ага|хм+)(?![\w])", re.I),
]
_LEAD_NU = re.compile(r"^(?:ну|так|вот)\s*,\s*", re.I)
_SPACES = re.compile(r"\s+")
_PUNCT_RUNS = re.compile(r"\s*([,.!?])(?:\s*[,.]\s*)+")
_LEAD_PUNCT = re.compile(r"^[\s,.;:!?-]+")


def letters(text: str) -> int:
    return len(_LETTERS.findall(text or ""))


def is_noise(text: str) -> bool:
    return letters(normalize(text)) < 2


def normalize(text: str) -> str:
    t = text or ""
    for rx in _FILLERS:
        t = rx.sub(" ", t)
    t = _SPACES.sub(" ", t)
    t = _PUNCT_RUNS.sub(r"\1 ", t)
    t = _LEAD_PUNCT.sub("", t)
    t = _LEAD_NU.sub("", t)
    t = re.sub(r"\s+([,.!?])", r"\1", t)
    return t.strip()


@dataclass
class Turn:
    speaker: str
    start: int
    end: int
    text: str

    def line(self) -> str:
        hhmm = dt.datetime.fromtimestamp(self.start / 1000).strftime("%H:%M")
        return f"[{hhmm}] {self.speaker}: {self.text}"


def to_turns(chunks, merge_gap_ms: int = MERGE_GAP_MS) -> List[Turn]:
    turns: List[Turn] = []
    for c in chunks:
        t = normalize(c.text)
        if letters(t) < 2:
            continue
        last = turns[-1] if turns else None
        if last and last.speaker == c.name and c.at - last.end <= merge_gap_ms:
            last.text = f"{last.text} {t}"
            last.end = c.at
        else:
            turns.append(Turn(c.name, c.at, c.at, t))
    return turns
