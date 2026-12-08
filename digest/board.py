"""Канбан-доска договорённостей и скрытые («неактуальные») договорённости.

Хранится в <cache>/_board.json. Карточка доски — задача, в которую входит одна или
несколько договорённостей. Договорённость в карточке — снимок её полей, поэтому
переживает повторное извлечение и удаление версий.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from typing import Dict, List, Optional, Tuple

BOARD_FILE = "_board.json"
COLUMNS = ("new", "doing", "done")
ITEM_FIELDS = ("what", "owner", "counterparty", "deadline_date", "deadline_text", "quote", "time",
               "meeting", "meeting_title", "meeting_time", "date")
CARD_META = ("id", "title", "column", "task", "task_ref", "added_ms", "updated_ms", "items")
_LOCK = threading.Lock()


def agreement_key(meeting_id: str, what: str) -> str:
    norm = re.sub(r"\W+", " ", (what or "").lower().replace("ё", "е")).strip()
    return hashlib.sha1(f"{meeting_id}|{norm}".encode("utf-8")).hexdigest()[:16]


def _path(cache_dir: str) -> str:
    return os.path.join(cache_dir, BOARD_FILE)


def _now() -> int:
    return int(time.time() * 1000)


def _snapshot(item: dict) -> dict:
    snap = {f: str(item.get(f) or "") for f in ITEM_FIELDS}
    snap["key"] = item.get("key") or agreement_key(snap["meeting"], snap["what"])
    return snap


def _migrate(card: dict) -> dict:
    """Карточки первой версии (одна договорённость, поля прямо в карточке) → карточка с items."""
    if "items" in card:
        return card
    item = _snapshot(card)
    item["key"] = card.get("key") or item["key"]
    out = {k: card[k] for k in ("column", "task", "task_ref", "added_ms", "updated_ms") if k in card}
    out.update(id=item["key"], title="", items=[item])
    return out


def load(cache_dir: str) -> dict:
    try:
        with open(_path(cache_dir), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["cards"] = [_migrate(c) for c in data.get("cards") or [] if isinstance(c, dict)]
    data["cards"] = [c for c in data["cards"] if c.get("items")]
    data.setdefault("hidden", {})
    return data


def _save(cache_dir: str, data: dict) -> None:
    os.makedirs(cache_dir, exist_ok=True)
    tmp = _path(cache_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _path(cache_dir))


def _card(data: dict, card_id: str) -> Optional[dict]:
    return next((c for c in data["cards"] if c.get("id") == card_id), None)


def _card_of(data: dict, key: str) -> Tuple[Optional[dict], Optional[dict]]:
    for c in data["cards"]:
        for it in c["items"]:
            if it.get("key") == key:
                return c, it
    return None, None


def _new_card(items: List[dict], column: str = "new") -> dict:
    now = _now()
    return {"id": uuid.uuid4().hex[:12], "title": "", "column": column, "task": False, "task_ref": "",
            "added_ms": now, "updated_ms": now, "items": items}


def _detach(data: dict, key: str) -> Optional[dict]:
    """Вынуть договорённость из её карточки; пустая карточка удаляется."""
    card, it = _card_of(data, key)
    if card is None:
        return None
    card["items"].remove(it)
    card["updated_ms"] = _now()
    if not card["items"]:
        data["cards"].remove(card)
    return it


def add(cache_dir: str, item: dict, card_id: str = "") -> dict:
    """Положить договорённость на доску: новой карточкой в «Новые» или в задачу card_id.

    Если договорённость уже на доске и card_id не задан — вернётся её карточка;
    если задан — договорённость переедет в эту задачу.
    """
    snap = _snapshot(item)
    with _LOCK:
        data = load(cache_dir)
        data["hidden"].pop(snap["key"], None)
        cur, _ = _card_of(data, snap["key"])
        target = _card(data, card_id) if card_id else None
        if card_id and target is None:
            raise KeyError("нет такой задачи")
        if cur is not None and (target is None or target is cur):
            _save(cache_dir, data)
            return cur
        if cur is not None:
            snap = _detach(data, snap["key"]) or snap
        if target is not None:
            target["items"].append(snap)
            target["updated_ms"] = _now()
            card = target
        else:
            card = _new_card([snap])
            data["cards"].append(card)
        _save(cache_dir, data)
        return card


def update(cache_dir: str, card_id: str, column: Optional[str] = None, task: Optional[bool] = None,
           task_ref: Optional[str] = None, title: Optional[str] = None) -> Optional[dict]:
    if column is not None and column not in COLUMNS:
        raise ValueError("bad column")
    with _LOCK:
        data = load(cache_dir)
        card = _card(data, card_id)
        if card is None:
            return None
        if column is not None and column != card.get("column"):
            card["column"] = column
            data["cards"].remove(card)  # перемещённая карточка — в конец колонки
            data["cards"].append(card)
        if task is not None:
            card["task"] = bool(task)
        if task_ref is not None:
            card["task_ref"] = str(task_ref).strip()[:500]
        if title is not None:
            card["title"] = str(title).strip()[:300]
        card["updated_ms"] = _now()
        _save(cache_dir, data)
        return card


def merge(cache_dir: str, src_id: str, dst_id: str) -> Optional[dict]:
    """Объединить две карточки в одну задачу (dst); src исчезает."""
    if src_id == dst_id:
        return None
    with _LOCK:
        data = load(cache_dir)
        src, dst = _card(data, src_id), _card(data, dst_id)
        if src is None or dst is None:
            return None
        if not dst.get("title") and len(dst["items"]) == 1:
            dst["title"] = dst["items"][0]["what"]  # у задачи из нескольких пунктов должно быть своё название
        dst["items"].extend(src["items"])
        dst["task"] = bool(dst.get("task") or src.get("task"))
        dst["task_ref"] = dst.get("task_ref") or src.get("task_ref") or ""
        dst["updated_ms"] = _now()
        data["cards"].remove(src)
        _save(cache_dir, data)
        return dst


def split(cache_dir: str, key: str) -> Optional[dict]:
    """Вынести договорённость из задачи в отдельную карточку в той же колонке."""
    with _LOCK:
        data = load(cache_dir)
        card, _ = _card_of(data, key)
        if card is None or len(card["items"]) < 2:
            return card
        it = _detach(data, key)
        new = _new_card([it], card.get("column", "new"))
        data["cards"].append(new)
        _save(cache_dir, data)
        return new


def remove(cache_dir: str, card_id: str, hide: bool = True) -> bool:
    """Удалить задачу целиком; все её договорённости помечаются неактуальными."""
    with _LOCK:
        data = load(cache_dir)
        card = _card(data, card_id)
        if card is None:
            return False
        data["cards"].remove(card)
        if hide:
            now = _now()
            for it in card["items"]:
                data["hidden"][it["key"]] = now
        _save(cache_dir, data)
        return True


def set_hidden(cache_dir: str, key: str, hidden: bool) -> None:
    """Скрыть договорённость (и убрать её из задачи на доске) или вернуть в список."""
    with _LOCK:
        data = load(cache_dir)
        if hidden:
            data["hidden"][key] = _now()
            _detach(data, key)
        else:
            data["hidden"].pop(key, None)
        _save(cache_dir, data)


def annotate(items: List[dict], data: dict) -> List[dict]:
    """Проставить договорённостям ключ, задачу на доске, её колонку, пометку и скрытость."""
    where: Dict[str, dict] = {it["key"]: c for c in data.get("cards", []) for it in c["items"]}
    hidden = data.get("hidden", {})
    for a in items:
        key = agreement_key(a.get("meeting", ""), a.get("what", ""))
        c = where.get(key)
        a["key"] = key
        a["card_id"] = c["id"] if c else ""
        a["card_size"] = len(c["items"]) if c else 0
        a["board_column"] = c.get("column", "new") if c else ""
        a["task"] = bool(c and c.get("task"))
        a["task_ref"] = c.get("task_ref", "") if c else ""
        a["hidden"] = key in hidden
    return items
