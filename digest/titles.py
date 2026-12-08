"""Названия встреч: ручное > от LLM (саммари) > автоматическое по ключевым словам (TF-IDF)."""
from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from typing import Dict, List

from .clean import normalize

TITLES_FILE = "_titles.json"
MIN_LEN = 5
STEM = 6
TOP = 3

# похожие на глаголы формы: инфинитив, прошедшее время, 2-е лицо и т.п.
_VERBISH = re.compile(r"(?:ть|ться|ешь|ете|ишь|ите|ешься|ются|ятся|ал|ил|ял|ел|ался|ился|али|или|ели|ыли|ала|ила|ела|ало|ило|ело|ем|им)$")

_WORD = re.compile(r"[а-яёa-z][а-яёa-z\-]+", re.I)

# частые слова устной речи, которые TF-IDF не всегда отсекает
STOP = set("""
которые который которая которое потому сейчас просто вообще значит нужно можно давай давайте смотри короче
здесь сделать будет будем этого этому этот такой такая такие только также почему какой какая какие когда
через тогда чтобы вроде типа именно честно наверное получается говорю говорит говорил сказал сказали понял
поняла понятно хорошо отлично ладно слушай слушайте кстати конечно действительно может могут может-быть
потом сначала вообще-то например правильно спасибо пожалуйста привет здорово всего всем всех сегодня
завтра вчера немножко немного где-то какой-то что-то кто-то как-то какие-то вопрос вопросы смысле момент
моменты работать делать сделаем делаем посмотреть посмотрим нормально минутку секунду подожди окей
надо было были была было есть если тоже очень много мало между после перед более менее самое самый
""".split())


def _tokens(text: str) -> List[str]:
    return [w.lower().replace("ё", "е") for w in _WORD.findall(text)]


def auto_titles(meetings) -> Dict[str, str]:
    """TF-IDF по основам слов (первые STEM букв) с учётом всего архива."""
    docs: Dict[str, Counter] = {}
    forms: Dict[str, Dict[str, Counter]] = {}
    for m in meetings:
        names = {t.lower().replace("ё", "е")[:STEM] for p in m.participants for t in p.split() if len(t) >= 3}
        tf, fm = Counter(), {}
        for c in m.chunks:
            for w in _tokens(normalize(c.text)):
                if len(w) < MIN_LEN or w in STOP or "-" in w or _VERBISH.search(w):
                    continue
                st = w[:STEM]
                if st in names:
                    continue
                tf[st] += 1
                fm.setdefault(st, Counter())[w] += 1
        docs[m.id], forms[m.id] = tf, fm
    n = len(docs) or 1
    df = Counter()
    for tf in docs.values():
        df.update(tf.keys())
    out = {}
    for mid, tf in docs.items():
        scored = sorted(((cnt * math.log(n / df[st]), st) for st, cnt in tf.items() if cnt >= 3 and df[st] < n * 0.5),
                        reverse=True)
        words = [forms[mid][st].most_common(1)[0][0] for _, st in scored[:TOP]]
        out[mid] = ", ".join(words).capitalize() if words else ""
    return out


def load_user_titles(cache_dir: str) -> Dict[str, str]:
    try:
        with open(os.path.join(cache_dir, TITLES_FILE), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def set_user_title(cache_dir: str, meeting_id: str, title: str) -> None:
    """Пустое название — сбросить ручное."""
    titles = load_user_titles(cache_dir)
    title = re.sub(r"\s+", " ", title or "").strip()[:200]
    if title:
        titles[meeting_id] = title
    else:
        titles.pop(meeting_id, None)
    os.makedirs(cache_dir, exist_ok=True)
    with open(os.path.join(cache_dir, TITLES_FILE), "w", encoding="utf-8") as fh:
        json.dump(titles, fh, ensure_ascii=False, indent=1)


def apply_titles(meetings, auto: Dict[str, str], llm_titles: Dict[str, str], user: Dict[str, str]) -> None:
    for m in meetings:
        if user.get(m.id):
            m.title, m.title_source = user[m.id], "user"
        elif llm_titles.get(m.id):
            m.title, m.title_source = llm_titles[m.id], "llm"
        elif auto.get(m.id):
            m.title, m.title_source = auto[m.id], "auto"
        else:
            m.title, m.title_source = f"Встреча {m.start_dt:%H:%M}", "auto"
