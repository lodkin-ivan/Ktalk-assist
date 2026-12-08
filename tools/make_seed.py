"""Стартовые настройки для установщиков (seed_config.json) из твоего config.json.

Ключи API никогда не попадают в сборку; провайдеры из локальной сети отбрасываются.
python3 tools/make_seed.py <config.json> <seed_config.json> <no_providers 0|1> [transcripts_dir]
Без transcripts_dir приложение возьмёт папку по умолчанию для своей ОС.
"""
import ipaddress, json, os, sys, urllib.parse
src, dst, no_prov = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
tdir = sys.argv[4] if len(sys.argv) > 4 else ""
cfg = json.load(open(src, encoding="utf-8")) if os.path.exists(src) else {}

def local(url):
    host = urllib.parse.urlparse(url).hostname or ""
    if host in ("localhost",) or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False

provs = []
if not no_prov:
    for p in cfg.get("providers", []):
        if local(p.get("base_url", "")):
            continue
        p = dict(p, api_key="")  # ключи никогда не попадают в сборку
        provs.append(p)
seed = {"me": "", "providers": provs}
if tdir:
    seed["transcripts_dir"] = tdir
if provs:
    ids = [p["id"] for p in provs]
    seed["active_provider"] = cfg.get("active_provider") if cfg.get("active_provider") in ids else ids[0]
json.dump(seed, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("   провайдеры в стартовых настройках:", ", ".join(p.get("name") or p["id"] for p in provs) or "нет")
