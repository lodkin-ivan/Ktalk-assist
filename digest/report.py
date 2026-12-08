"""Markdown-отчёт."""
from __future__ import annotations

from typing import List

from .timecalc import fmt_dur


def _agreement_line(a: dict, show_owner: bool = True) -> str:
    parts = [f"**{a['what']}**"]
    who = []
    if show_owner and a.get("owner"):
        who.append(a["owner"])
    if a.get("counterparty"):
        who.append("→ " + a["counterparty"])
    if who:
        parts.append(" ".join(who))
    dl = a.get("deadline_date") or a.get("deadline_text")
    if dl:
        parts.append(f"срок: {dl}")
    src = f"{a['date']} {a.get('time') or a.get('meeting_time', '')}".strip()
    parts.append(f"_{src}_")
    line = "- " + " · ".join(parts)
    if a.get("quote"):
        line += f"\n  > {a['quote']}"
    return line


def _section(title: str, items: List[dict], show_owner: bool = True) -> List[str]:
    out = [f"## {title} ({len(items)})", ""]
    if not items:
        out += ["_нет_", ""]
        return out
    for a in sorted(items, key=lambda x: (x.get("deadline_date") or "9999", x["date"], x.get("time", ""))):
        out.append(_agreement_line(a, show_owner))
    out.append("")
    return out


def markdown(me: str, days: List[dict], weeks: List[dict], classified: dict, pending: List[str]) -> str:
    total = sum(d["total_ms"] for d in days)
    n_meet = sum(len(d["meetings"]) for d in days)
    L = [f"# Встречи и договорённости — {me}", ""]
    if days:
        L.append(f"Период: {days[0]['date']} — {days[-1]['date']} · дней: {len(days)} · встреч: {n_meet} · "
                 f"всего на встречах: **{fmt_dur(total)}** · в среднем в день: {fmt_dur(total // len(days))}")
        L.append("")
    if pending:
        L += [f"> ⚠ Договорённости ещё не извлечены для {len(pending)} встреч — запусти `python cli.py extract`.", ""]

    L += _section("Я обещал", classified["i_promised"], show_owner=False)
    L += _section("Мне обещали", classified["promised_to_me"])

    L += ["## Время на встречах по неделям", "", "| Неделя | Дней | Встреч | Время |", "|---|---|---|---|"]
    for w in weeks:
        L.append(f"| {w['week']} | {w['days']} | {w['meetings']} | {w['total']} |")
    L.append("")

    L += ["## Время на встречах по дням", "",
          "| Дата | День | Встреч | Время | Пересечения | Моя доля речи |", "|---|---|---|---|---|---|"]
    for d in days:
        ov = fmt_dur(d["overlap_ms"]) if d["overlap_ms"] > 30000 else "—"
        L.append(f"| {d['date']} | {d['weekday']} | {len(d['meetings'])} | {d['total']} | {ov} | "
                 f"{round(d['my_speech_share'] * 100)}% |")
    L.append("")

    L += _section("Прочие договорённости", classified["other"])

    L += ["## Встречи", ""]
    for d in days:
        L.append(f"### {d['date']} ({d['weekday']}) — {d['total']}")
        for m in d["meetings"]:
            ppl = ", ".join(m["participants"])
            t = f"**{m['title']}** — " if m.get("title") else ""
            L.append(f"- {m['start']}–{m['end']} ({m['duration_min']:.0f} мин) — {t}{ppl} · `{m['file']}`")
        L.append("")
    return "\n".join(L)
