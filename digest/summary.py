"""Саммари встречи: статистика без LLM + LLM-пересказ (map-reduce для длинных встреч)."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Dict, List, Optional

from . import llm
from .agreements import _user_prompt, build_inputs, file_sha
from .clean import to_turns

SUMMARY_VERSION = "s1"
SUBDIR = "summaries"

SYSTEM = """Ты делаешь саммари рабочей встречи на русском по автоматической расшифровке (возможны ошибки распознавания — исправляй очевидные, не выдумывай).
Пиши по делу, без воды, без пересказа приветствий и бытовых разговоров.
Ответь строго JSON-объектом:
{"title": "короткое название встречи, 3–7 слов, по главной теме",
 "summary": "2–4 предложения: о чём встреча и чем закончилась",
 "topics": [{"title": "тема", "points": ["ключевой тезис", "..."]}],
 "decisions": ["принятое решение"],
 "open_questions": ["что осталось нерешённым"]}
Тем — от 1 до 6, тезисов в теме — до 5. Пустые списки допустимы."""

PART_SYSTEM = """Это часть расшифровки длинной рабочей встречи (ошибки распознавания возможны).
Кратко перескажи ЭТУ часть: темы, ключевые тезисы, решения, открытые вопросы. До 15 пунктов, с именами говорящих там, где важно.
Ответь строго JSON-объектом: {"notes": ["пункт", "..."]}"""


def _dir(cache_dir: str) -> str:
    return os.path.join(cache_dir, SUBDIR)


def stats(meeting, me: str = "") -> dict:
    """Всё, что считается без LLM."""
    turns = to_turns(meeting.chunks)
    total = sum(meeting.speech_chars.values()) or 1
    speakers = sorted(meeting.speech_chars.items(), key=lambda x: -x[1])
    turns_by = {}
    for t in turns:
        turns_by[t.speaker] = turns_by.get(t.speaker, 0) + 1
    return {
        "duration_min": round(meeting.duration_ms / 60000, 1),
        "participants": meeting.participants,
        "silent": [p for p in meeting.participants if p not in meeting.speech_chars],
        "speakers": [{"name": n, "share": round(c / total, 3), "turns": turns_by.get(n, 0)} for n, c in speakers],
        "turns": len(turns),
        "me_share": round(meeting.speech_chars.get(me, 0) / total, 3) if me else None,
    }


def latest(meeting, cache_dir: str) -> Optional[dict]:
    d = _dir(cache_dir)
    if not os.path.isdir(d):
        return None
    sha = None
    best = None
    for name in os.listdir(d):
        if not (name.startswith(meeting.id + ".") and name.endswith(".json")):
            continue
        try:
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                r = json.load(fh)
        except (OSError, ValueError):
            continue
        if r.get("file_sha"):
            sha = sha or file_sha(meeting)
            r["stale"] = r["file_sha"] != sha  # расшифровка дописалась после саммари
        if best is None or r.get("created_ms", 0) > best.get("created_ms", 0):
            best = r
    return best


def llm_titles(cache_dir: str) -> Dict[str, str]:
    """meeting_id → название из последнего саммари."""
    d = _dir(cache_dir)
    out: Dict[str, tuple] = {}
    if not os.path.isdir(d):
        return {}
    for name in os.listdir(d):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, name), encoding="utf-8") as fh:
                r = json.load(fh)
        except (OSError, ValueError):
            continue
        mid, t = r.get("meeting"), (r.get("title") or "").strip()
        if mid and t and (mid not in out or r.get("created_ms", 0) > out[mid][0]):
            out[mid] = (r.get("created_ms", 0), t)
    return {k: v[1] for k, v in out.items()}


def _clean_list(x) -> List[str]:
    return [str(i).strip() for i in (x or []) if str(i).strip()] if isinstance(x, list) else []


def generate(meeting, cfg: dict, cache_dir: str) -> dict:
    max_chars = int(cfg.get("max_chars") or 24000)
    parts = build_inputs(meeting, full=True, max_chars=max_chars)
    if not parts:
        raise llm.LLMError("во встрече нет речи")
    requests = 0
    if len(parts) == 1:
        text = parts[0]
    else:  # map: пересказ частей → reduce: общее саммари по пересказам
        notes = []
        for i, part in enumerate(parts, 1):
            content = llm.chat(cfg, [{"role": "system", "content": PART_SYSTEM},
                                     {"role": "user", "content": _user_prompt(meeting, part)}])
            requests += 1
            pts = _clean_list(llm.extract_json(content).get("notes"))
            notes.append(f"Часть {i} из {len(parts)}:\n" + "\n".join(f"- {p}" for p in pts))
        text = "Пересказ встречи по частям (исходная расшифровка слишком длинная):\n\n" + "\n\n".join(notes)
    content = llm.chat(cfg, [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": _user_prompt(meeting, text)}])
    requests += 1
    data = llm.extract_json(content)
    topics = []
    for t in data.get("topics") or []:
        if isinstance(t, dict) and str(t.get("title") or "").strip():
            topics.append({"title": str(t["title"]).strip(), "points": _clean_list(t.get("points"))})
    created = int(time.time() * 1000)
    res = {
        "meeting": meeting.id,
        "title": re.sub(r"\s+", " ", str(data.get("title") or "")).strip().strip(".")[:120],
        "summary": str(data.get("summary") or "").strip(),
        "topics": topics,
        "decisions": _clean_list(data.get("decisions")),
        "open_questions": _clean_list(data.get("open_questions")),
        "provider": cfg.get("name") or "",
        "model": cfg.get("model") or "",
        "parts": len(parts),
        "requests": requests,
        "file_sha": file_sha(meeting),
        "version": SUMMARY_VERSION,
        "created_ms": created,
    }
    os.makedirs(_dir(cache_dir), exist_ok=True)
    with open(os.path.join(_dir(cache_dir), f"{meeting.id}.{created}.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    res["stale"] = False
    return res
