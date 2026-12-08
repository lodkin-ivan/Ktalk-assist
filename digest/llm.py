"""Минимальный клиент OpenAI-совместимого /chat/completions (только stdlib)."""
from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request


class LLMError(RuntimeError):
    pass


def _api_key(cfg: dict) -> str:
    """Ключ: из env-переменной api_key_env, иначе из поля api_key в config.json."""
    env = cfg.get("api_key_env") or "LLM_API_KEY"
    return os.environ.get(env, "") or cfg.get("api_key", "")


def is_configured(cfg: dict) -> bool:
    return bool(cfg.get("base_url") and cfg.get("model"))


# ---------- сертификаты ----------
# Python не смотрит в Связку ключей macOS: у него свой список корневых сертификатов
# (/etc/ssl/cert.pem у системного, свой у встроенного в приложение). Корпоративный корневой
# сертификат, установленный в Связку ключей, он не видит → CERTIFICATE_VERIFY_FAILED.
# Поэтому добавляем к стандартному списку сертификаты из системной и пользовательской связок.
_KEYCHAINS = [
    "/System/Library/Keychains/SystemRootCertificates.keychain",
    "/Library/Keychains/System.keychain",
    os.path.expanduser("~/Library/Keychains/login.keychain-db"),
]
_ctx_lock = threading.Lock()
_ctx_cache = {}


def keychain_pem() -> str:
    """PEM всех сертификатов из связок ключей macOS ("" если не macOS или не удалось)."""
    out = []
    for kc in _KEYCHAINS:
        if not os.path.exists(kc):
            continue
        try:
            r = subprocess.run(["/usr/bin/security", "find-certificate", "-a", "-p", kc],
                               capture_output=True, text=True, timeout=20)
            out.append(r.stdout)
        except Exception:
            pass
    return "".join(out)


def _ssl_context(verify: bool) -> ssl.SSLContext:
    with _ctx_lock:
        if verify not in _ctx_cache:
            ctx = ssl.create_default_context()
            if not verify:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            else:
                for f in ("/etc/ssl/cert.pem",):  # встроенный Python не знает и про этот файл
                    if os.path.exists(f):
                        try:
                            ctx.load_verify_locations(cafile=f)
                        except ssl.SSLError:
                            pass
                pem = keychain_pem()
                for block in re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", pem, re.S):
                    try:  # по одному: один битый сертификат не должен ломать остальные
                        ctx.load_verify_locations(cadata=block)
                    except (ssl.SSLError, ValueError):
                        pass
            _ctx_cache[verify] = ctx
        return _ctx_cache[verify]


def _post(cfg: dict, payload: dict) -> dict:
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    key = _api_key(cfg)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
    ctx = _ssl_context(cfg.get("verify_ssl", True) is not False) if url.startswith("https") else None
    with urllib.request.urlopen(req, timeout=cfg.get("timeout", 300), context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8"))


def chat(cfg: dict, messages: list, json_mode: bool = True, retries: int = 2) -> str:
    payload = {"model": cfg["model"], "messages": messages, "temperature": cfg.get("temperature", 0),
               "stream": False}  # некоторые шлюзы (EVC) без явного stream не принимают запрос
    if cfg.get("reasoning_effort"):
        payload["reasoning_effort"] = cfg["reasoning_effort"]
    if cfg.get("max_tokens"):
        payload["max_tokens"] = cfg["max_tokens"]
    use_json = json_mode and cfg.get("json_mode", True)
    last_err = None
    attempt = 0
    while attempt <= retries:
        body = dict(payload)
        if use_json:
            body["response_format"] = {"type": "json_object"}
        try:
            data = _post(cfg, body)
            return data["choices"][0]["message"]["content"] or ""
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            last_err = LLMError(f"HTTP {e.code}: {detail}")
            if e.code in (400, 422) and use_json:  # эндпоинт не умеет response_format — не считаем попыткой
                use_json = False
                continue
            if e.code in (400, 401, 403, 404, 422):
                break
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as e:
            last_err = LLMError(str(e))
        attempt += 1
        if attempt <= retries:
            time.sleep(2 * attempt)
    raise last_err or LLMError("unknown error")


def extract_json(text: str) -> dict:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except ValueError:
            pass
    raise LLMError("ответ модели не JSON: " + text[:200])
