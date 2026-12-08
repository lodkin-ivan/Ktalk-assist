"""Локальный веб-интерфейс (только stdlib, слушает 127.0.0.1)."""
from __future__ import annotations

import datetime as dt
import glob
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from digest import agreements, appsupport, board, config, llm, summary, titles
from digest.clean import to_turns
from digest.loader import dir_signature, load_meetings, people
from digest.timecalc import days_report, in_range, weeks_report

WEB_DIR = os.path.join(config.ROOT, "web")
VERSION = "1.0"
_vf = os.path.join(config.ROOT, "VERSION")
if os.path.exists(_vf):
    with open(_vf, encoding="utf-8") as _fh:
        VERSION = _fh.read().strip() or VERSION


class Store:
    """Встречи в памяти; перечитываются, если папка изменилась."""

    def __init__(self):
        self.lock = threading.Lock()
        self.sig = None
        self.meetings = []
        self.auto_titles = {}
        self.job = {"running": False, "done": 0, "total": 0, "errors": [], "current": ""}

    def get(self, cfg):
        with self.lock:
            sig = (cfg["transcripts_dir"], dir_signature(cfg["transcripts_dir"]))
            if sig != self.sig:
                self.meetings = load_meetings(cfg["transcripts_dir"])
                self.auto_titles = titles.auto_titles(self.meetings)
                self.sig = sig
            # названия дёшево пересчитываются на каждый запрос: ручные правки и саммари видны сразу
            titles.apply_titles(self.meetings, self.auto_titles, summary.llm_titles(config.CACHE_DIR),
                                titles.load_user_titles(config.CACHE_DIR))
            return self.meetings


STORE = Store()


def _d(q, key):
    v = (q.get(key) or [""])[0]
    try:
        return dt.date.fromisoformat(v) if v else None
    except ValueError:
        return None


def _filter(ms, me, q):
    return [m for m in ms if (not me or me in m.participants) and in_range(m.date, _d(q, "from"), _d(q, "to"))]


def _find(ms, mid):
    return next((m for m in ms if m.id == mid), None)


def _providers_public(cfg):
    """Провайдеры без ключей: только признак, что ключ есть."""
    out = []
    for p in cfg["providers"]:
        q = {k: v for k, v in p.items() if k != "api_key"}
        q["has_key"] = bool(p.get("api_key"))
        q["env_key_set"] = bool(os.environ.get(p.get("api_key_env") or ""))
        out.append(q)
    return {"active_provider": cfg["active_provider"], "providers": out}


def _run_job(ms, cfg, full, force=False):
    job = STORE.job

    def progress(i, n, m, err):
        job["done"] = i
        job["current"] = f"{m.date} {m.start_dt:%H:%M}"
        if err:
            job["errors"].append(f"{m.date} {m.start_dt:%H:%M} {m.id[:8]}: {err}")

    try:
        agreements.run(ms, cfg["llm"], config.CACHE_DIR, full=full, force=force, on_progress=progress)
    finally:
        job["running"] = False


# ---------- автоизвлечение в фоне ----------
AUTO_FAILED = {}  # meeting_id → время неудачи (не долбим упавший провайдер)
AUTO_RETRY_S = 1800


def _auto_candidates(cfg, st):
    ms = STORE.get(cfg)
    me = cfg.get("me", "")
    now = time.time()
    index = agreements.cache_index(config.CACHE_DIR)
    out = []
    for m in ms:
        if m.trivial or (me and me not in m.participants):
            continue
        try:
            age = now - os.path.getmtime(m.file)
        except OSError:
            continue
        if age < st["auto_extract_idle_min"] * 60 or age > st["auto_extract_window_h"] * 3600:
            continue
        if agreements.valid_runs(m, index) or now - AUTO_FAILED.get(m.id, 0) < AUTO_RETRY_S:
            continue
        out.append(m)
    return out


def _notify_mine(cfg, m, res):
    me = cfg.get("me", "")
    if not me:
        return
    cl = agreements.classify(res.get("agreements") or [], me)
    mine = cl["i_promised"] + cl["promised_to_me"]
    if not mine:
        return
    parts = []
    if cl["i_promised"]:
        parts.append(f"я обещал: {len(cl['i_promised'])}")
    if cl["promised_to_me"]:
        parts.append(f"мне обещали: {len(cl['promised_to_me'])}")
    appsupport.EVENTS.push(f"Договорённости: {m.title}", f"{', '.join(parts).capitalize()}. {mine[0]['what']}", m.id)


def auto_tick():
    cfg = config.load()
    st = appsupport.app_settings(cfg)
    if not st["auto_extract"] or STORE.job["running"] or not llm.is_configured(cfg["llm"]):
        return
    todo = _auto_candidates(cfg, st)
    if not todo:
        return
    prov = cfg["llm"]
    job = {"running": True, "done": 0, "total": len(todo), "errors": [], "current": "", "provider": prov["name"],
           "auto": True}
    STORE.job = job
    try:
        for i, m in enumerate(todo, 1):
            job["current"] = f"{m.date} {m.start_dt:%H:%M}"
            try:
                res = agreements.process_meeting(m, prov, config.CACHE_DIR)
                if st["notifications"]:
                    _notify_mine(cfg, m, res)
            except Exception as e:
                AUTO_FAILED[m.id] = time.time()
                job["errors"].append(f"{m.date} {m.start_dt:%H:%M} {m.id[:8]}: {e}")
            job["done"] = i
    finally:
        job["running"] = False


def _auto_loop(interval=60):
    time.sleep(5)
    while True:
        try:
            auto_tick()
        except Exception as e:  # фоновый поток не должен падать
            print("auto-extract:", e)
        time.sleep(interval)


def _alive(pid):
    if sys.platform == "win32":  # os.kill(pid, 0) на Windows не проверяет, а завершает процесс
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _watch_parent(pid):
    """Если приложение-родитель умерло — завершаемся, чтобы не держать порт."""
    while True:
        time.sleep(3)
        if not _alive(pid):
            os._exit(0)


def _rev(cfg):
    """Отпечаток данных: меняется при новых встречах, извлечении, переименовании."""
    h = hashlib.md5(repr(dir_signature(cfg["transcripts_dir"])).encode())
    for d in (config.CACHE_DIR, os.path.join(config.CACHE_DIR, summary.SUBDIR)):
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                p = os.path.join(d, name)
                if os.path.isfile(p):
                    h.update(f"{name}:{os.path.getmtime(p)}".encode())
    return h.hexdigest()


def _app_public(cfg):
    st = appsupport.app_settings(cfg)
    st["launch_at_login"] = appsupport.launch_at_login()
    st["in_app"] = bool(appsupport.bundle_path())
    st["platform"] = "win" if sys.platform == "win32" else "mac"
    d = cfg["transcripts_dir"]
    st["transcripts_dir"] = d
    st["dir_ok"] = os.path.isdir(d)
    st["dir_files"] = len(glob.glob(os.path.join(d, "*.jsonl"))) if st["dir_ok"] else 0
    st["dir_env"] = bool(os.environ.get("TRANSCRIPTS_DIR"))
    return st


_PS_PICK = r"""
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form -Property @{TopMost=$true; ShowInTaskbar=$false}
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = 'Папка с расшифровками'
$d.ShowNewFolderButton = $false
if ($env:MD_PICK_START -and (Test-Path -LiteralPath $env:MD_PICK_START)) { $d.SelectedPath = $env:MD_PICK_START }
if ($d.ShowDialog($owner) -eq 'OK') { [Console]::OutputEncoding = [Text.Encoding]::UTF8; $d.SelectedPath }
"""


def _pick_dir_win(start):
    import base64
    enc = base64.b64encode(_PS_PICK.encode("utf-16-le")).decode()
    r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                       capture_output=True, timeout=600, env=dict(os.environ, MD_PICK_START=start),
                       creationflags=0x08000000)  # CREATE_NO_WINDOW
    path = r.stdout.decode("utf-8", "replace").strip()
    if len(path) > 3:  # «C:\\» оставляем как есть
        path = path.rstrip("\\/")
    return path or None


def _pick_dir(start):
    """Системный диалог выбора папки (osascript / PowerShell); None — если отменили."""
    if sys.platform == "win32":
        return _pick_dir_win(start)
    loc = f' default location (POSIX file "{start}")' if os.path.isdir(start) else ""
    script = f'POSIX path of (choose folder with prompt "Папка с расшифровками"{loc})'
    r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=600)
    path = r.stdout.strip()
    return path.rstrip("/") or None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        cfg = config.load()
        me = (q.get("me") or [""])[0]

        if url.path in ("/", "/index.html"):
            with open(os.path.join(WEB_DIR, "index.html"), "rb") as fh:
                body = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if url.path == "/favicon.ico":
            ico = os.path.join(config.ROOT, "icon.ico")
            if not os.path.exists(ico):
                return self._json({"error": "not found"}, 404)
            with open(ico, "rb") as fh:
                body = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/x-icon")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if url.path == "/api/ui":
            after = int((q.get("after") or ["0"])[0] or 0)
            return self._json({"commands": appsupport.UI.after(after)})

        ms = STORE.get(cfg)
        if url.path == "/api/config":
            return self._json({"me": cfg.get("me", ""), "dir": cfg["transcripts_dir"],
                               "data_dir": config.DATA_DIR, "version": VERSION,
                               "llm_configured": llm.is_configured(cfg["llm"]),
                               "model": cfg["llm"].get("model"),
                               "key_set": bool(llm._api_key(cfg["llm"])),
                               **_providers_public(cfg)})
        if url.path == "/api/providers":
            return self._json(_providers_public(cfg))
        if url.path == "/api/people":
            return self._json(people(ms))
        if url.path == "/api/days":
            days = days_report(ms, me, _d(q, "from"), _d(q, "to"))
            return self._json({"days": days, "weeks": weeks_report(days)})
        if url.path == "/api/agreements":
            mid = (q.get("meeting") or [""])[0]
            sel = [m for m in [_find(ms, mid)] if m] if mid else _filter(ms, me, q)
            col = agreements.collect(sel, cfg["llm"], config.CACHE_DIR)
            board.annotate(col["items"], board.load(config.CACHE_DIR))
            return self._json(dict(agreements.classify(col["items"], me), pending=col["pending"]))
        if url.path == "/api/board":
            return self._json({"cards": board.load(config.CACHE_DIR)["cards"]})
        if url.path == "/api/meeting":
            mid = (q.get("id") or [""])[0]
            m = next((m for m in ms if m.id == mid), None)
            if not m:
                return self._json({"error": "not found"}, 404)
            return self._json(dict(m.summary(), lines=[
                {"time": t.line()[1:6], "speaker": t.speaker, "text": t.text} for t in to_turns(m.chunks)]))
        if url.path == "/api/summary":
            mid = (q.get("id") or [""])[0]
            m = next((m for m in ms if m.id == mid), None)
            if not m:
                return self._json({"error": "not found"}, 404)
            return self._json({"meeting": m.summary(), "stats": summary.stats(m, me),
                               "summary": summary.latest(m, config.CACHE_DIR)})
        if url.path == "/api/versions":
            mid = (q.get("id") or [""])[0]
            m = next((m for m in ms if m.id == mid), None)
            if not m:
                return self._json({"error": "not found"}, 404)
            return self._json(agreements.versions(m, cfg["llm"], config.CACHE_DIR))
        if url.path == "/api/status":
            return self._json(STORE.job)
        if url.path == "/api/rev":
            return self._json({"rev": _rev(cfg), "job_running": STORE.job["running"]})
        if url.path == "/api/app-settings":
            return self._json(_app_public(cfg))
        if url.path == "/api/events":
            try:
                after = int((q.get("after") or ["0"])[0])
            except ValueError:
                after = 0
            return self._json({"events": appsupport.EVENTS.after(after)})
        if url.path == "/api/today":
            who = me or cfg.get("me", "")
            today = dt.date.today()
            days = days_report(ms, who, today, today) if who else []
            d = days[0] if days else None
            pend = [m for m in ms if m.date == today and (not who or who in m.participants) and not m.trivial]
            col = agreements.collect(pend, cfg["llm"], config.CACHE_DIR)
            return self._json({"me": who, "date": today.isoformat(), "total": d["total"] if d else "0 мин",
                               "meetings": len(d["meetings"]) if d else 0, "pending": len(col["pending"]),
                               "job": STORE.job})
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        cfg = config.load()

        if url.path == "/api/pick-dir":
            try:
                return self._json({"path": _pick_dir(cfg["transcripts_dir"])})
            except Exception as e:
                return self._json({"path": None, "error": str(e)}, 500)
        if url.path == "/api/app-settings":
            if "transcripts_dir" in body:
                d = os.path.abspath(os.path.expanduser(str(body["transcripts_dir"]).strip()))
                if not os.path.isdir(d):
                    return self._json(dict(_app_public(cfg), error=f"Папка не найдена: {d}"), 400)
                cfg["transcripts_dir"] = d
            cur = appsupport.app_settings(cfg)
            for k in appsupport.APP_DEFAULTS:
                if k in body:
                    cur[k] = body[k]
            cfg["app"] = appsupport.app_settings({"app": cur})
            config.save(cfg)
            if "launch_at_login" in body:
                try:
                    appsupport.set_launch_at_login(bool(body["launch_at_login"]))
                except Exception as e:
                    return self._json(dict(_app_public(cfg), error=str(e)), 400)
            return self._json(_app_public(cfg))
        if url.path == "/api/me":
            cfg["me"] = body.get("me", "")
            config.save(cfg)
            return self._json({"ok": True})
        if url.path == "/api/providers":
            # сохранить весь список; пустой api_key = оставить прежний ключ
            old = {p["id"]: p for p in cfg["providers"]}
            provs = []
            for p in body.get("providers") or []:
                p = dict(p)
                prev = old.get(p.get("id") or "")
                if p.pop("api_key_clear", False):
                    p["api_key"] = ""
                elif not p.get("api_key") and prev:
                    p["api_key"] = prev.get("api_key", "")
                provs.append(config.normalize_provider(p))
            if not provs:
                return self._json({"error": "нужен хотя бы один провайдер"}, 400)
            cfg["providers"] = provs
            ids = {p["id"] for p in provs}
            cfg["active_provider"] = body.get("active") if body.get("active") in ids else provs[0]["id"]
            config.save(cfg)
            return self._json(_providers_public(config.load()))
        if url.path == "/api/providers/active":
            if body.get("id") not in {p["id"] for p in cfg["providers"]}:
                return self._json({"error": "нет такого провайдера"}, 400)
            cfg["active_provider"] = body["id"]
            config.save(cfg)
            return self._json({"ok": True})
        if url.path == "/api/providers/test":
            p = dict(body.get("provider") or {})
            prev = next((x for x in cfg["providers"] if x["id"] == p.get("id")), None)
            if not p.get("api_key") and prev:
                p["api_key"] = prev.get("api_key", "")
            p = config.normalize_provider(p)
            if not llm.is_configured(p):
                return self._json({"ok": False, "error": "укажи base_url и model"})
            t0 = time.time()
            try:
                reply = llm.chat(dict(p, timeout=min(p["timeout"], 60)),
                                 [{"role": "user", "content": 'Ответь JSON-объектом {"ok": true}'}], retries=0)
                return self._json({"ok": True, "reply": reply[:200], "ms": int((time.time() - t0) * 1000)})
            except Exception as e:
                return self._json({"ok": False, "error": str(e)[:400], "ms": int((time.time() - t0) * 1000)})
        if url.path == "/api/meeting/title":
            m = next((m for m in STORE.get(cfg) if m.id == body.get("id")), None)
            if not m:
                return self._json({"error": "not found"}, 404)
            titles.set_user_title(config.CACHE_DIR, m.id, body.get("title", ""))
            m = _find(STORE.get(cfg), m.id) or m  # папка могла перечитаться — берём свежий объект
            return self._json({"ok": True, "title": m.title, "title_source": m.title_source})
        if url.path == "/api/summary":
            m = next((m for m in STORE.get(cfg) if m.id == body.get("id")), None)
            if not m:
                return self._json({"error": "not found"}, 404)
            prov = config.active(cfg, body.get("provider") or "")
            if not llm.is_configured(prov):
                return self._json({"error": "у провайдера не заданы base_url / model"}, 400)
            try:
                res = summary.generate(m, prov, config.CACHE_DIR)
            except Exception as e:
                return self._json({"error": str(e)[:500]}, 502)
            m = _find(STORE.get(cfg), m.id) or m
            return self._json({"summary": res, "meeting": m.summary()})
        if url.path == "/api/meeting/extract":
            m = _find(STORE.get(cfg), body.get("id", ""))
            if not m:
                return self._json({"error": "not found"}, 404)
            prov = config.active(cfg, body.get("provider") or "")
            if not llm.is_configured(prov):
                return self._json({"error": "у провайдера не заданы base_url / model"}, 400)
            try:  # кнопка в карточке — всегда новая версия, старые сохраняются
                res = agreements.process_meeting(m, prov, config.CACHE_DIR, full=bool(body.get("full")), force=True)
            except Exception as e:
                return self._json({"error": str(e)[:500]}, 502)
            return self._json({"ok": True, "count": len(res.get("agreements") or [])})
        if url.path == "/api/versions/select":
            mid, rid = body.get("meeting", ""), body.get("run_id", "")
            if rid and not agreements.RUN_ID_RX.match(rid):
                return self._json({"error": "bad run_id"}, 400)
            agreements.select_version(config.CACHE_DIR, mid, rid)
            return self._json({"ok": True})
        if url.path == "/api/versions/delete":
            if STORE.job["running"]:
                return self._json({"error": "дождись окончания извлечения"}, 409)
            ok = agreements.delete_version(config.CACHE_DIR, body.get("run_id", ""))
            return self._json({"ok": ok}, 200 if ok else 404)
        if url.path == "/api/board/add":
            item = body.get("item") or {}
            if not item.get("what") or not item.get("meeting"):
                return self._json({"error": "нужны what и meeting"}, 400)
            try:
                card = board.add(config.CACHE_DIR, item, str(body.get("card") or ""))
            except KeyError as e:
                return self._json({"error": str(e)}, 404)
            return self._json({"ok": True, "card": card})
        if url.path == "/api/board/update":
            try:
                card = board.update(config.CACHE_DIR, str(body.get("id", "")), column=body.get("column"),
                                    task=body.get("task"), task_ref=body.get("task_ref"), title=body.get("title"))
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            return self._json({"ok": bool(card), "card": card}, 200 if card else 404)
        if url.path == "/api/board/merge":
            card = board.merge(config.CACHE_DIR, str(body.get("src", "")), str(body.get("dst", "")))
            return self._json({"ok": bool(card), "card": card}, 200 if card else 404)
        if url.path == "/api/board/split":
            card = board.split(config.CACHE_DIR, str(body.get("key", "")))
            return self._json({"ok": bool(card), "card": card}, 200 if card else 404)
        if url.path == "/api/board/remove":
            ok = board.remove(config.CACHE_DIR, str(body.get("id", "")), hide=body.get("hide", True) is not False)
            return self._json({"ok": ok}, 200 if ok else 404)
        if url.path == "/api/agreements/hide":
            key = str(body.get("key", ""))
            if not key:
                return self._json({"error": "нужен key"}, 400)
            board.set_hidden(config.CACHE_DIR, key, bool(body.get("hidden", True)))
            return self._json({"ok": True})
        if url.path == "/api/run":
            if STORE.job["running"]:
                return self._json({"error": "уже выполняется"}, 409)
            cfg["llm"] = config.active(cfg, body.get("provider") or "")
            if not llm.is_configured(cfg["llm"]):
                return self._json({"error": "у провайдера не заданы base_url / model"}, 400)
            q = {k: [v] for k, v in body.items() if isinstance(v, str)}
            ms = [m for m in _filter(STORE.get(cfg), body.get("me", ""), q) if not m.trivial]
            force = bool(body.get("force"))
            if not force:
                ms = [m for m in ms if agreements.load_cached(m, cfg["llm"], config.CACHE_DIR) is None]
            STORE.job = {"running": True, "done": 0, "total": len(ms), "errors": [], "current": "",
                         "provider": cfg["llm"]["name"]}
            threading.Thread(target=_run_job, args=(ms, cfg, bool(body.get("full")), force), daemon=True).start()
            return self._json({"ok": True, "total": len(ms)})
        self._json({"error": "not found"}, 404)


def serve(port: int = 8765, parent_pid: int = 0):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    if not os.environ.get("MD_NO_AUTO"):
        threading.Thread(target=_auto_loop, daemon=True).start()
    if parent_pid:
        threading.Thread(target=_watch_parent, args=(parent_pid,), daemon=True).start()
    print(f"Открой http://127.0.0.1:{port}  (Ctrl+C — остановить)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
