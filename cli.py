#!/usr/bin/env python3
"""Дайджест встреч: время на встречах по дням и договорённости.

  python3 cli.py people                 участники по числу встреч
  python3 cli.py me                     выбрать себя из списка (сохраняется)
  python3 cli.py time [--from --to]     время на встречах по дням
  python3 cli.py providers [--use ID]   LLM-провайдеры, выбор активного
  python3 cli.py extract [--full] [--provider ID]  извлечь договорённости (кешируется)
  python3 cli.py report [-o report.md]  итоговый Markdown-отчёт
  python3 cli.py serve [--port 8765]    веб-интерфейс
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from digest import agreements, config, llm, summary, titles  # noqa: E402
from digest.loader import load_meetings, people  # noqa: E402
from digest.report import markdown  # noqa: E402
from digest.timecalc import days_report, fmt_dur, weeks_report, in_range  # noqa: E402


def _date(s):
    return dt.date.fromisoformat(s) if s else None


def _need_me(cfg, args) -> str:
    me = getattr(args, "me", None) or cfg.get("me")
    if not me:
        sys.exit("Сначала выбери себя: python3 cli.py me  (или передай --me \"Имя Фамилия\")")
    return me


def cmd_people(cfg, args):
    ms = load_meetings(cfg["transcripts_dir"])
    for i, p in enumerate(people(ms), 1):
        mark = " ← я" if p["name"] == cfg.get("me") else ""
        print(f"{i:3}. {p['name']:<30} {p['meetings']:>3}{mark}")


def cmd_me(cfg, args):
    ms = load_meetings(cfg["transcripts_dir"])
    plist = people(ms)
    if args.name:
        names = [p["name"] for p in plist]
        if args.name not in names:
            sys.exit(f"Нет такого участника: {args.name}")
        choice = args.name
    else:
        shown = plist
        while True:
            for i, p in enumerate(shown, 1):
                print(f"{i:3}. {p['name']:<30} {p['meetings']:>3} встреч")
            ans = input("\nНомер или часть имени (Enter — выход): ").strip()
            if not ans:
                return
            if ans.isdigit() and 1 <= int(ans) <= len(shown):
                choice = shown[int(ans) - 1]["name"]
                break
            filt = [p for p in plist if ans.lower() in p["name"].lower()]
            if len(filt) == 1:
                choice = filt[0]["name"]
                break
            shown = filt or plist
            print("\nНичего не найдено.\n" if not filt else "")
    cfg["me"] = choice
    config.save(cfg)
    print(f"Сохранено: я — {choice}")


def cmd_time(cfg, args):
    me = _need_me(cfg, args)
    ms = load_meetings(cfg["transcripts_dir"])
    days = days_report(ms, me, _date(args.date_from), _date(args.date_to))
    if not days:
        print("Встреч не найдено.")
        return
    for d in days:
        ov = f"  (пересечения {fmt_dur(d['overlap_ms'])})" if d["overlap_ms"] > 30000 else ""
        print(f"{d['date']} {d['weekday']}  {len(d['meetings']):2} встреч  {d['total']:>14}{ov}")
        if args.verbose:
            for m in d["meetings"]:
                print(f"      {m['start']}–{m['end']} {m['duration_min']:5.0f} мин  {', '.join(m['participants'])}")
    total = sum(d["total_ms"] for d in days)
    print("-" * 48)
    for w in weeks_report(days):
        print(f"{w['week']}: {w['days']} дн, {w['meetings']} встреч, {w['total']}")
    print(f"Итого: {fmt_dur(total)} за {len(days)} дн, в среднем {fmt_dur(total // len(days))} в день")


def _pick_provider(cfg, ref):
    if not ref:
        return cfg["llm"]
    for p in cfg["providers"]:
        if ref in (p["id"], p["name"]):
            return p
    sys.exit(f"Нет провайдера «{ref}». Список: python3 cli.py providers")


def cmd_providers(cfg, args):
    if args.use:
        p = _pick_provider(cfg, args.use)
        cfg["active_provider"] = p["id"]
        config.save(cfg)
        print(f"Активный провайдер: {p['name']}")
        return
    for p in cfg["providers"]:
        mark = "*" if p["id"] == cfg["active_provider"] else " "
        key = "ключ в конфиге" if p.get("api_key") else (
            f"ключ из ${p['api_key_env']}" if os.environ.get(p["api_key_env"]) else "без ключа")
        print(f"{mark} {p['id']}  {p['name']:<20} {p['model']:<24} {p['base_url']}  ({key})")
    print("\n* — активный. Сменить: python3 cli.py providers --use <id|имя>. Редактирование — в вебе (⚙ LLM).")


def cmd_extract(cfg, args):
    lcfg = _pick_provider(cfg, args.provider)
    if not llm.is_configured(lcfg):
        sys.exit("LLM не настроен: задай llm.base_url и llm.model в config.json")
    if not llm._api_key(lcfg):
        print(f"⚠ Ключ не найден (ни {lcfg.get('api_key_env')} в env, ни llm.api_key в config.json) — запрос пойдёт без ключа.")
    ms = load_meetings(cfg["transcripts_dir"])
    ms = [m for m in ms if in_range(m.date, _date(args.date_from), _date(args.date_to))]
    if args.only_me:
        me = _need_me(cfg, args)
        ms = [m for m in ms if me in m.participants]
    if args.limit:
        ms = ms[: args.limit]

    def progress(i, n, m, err):
        label = f"[{i}/{n}] {m.date} {m.start_dt:%H:%M} {m.id[:8]}"
        if err:
            print(f"{label}  ОШИБКА: {err}")
        else:
            res = agreements.load_cached(m, lcfg, config.CACHE_DIR) or {}
            print(f"{label}  договорённостей: {len(res.get('agreements', []))}"
                  f"  (запросов {res.get('requests', 0)}, символов {res.get('input_chars', 0)})")

    agreements.run(ms, lcfg, config.CACHE_DIR, full=args.full, force=args.force, on_progress=progress)


def build_report(cfg, me, date_from=None, date_to=None):
    ms = load_meetings(cfg["transcripts_dir"])
    titles.apply_titles(ms, titles.auto_titles(ms), summary.llm_titles(config.CACHE_DIR),
                        titles.load_user_titles(config.CACHE_DIR))
    days = days_report(ms, me, date_from, date_to)
    mine = [m for m in ms if me in m.participants and in_range(m.date, date_from, date_to)]
    col = agreements.collect(mine, cfg["llm"], config.CACHE_DIR)
    return days, weeks_report(days), agreements.classify(col["items"], me), col["pending"]


def cmd_report(cfg, args):
    me = _need_me(cfg, args)
    days, weeks, cl, pending = build_report(cfg, me, _date(args.date_from), _date(args.date_to))
    text = markdown(me, days, weeks, cl, pending)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"Отчёт: {os.path.abspath(args.output)}")
    else:
        print(text)


def cmd_serve(cfg, args):
    import server
    server.serve(args.port, parent_pid=args.parent_pid or 0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", help="папка с расшифровками (по умолчанию из config.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def period(p):
        p.add_argument("--from", dest="date_from", help="YYYY-MM-DD")
        p.add_argument("--to", dest="date_to", help="YYYY-MM-DD")
        p.add_argument("--me", help="кто я (иначе из config.json)")

    sub.add_parser("people")
    p = sub.add_parser("me")
    p.add_argument("name", nargs="?")
    p = sub.add_parser("time")
    period(p)
    p.add_argument("-v", "--verbose", action="store_true", help="показать встречи")
    p = sub.add_parser("extract")
    period(p)
    p.add_argument("--full", action="store_true", help="слать весь текст, а не только фрагменты-кандидаты")
    p.add_argument("--force", action="store_true", help="сделать новую версию даже для обработанных встреч (старые сохраняются)")
    p.add_argument("--only-me", action="store_true", help="только встречи, где я участник")
    p.add_argument("--limit", type=int, help="обработать не больше N встреч")
    p.add_argument("--provider", help="id или имя провайдера (по умолчанию активный)")
    p = sub.add_parser("providers")
    p.add_argument("--use", help="сделать активным провайдера (id или имя)")
    p = sub.add_parser("report")
    period(p)
    p.add_argument("-o", "--output")
    p = sub.add_parser("serve")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--parent-pid", type=int, help="завершиться вместе с этим процессом (для Mac-приложения)")

    args = ap.parse_args()
    cfg = config.load()
    if args.dir:
        cfg["transcripts_dir"] = os.path.expanduser(args.dir)
    {"people": cmd_people, "me": cmd_me, "providers": cmd_providers, "time": cmd_time, "extract": cmd_extract,
     "report": cmd_report, "serve": cmd_serve}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
