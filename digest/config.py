"""Конфиг: config.json рядом с cli.py (или в MD_DATA_DIR), переопределения из env.

MD_DATA_DIR задаёт установленное приложение: код лежит внутри .app (только чтение),
а config.json и cache/ — в ~/Library/Application Support/Meetings Digest.
Если config.json ещё нет, стартовые значения берутся из seed_config.json рядом с кодом.

LLM-провайдеры хранятся списком `providers`, активный — `active_provider`.
После load() в cfg["llm"] лежат настройки активного провайдера (остальной код
работает с ним), cfg["providers"] — полный список.
"""
from __future__ import annotations

import json
import os
import re
import sys
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.expanduser(os.environ.get("MD_DATA_DIR") or ROOT)
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
SEED_PATH = os.path.join(ROOT, "seed_config.json")
if sys.platform == "win32":  # Electron-приложения на Windows хранят данные в %APPDATA%
    KTALK_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "ktalk-assist", "transcripts")
else:
    KTALK_DIR = os.path.expanduser("~/Library/Application Support/ktalk-assist/transcripts")

PROVIDER_DEFAULTS = {
    "id": "",
    "name": "",
    "base_url": "https://api.openai.com/v1",
    "model": "gpt-4o-mini",
    "api_key_env": "LLM_API_KEY",
    "api_key": "",
    "temperature": 0,
    "json_mode": True,
    "verify_ssl": True,
    "max_chars": 24000,
    "timeout": 300,
    "reasoning_effort": "",  # "" — не передавать; none/low/medium/high
}

DEFAULTS = {
    "transcripts_dir": KTALK_DIR if os.path.isdir(KTALK_DIR) else os.path.expanduser("~/Documents/transcripts"),
    "me": "",
    "active_provider": "",
    "providers": [],
}

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def normalize_provider(p: dict) -> dict:
    out = dict(PROVIDER_DEFAULTS)
    out.update({k: v for k, v in (p or {}).items() if k in PROVIDER_DEFAULTS})
    if not out["id"]:
        out["id"] = new_id()
    if not out["name"]:
        out["name"] = out["model"] or out["id"]
    # частая ошибка: в api_key_env вставлен сам ключ
    if out["api_key_env"] and not _ENV_NAME.fullmatch(out["api_key_env"]):
        out["api_key"] = out["api_key"] or out["api_key_env"]
        out["api_key_env"] = "LLM_API_KEY"
    for k in ("temperature",):
        out[k] = float(out[k] or 0)
    for k in ("max_chars", "timeout"):
        out[k] = int(out[k] or PROVIDER_DEFAULTS[k])
    out["reasoning_effort"] = str(out.get("reasoning_effort") or "").strip()
    for k in ("json_mode", "verify_ssl"):
        out[k] = bool(out[k])
    return out


def active(cfg: dict, provider_id: str = "") -> dict:
    pid = provider_id or cfg.get("active_provider")
    for p in cfg.get("providers", []):
        if p["id"] == pid:
            return p
    return cfg["providers"][0] if cfg.get("providers") else normalize_provider({"id": "default"})


def load() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    user = {}
    path = CONFIG_PATH if os.path.exists(CONFIG_PATH) else SEED_PATH
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            user = json.load(fh)
    cfg.update({k: v for k, v in user.items() if k != "llm"})

    providers = [normalize_provider(p) for p in cfg.get("providers") or []]
    if not providers and user.get("llm"):  # миграция со старого формата
        providers = [normalize_provider(dict(user["llm"], id="default"))]
    if not providers:
        providers = [normalize_provider({"id": "default", "name": "OpenAI"})]
    cfg["providers"] = providers
    if cfg.get("active_provider") not in {p["id"] for p in providers}:
        cfg["active_provider"] = providers[0]["id"]

    llm = dict(active(cfg))
    if os.environ.get("LLM_BASE_URL"):
        llm["base_url"] = os.environ["LLM_BASE_URL"]
    if os.environ.get("LLM_MODEL"):
        llm["model"] = os.environ["LLM_MODEL"]
    cfg["llm"] = llm
    if os.environ.get("TRANSCRIPTS_DIR"):
        cfg["transcripts_dir"] = os.environ["TRANSCRIPTS_DIR"]
    cfg["transcripts_dir"] = os.path.expanduser(cfg["transcripts_dir"])
    return cfg


def save(cfg: dict) -> None:
    data = {k: v for k, v in cfg.items() if k != "llm"}
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.chmod(CONFIG_PATH, 0o600)  # на Windows влияет только на «только чтение»; папка в профиле пользователя
