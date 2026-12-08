"""Пайплайн: кандидаты → LLM → нормализация → классификация «мои/прочие»."""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import os
import re
import time
from typing import Callable, Dict, List, Optional

from . import candidates, llm
from .clean import to_turns

PROMPT_VERSION = "v2"
DEFAULT_MAX_CHARS = 24_000
DEDUP_RATIO = 0.85

SYSTEM_PROMPT = """Ты анализируешь расшифровку рабочей встречи на русском (автоматическое распознавание речи, возможны ошибки в словах и именах).
Извлеки ТОЛЬКО договорённости: конкретные обязательства («я сделаю/пришлю/узнаю»), поручения («Иван, посмотри…»), принятые решения с действием и согласованные сроки/следующие встречи.
НЕ включай: обсуждение, мнения, вопросы без ответа, гипотетические варианты, пересказ прошлого.
Каждая договорённость — отдельный пункт, сформулированный кратко и понятно вне контекста (что сделать и по какой теме).

Правила полей:
- owner — кто должен сделать. Используй ТОЧНОЕ имя из списка участников, если это участник. Если исполнитель — человек не из списка, укажи его как в тексте. Если вся команда/неясно — "".
- counterparty — для кого/кому результат (кому прислать, кому ответить), иначе "".
- deadline_text — срок как сказано («к пятнице», «завтра»), иначе "".
- deadline_date — срок в формате YYYY-MM-DD, вычисленный от даты встречи, иначе "".
- quote — короткая дословная цитата-основание из текста (до 200 символов).
- time — таймкод HH:MM реплики-основания.
Фрагменты разделены строкой «…»; между ними пропущены части встречи.

Ответь строго JSON-объектом:
{"agreements":[{"what":"","owner":"","counterparty":"","deadline_text":"","deadline_date":"","quote":"","time":""}]}
Если договорённостей нет — {"agreements":[]}."""


# ---------- имена ----------

def _stem(token: str) -> str:
    return token.lower().replace("ё", "е")[:4]


def match_name(raw: str, participants: List[str]) -> Optional[str]:
    """Сопоставить имя из ответа LLM с участником встречи (учитывая падежи)."""
    raw = (raw or "").strip()
    if not raw:
        return None
    low = raw.lower().replace("ё", "е")
    for p in participants:
        if p.lower().replace("ё", "е") == low:
            return p
    tokens = [t for t in re.findall(r"[A-Za-zА-Яа-яЁё]+", raw) if len(t) >= 3]
    if tokens:
        scored = []
        for p in participants:
            ptoks = [t for t in re.findall(r"[A-Za-zА-Яа-яЁё]+", p) if len(t) >= 3]
            score = sum(1 for t in tokens if any(_stem(t) == _stem(pt) for pt in ptoks))
            if score:
                scored.append((score, p))
        if scored:
            scored.sort(key=lambda x: -x[0])
            best = [p for s, p in scored if s == scored[0][0]]
            if len(best) == 1:
                return best[0]
    close = difflib.get_close_matches(raw, participants, n=1, cutoff=0.75)
    return close[0] if close else None


# ---------- кеш ----------

def file_sha(meeting) -> str:
    with open(meeting.file, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def cache_key(meeting, cfg: dict, full: bool) -> str:
    h = hashlib.sha256()
    with open(meeting.file, "rb") as fh:
        h.update(fh.read())
    h.update(f"|{PROMPT_VERSION}|{cfg.get('model')}|{'full' if full else 'cand'}".encode())
    return h.hexdigest()[:32]


# Версии: каждый прогон пишет новый файл <key>.<created_ms>.json и ничего не перезаписывает.
# Старый формат <key>.json тоже считается версией. Закреплённые версии — в _selections.json.
RUN_ID_RX = re.compile(r"^[0-9a-f]{32}(?:\.\d{10,})?$")
SELECTIONS_FILE = "_selections.json"


def _read_run(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            res = json.load(fh)
    except (OSError, ValueError):
        return None
    res["run_id"] = os.path.basename(path)[:-5]
    res.setdefault("created_ms", int(os.path.getmtime(path) * 1000))
    return res


def _runs_for_key(cache_dir: str, key: str) -> List[dict]:
    if not os.path.isdir(cache_dir):
        return []
    out = []
    for name in os.listdir(cache_dir):
        if name.endswith(".json") and (name == key + ".json" or name.startswith(key + ".")):
            r = _read_run(os.path.join(cache_dir, name))
            if r:
                out.append(r)
    return sorted(out, key=lambda r: r["created_ms"])


def cache_index(cache_dir: str) -> Dict[str, List[dict]]:
    """meeting_id → все версии (любых моделей/провайдеров), по возрастанию времени."""
    idx: Dict[str, List[dict]] = {}
    if not os.path.isdir(cache_dir):
        return idx
    for name in os.listdir(cache_dir):
        if not name.endswith(".json") or name.startswith("_"):
            continue
        r = _read_run(os.path.join(cache_dir, name))
        if r:
            idx.setdefault(r.get("meeting", ""), []).append(r)
    for runs in idx.values():
        runs.sort(key=lambda r: r["created_ms"])
    return idx


def load_cached(meeting, cfg: dict, cache_dir: str) -> Optional[dict]:
    """Последняя версия данной модели: сначала полный режим, затем кандидаты."""
    for full in (True, False):
        runs = _runs_for_key(cache_dir, cache_key(meeting, cfg, full))
        if runs:
            return runs[-1]
    return None


def valid_runs(meeting, index: Dict[str, List[dict]]) -> List[dict]:
    """Версии, актуальные для текущего содержимого файла и версии промпта."""
    sha, out = None, []
    for r in index.get(meeting.id, []):
        if r.get("prompt_version") != PROMPT_VERSION:
            continue
        if r.get("file_sha"):
            sha = sha or file_sha(meeting)
            if r["file_sha"] != sha:
                continue
        out.append(r)
    return out


def load_selections(cache_dir: str) -> Dict[str, str]:
    try:
        with open(os.path.join(cache_dir, SELECTIONS_FILE), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _save_selections(cache_dir: str, sel: Dict[str, str]) -> None:
    os.makedirs(cache_dir, exist_ok=True)
    with open(os.path.join(cache_dir, SELECTIONS_FILE), "w", encoding="utf-8") as fh:
        json.dump(sel, fh, ensure_ascii=False, indent=1)


def select_version(cache_dir: str, meeting_id: str, run_id: str) -> None:
    """Закрепить версию для показа; пустой run_id — вернуть автовыбор."""
    sel = load_selections(cache_dir)
    if run_id:
        sel[meeting_id] = run_id
    else:
        sel.pop(meeting_id, None)
    _save_selections(cache_dir, sel)


def delete_version(cache_dir: str, run_id: str) -> bool:
    if not RUN_ID_RX.match(run_id or ""):
        return False
    path = os.path.join(cache_dir, run_id + ".json")
    if not os.path.exists(path):
        return False
    os.remove(path)
    sel = load_selections(cache_dir)
    for mid in [m for m, r in sel.items() if r == run_id]:
        sel.pop(mid)
    _save_selections(cache_dir, sel)
    return True


def shown_run(meeting, cfg: dict, cache_dir: str, index: Dict[str, List[dict]],
              selections: Dict[str, str]) -> Optional[dict]:
    """Какую версию показывать: закреплённую → последнюю активного провайдера → самую свежую."""
    runs = valid_runs(meeting, index)
    if not runs:
        return None
    pinned = selections.get(meeting.id)
    for r in runs:
        if r["run_id"] == pinned:
            return r
    own = load_cached(meeting, cfg, cache_dir)
    if own:
        return own
    return runs[-1]


def versions(meeting, cfg: dict, cache_dir: str) -> dict:
    index = cache_index(cache_dir)
    runs = valid_runs(meeting, index)
    sel = load_selections(cache_dir)
    shown = shown_run(meeting, cfg, cache_dir, index, sel)
    return {
        "pinned": sel.get(meeting.id, ""),
        "shown": shown["run_id"] if shown else "",
        "versions": [{
            "run_id": r["run_id"], "n": i + 1, "created_ms": r["created_ms"],
            "provider": r.get("provider") or "", "model": r.get("model") or "", "mode": r.get("mode") or "",
            "count": len(r.get("agreements") or []), "agreements": r.get("agreements") or [],
        } for i, r in enumerate(runs)],
    }


# ---------- извлечение ----------

def _chunks_by_chars(lines: List[str], limit: int) -> List[str]:
    out, cur, size = [], [], 0
    for ln in lines:
        if cur and size + len(ln) > limit:
            out.append("\n".join(cur))
            cur, size = [], 0
        cur.append(ln)
        size += len(ln) + 1
    if cur:
        out.append("\n".join(cur))
    return out


def build_inputs(meeting, full: bool, max_chars: int) -> List[str]:
    turns = to_turns(meeting.chunks)
    if full:
        return _chunks_by_chars([t.line() for t in turns], max_chars)
    wins = candidates.windows(turns)
    hit_set = set(candidates.hits(turns))
    blocks = ["\n".join(candidates.window_lines(turns, s, e, hit_set)) for s, e in wins]
    # пакуем фрагменты в запросы не больше max_chars
    out, cur = [], ""
    for b in blocks:
        if cur and len(cur) + len(b) > max_chars:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n…\n{b}" if cur else b
    if cur:
        out.append(cur)
    return out


def _user_prompt(meeting, text: str) -> str:
    d = meeting.start_dt
    wd = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"][d.weekday()]
    return (f"Дата встречи: {d:%Y-%m-%d} ({wd}), {d:%H:%M}–{meeting.end_dt:%H:%M}\n"
            f"Участники: {', '.join(meeting.participants)}\n\nРасшифровка:\n{text}")


def _valid_date(s: str) -> str:
    try:
        return dt.date.fromisoformat((s or "").strip()[:10]).isoformat()
    except ValueError:
        return ""


def normalize_items(items: List[dict], meeting) -> List[dict]:
    out: List[dict] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        what = str(it.get("what") or "").strip()
        if not what:
            continue
        owner_raw = str(it.get("owner") or "").strip()
        cp_raw = str(it.get("counterparty") or "").strip()
        owner = match_name(owner_raw, meeting.participants)
        cp = match_name(cp_raw, meeting.participants)
        rec = {
            "what": what,
            "owner": owner or owner_raw,
            "owner_matched": bool(owner),
            "counterparty": cp or cp_raw,
            "counterparty_matched": bool(cp),
            "deadline_text": str(it.get("deadline_text") or "").strip(),
            "deadline_date": _valid_date(str(it.get("deadline_date") or "")),
            "quote": str(it.get("quote") or "").strip()[:300],
            "time": str(it.get("time") or "").strip()[:5],
        }
        norm = re.sub(r"\W+", " ", what.lower()).strip()
        if any(difflib.SequenceMatcher(None, norm, re.sub(r"\W+", " ", o["what"].lower()).strip()).ratio()
               > DEDUP_RATIO for o in out):
            continue
        out.append(rec)
    return out


def process_meeting(meeting, cfg: dict, cache_dir: str, full: bool = False, force: bool = False) -> dict:
    """Возвращает {"meeting", "mode", "agreements", ...}; результат кешируется."""
    os.makedirs(cache_dir, exist_ok=True)
    key = cache_key(meeting, cfg, full)
    if not force:
        runs = _runs_for_key(cache_dir, key)
        if runs:
            return runs[-1]

    if meeting.trivial:
        inputs = []
    else:
        inputs = build_inputs(meeting, full, int(cfg.get("max_chars") or DEFAULT_MAX_CHARS))
    raw_items: List[dict] = []
    for text in inputs:
        content = llm.chat(cfg, [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _user_prompt(meeting, text)},
        ])
        data = llm.extract_json(content)
        raw_items.extend(data.get("agreements") or [])

    result = {
        "meeting": meeting.id,
        "date": meeting.date.isoformat(),
        "mode": "full" if full else "candidates",
        "model": cfg.get("model"),
        "provider": cfg.get("name") or cfg.get("id", ""),
        "file_sha": file_sha(meeting),
        "prompt_version": PROMPT_VERSION,
        "input_chars": sum(len(t) for t in inputs),
        "requests": len(inputs),
        "agreements": normalize_items(raw_items, meeting),
    }
    created = int(time.time() * 1000)
    result["created_ms"] = created
    run_id = f"{key}.{created}"
    with open(os.path.join(cache_dir, run_id + ".json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    if force:  # явный перезапуск — показываем новую версию, снимаем закрепление
        select_version(cache_dir, meeting.id, "")
    result["run_id"] = run_id
    return result


def run(meetings, cfg: dict, cache_dir: str, full: bool = False, force: bool = False,
        on_progress: Optional[Callable[[int, int, object, Optional[str]], None]] = None) -> Dict[str, dict]:
    results, n = {}, len(meetings)
    for i, m in enumerate(meetings, 1):
        err = None
        try:
            results[m.id] = process_meeting(m, cfg, cache_dir, full, force)
        except Exception as e:  # продолжаем остальные встречи
            err = str(e)
        if on_progress:
            on_progress(i, n, m, err)
    return results


# ---------- сбор и классификация ----------

def collect(meetings, cfg: dict, cache_dir: str) -> dict:
    """Все договорённости из кеша (без вызовов LLM) + список необработанных встреч."""
    items, pending = [], []
    index = cache_index(cache_dir)
    sel = load_selections(cache_dir)
    for m in meetings:
        res = shown_run(m, cfg, cache_dir, index, sel)
        if res is None:
            if not m.trivial:
                pending.append(m.id)
            continue
        for a in res.get("agreements", []):
            runs = valid_runs(m, index)
            items.append(dict(a, meeting=m.id, date=m.date.isoformat(), model=res.get("model", ""),
                              provider=res.get("provider", ""), run_id=res["run_id"],
                              version_n=next((i + 1 for i, r in enumerate(runs) if r["run_id"] == res["run_id"]), 0),
                              versions_total=len(runs), pinned=sel.get(m.id) == res["run_id"],
                              meeting_time=m.start_dt.strftime("%H:%M"), meeting_title=m.title,
                              participants=m.participants))
    return {"items": items, "pending": pending}


def classify(items: List[dict], me: str) -> dict:
    mine_owner, mine_cp, other = [], [], []
    for a in items:
        if me and a.get("owner") == me:
            mine_owner.append(a)
        elif me and a.get("counterparty") == me:
            mine_cp.append(a)
        else:
            other.append(a)
    return {"i_promised": mine_owner, "promised_to_me": mine_cp, "other": other}
