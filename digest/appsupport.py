"""Поддержка приложений (Mac и Windows): настройки автоматики, автозапуск, очередь событий для уведомлений."""
from __future__ import annotations

import os
import plistlib
import sys
import threading
import time
from typing import List

APP_DEFAULTS = {
    "auto_refresh": True,          # страница сама подхватывает новые встречи
    "auto_extract": True,          # извлекать договорённости по завершившимся встречам
    "auto_extract_idle_min": 10,   # встреча «закончилась», если файл не менялся N минут
    "auto_extract_window_h": 24,   # автоматически трогаем только свежие встречи
    "notifications": True,         # уведомления macOS о моих договорённостях
}

IS_WIN = sys.platform == "win32"
AGENT_LABEL = "local.meetings-digest.app"
AGENT_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{AGENT_LABEL}.plist")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Meetings Digest"


def app_settings(cfg: dict) -> dict:
    s = dict(APP_DEFAULTS)
    s.update({k: v for k, v in (cfg.get("app") or {}).items() if k in APP_DEFAULTS})
    for k in ("auto_refresh", "auto_extract", "notifications"):
        s[k] = bool(s[k])
    s["auto_extract_idle_min"] = max(1, int(s["auto_extract_idle_min"] or 10))
    s["auto_extract_window_h"] = max(1, int(s["auto_extract_window_h"] or 24))
    return s


# ---------- запуск при входе (LaunchAgent на Mac, ключ Run в реестре на Windows) ----------

def bundle_path() -> str:
    """Путь к .app (Mac) или к папке установки (Windows), если сервер запущен из приложения."""
    return os.environ.get("MD_APP_BUNDLE", "")


def _win_login_cmd() -> str:
    """Команда автозапуска: pythonw.exe из приложения + winapp.py (его путь задаёт сам winapp)."""
    return os.environ.get("MD_LOGIN_CMD", "")


def launch_at_login() -> bool:
    if IS_WIN:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, RUN_NAME)
            return True
        except OSError:
            return False
    return os.path.exists(AGENT_PATH)


def set_launch_at_login(enabled: bool) -> None:
    if IS_WIN:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if not enabled:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except OSError:
                    pass
                return
            cmd = _win_login_cmd()
            if not cmd:
                raise RuntimeError("доступно только при запуске из приложения")
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, cmd)
        return
    if not enabled:
        if os.path.exists(AGENT_PATH):
            os.remove(AGENT_PATH)
        return
    app = bundle_path()
    if not app:
        raise RuntimeError("доступно только при запуске из приложения")
    os.makedirs(os.path.dirname(AGENT_PATH), exist_ok=True)
    with open(AGENT_PATH, "wb") as fh:
        plistlib.dump({
            "Label": AGENT_LABEL,
            "ProgramArguments": ["/usr/bin/open", "-a", app, "--args", "--background"],
            "RunAtLoad": True,
        }, fh)


# ---------- события для уведомлений ----------

class Events:
    def __init__(self, cap: int = 200):
        self.lock = threading.Lock()
        self.items: List[dict] = []
        self.next_id = 1
        self.cap = cap

    def push(self, title: str, body: str, meeting: str = "") -> None:
        with self.lock:
            self.items.append({"id": self.next_id, "ts": int(time.time() * 1000),
                               "title": title, "body": body, "meeting": meeting})
            self.next_id += 1
            self.items = self.items[-self.cap:]

    def after(self, last_id: int) -> List[dict]:
        with self.lock:
            return [e for e in self.items if e["id"] > last_id]


EVENTS = Events()
UI = Events(cap=20)  # команды странице от оболочки Windows: открыть встречу, настройки, справку
