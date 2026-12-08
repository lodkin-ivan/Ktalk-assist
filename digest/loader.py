"""Чтение расшифровок встреч (.jsonl, одна встреча на файл)."""
from __future__ import annotations

import datetime as dt
import glob
import json
import os
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List

from .clean import is_noise

MIN_DURATION_MS = 60_000  # короче минуты — «пустая» встреча


@dataclass
class Chunk:
    name: str
    at: int  # epoch ms
    text: str


@dataclass
class Meeting:
    id: str
    file: str
    chunks: List[Chunk]
    start: int
    end: int
    participants: List[str]          # все, кто есть в файле (по name)
    speech_chars: Dict[str, int]     # символы непустой речи на человека
    trivial: bool = False
    title: str = ""
    title_source: str = ""  # user | llm | auto

    @property
    def duration_ms(self) -> int:
        return self.end - self.start

    @property
    def start_dt(self) -> dt.datetime:
        return dt.datetime.fromtimestamp(self.start / 1000)

    @property
    def end_dt(self) -> dt.datetime:
        return dt.datetime.fromtimestamp(self.end / 1000)

    @property
    def date(self) -> dt.date:
        return self.start_dt.date()

    def summary(self) -> dict:
        total = sum(self.speech_chars.values()) or 1
        return {
            "id": self.id,
            "title": self.title,
            "title_source": self.title_source,
            "file": os.path.basename(self.file),
            "date": self.date.isoformat(),
            "start": self.start_dt.strftime("%H:%M"),
            "end": self.end_dt.strftime("%H:%M"),
            "start_ms": self.start,
            "end_ms": self.end,
            "duration_min": round(self.duration_ms / 60000, 1),
            "participants": self.participants,
            "speech_share": {k: round(v / total, 3) for k, v in self.speech_chars.items()},
            "trivial": self.trivial,
        }


def load_meeting(path: str) -> Meeting | None:
    chunks: List[Chunk] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                chunks.append(Chunk(str(d.get("name") or "?").strip(), int(d["at"]), d.get("text") or ""))
            except (ValueError, KeyError, TypeError):
                continue  # битая строка
    if not chunks:
        return None
    chunks.sort(key=lambda c: c.at)

    # участники в порядке первого появления
    participants: List[str] = []
    for c in chunks:
        if c.name not in participants:
            participants.append(c.name)

    speech = Counter()
    for c in chunks:
        if not is_noise(c.text):
            speech[c.name] += len(c.text)

    start, end = chunks[0].at, chunks[-1].at
    trivial = (end - start) < MIN_DURATION_MS or len(speech) < 2
    mid = os.path.splitext(os.path.basename(path))[0]
    return Meeting(mid, path, chunks, start, end, participants, dict(speech), trivial)


def load_meetings(directory: str) -> List[Meeting]:
    out = []
    for path in glob.glob(os.path.join(directory, "*.jsonl")):  # без рекурсии
        m = load_meeting(path)
        if m:
            out.append(m)
    out.sort(key=lambda m: m.start)
    return out


def dir_signature(directory: str) -> tuple:
    """Отпечаток папки: меняется при добавлении/изменении файлов."""
    items = []
    for path in glob.glob(os.path.join(directory, "*.jsonl")):
        st = os.stat(path)
        items.append((os.path.basename(path), st.st_size, int(st.st_mtime)))
    return tuple(sorted(items))


def people(meetings: List[Meeting]) -> List[dict]:
    cnt = Counter()
    for m in meetings:
        cnt.update(set(m.participants))
    return [{"name": n, "meetings": c} for n, c in sorted(cnt.items(), key=lambda x: (-x[1], x[0]))]
