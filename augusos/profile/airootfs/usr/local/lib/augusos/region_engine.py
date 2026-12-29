#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— 软件级区域模拟核心引擎（V1.0.0，版本永久冻结）。

能力边界（必须如实告知用户）：
  · 本引擎模拟系统/应用层面的地区环境：时区、语言/区域格式、货币、坐标、
    本地定位 API（Firefox 可配置为读取本机模拟端点）以及一个“模拟 IP 画像”字段。
  · 它不能、也不会改变公网出口 IP。任何远端网站看到的源 IP 仍由运营商网络决定；
    要让远端看到真实异地 IP，必须经由代理 / VPN / 节点中继。
  · simulated_ip 使用 RFC 5737 文档保留地址，仅用于界面与本机 API 展示，不可路由。
"""

import copy
import datetime
import http.server
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

APP_NAME = "Augus 区域模拟"
VERSION = "V1.0.0"
MAINLAND_ID = "cn-mainland"
OVERSEAS_ID = "overseas"
DEFAULT_PORT = 8756
HOST = "127.0.0.1"


class RegionError(Exception):
    """区域模拟业务错误。"""


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
def config_dir():
    return os.environ.get("AUGUS_REGION_DIR") or os.path.expanduser("~/.config/augusos/region")


def data_dir():
    d = config_dir()
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def state_file():
    return os.path.join(config_dir(), "state.json")


def env_file():
    return os.path.join(config_dir(), "env.sh")


def geo_file():
    return os.path.join(config_dir(), "geo.json")


def browser_profile_dir():
    return os.path.join(config_dir(), "firefox-profile")


def server_log_file():
    return os.path.join(config_dir(), "mock-server.log")


def server_pid_file():
    return os.path.join(config_dir(), "mock-server.pid")


def catalog_path():
    envp = os.environ.get("AUGUS_REGION_CATALOG")
    if envp:
        return envp
    candidates = [
        "/etc/augusos/region/regions.json",
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.realpath(__file__)))))), "etc", "augusos", "region", "regions.json"),
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return candidates[0]


# ---------------------------------------------------------------------------
# 地区目录
# ---------------------------------------------------------------------------
def load_catalog(path=None):
    p = path or catalog_path()
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:  # noqa: BLE001
        raise RegionError("无法加载地区目录 %s: %s" % (p, exc))
    if not isinstance(data, dict) or not isinstance(data.get("regions"), list):
        raise RegionError("地区目录格式无效: %s" % p)
    return data


def all_regions(catalog=None):
    cat = catalog or load_catalog()
    return copy.deepcopy(cat["regions"])


def _norm(s):
    return re.sub(r"[\s_\-]+", "", str(s or "").strip().lower())


REGION_ALIASES = {
    "uk": "gb", "england": "gb", "britain": "gb", "greatbritain": "gb",
    "usa": "us", "america": "us", "unitedstates": "us",
    "southkorea": "kr", "korea": "kr", "uae": "ae", "emirates": "ae",
    "hongkong": "hk", "hksar": "hk", "mainland": "cn-mainland", "china": "cn-mainland",
    "prc": "cn-mainland", "taiwan": "tw", "russia": "ru", "vietnam": "vn",
    "netherlands": "nl", "holland": "nl", "italy": "it", "spain": "es",
    "india": "in", "brazil": "br", "mexico": "mx", "turkey": "tr", "turkiye": "tr",
    "thailand": "th", "malaysia": "my", "indonesia": "id", "philippines": "ph",
    "newzealand": "nz", "ireland": "ie", "switzerland": "ch", "sweden": "se",
    "norway": "no", "poland": "pl", "southafrica": "za", "argentina": "ar",
    "chile": "cl", "egypt": "eg", "israel": "il", "portugal": "pt", "greece": "gr",
    "czechia": "cz", "czechrepublic": "cz", "austria": "at", "belgium": "be",
    "denmark": "dk", "finland": "fi", "germany": "de", "france": "fr",
    "canada": "ca", "australia": "au", "singapore": "sg", "japan": "jp",
}

CITY_ALIASES = {
    "nyc": "new-york", "newyorkcity": "new-york", "la": "los-angeles",
    "sf": "san-francisco", "sanfran": "san-francisco", "dc": "washington-dc",
    "sydney": "sydney", "hk": "central", "bom": "mumbai", "delhi": "new-delhi",
    "bangalore": "bengaluru", "sp": "sao-paulo", "rio": "rio-de-janeiro",
    "cdmx": "mexico-city", "bkk": "bangkok", "hcmc": "ho-chi-minh-city",
    "saigon": "ho-chi-minh-city", "kl": "kuala-lumpur", "cebu": "cebu-city",
    "ny": "new-york",
}


def find_region(ref, catalog=None):
    cat = catalog or load_catalog()
    if isinstance(ref, dict):
        return ref
    needle = _norm(ref)
    if not needle:
        raise RegionError("未指定地区")
    target = _norm(REGION_ALIASES.get(needle, needle))
    for r in cat["regions"]:
        for field in ("id", "code", "name", "name_en"):
            if _norm(r.get(field)) == target:
                return r
    for r in cat["regions"]:
        for field in ("id", "code", "name", "name_en"):
            val = _norm(r.get(field))
            if val and (target in val or val in target):
                return r
    raise RegionError("未知地区: %s（可用: %s；也可用 augus-region regions 查看）" % (
        ref, " / ".join(r["id"] for r in cat["regions"])))


def region_cities(region_ref, catalog=None):
    r = find_region(region_ref, catalog)
    return copy.deepcopy(r.get("cities") or [])


def find_city(city_ref, region_ref, catalog=None):
    r = find_region(region_ref, catalog)
    cities = r.get("cities") or []
    if r.get("base_only") or not cities:
        raise RegionError("地区「%s」是基础地区标记，没有可选城市" % r["name"])
    if not city_ref:
        return copy.deepcopy(cities[0])
    needle = _norm(city_ref)
    target = _norm(CITY_ALIASES.get(needle, needle))
    for c in cities:
        for field in ("id", "name", "name_en"):
            if _norm(c.get(field)) == target:
                return copy.deepcopy(c)
    for c in cities:
        for field in ("id", "name", "name_en"):
            val = _norm(c.get(field))
            if val and (target in val or val in target):
                return copy.deepcopy(c)
    raise RegionError("地区「%s」没有城市: %s（可用: %s）" % (
        r["name"], city_ref, " / ".join(c["id"] for c in cities)))


# ---------------------------------------------------------------------------
# 基础地区（决定是否允许启用区域模拟）
# ---------------------------------------------------------------------------
def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_state():
    default = {"origin": "auto", "enabled": False, "profile": None, "updated_at": "",
               "system_timezone_applied": False}
    try:
        with open(state_file(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            default.update(data)
    except Exception:  # noqa: BLE001
        pass
    return default


def save_state(state):
    data_dir()
    with open(state_file(), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def detect_timezone():
    tz = os.environ.get("TZ", "").strip().lstrip(":")
    if tz:
        return tz
    try:
        with open("/etc/timezone", "r", encoding="utf-8") as f:
            tz = f.read().strip()
        if tz:
            return tz
    except Exception:  # noqa: BLE001
        pass
    try:
        p = subprocess.run(["timedatectl", "show", "-p", "Timezone", "--value"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=3)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _tz_to_region(tz, catalog):
    tz = (tz or "").strip()
    if not tz:
        return OVERSEAS_ID
    for r in catalog["regions"]:
        for c in r.get("cities") or []:
            if c.get("timezone") == tz:
                return r["id"]
    prefix_map = [
        ("Asia/Shanghai", "cn-mainland"), ("Asia/Chongqing", "cn-mainland"),
        ("Asia/Hong_Kong", "hk"), ("Asia/Macau", "hk"),
        ("Asia/Taipei", "tw"), ("Asia/Tokyo", "jp"), ("Asia/Seoul", "kr"),
        ("Asia/Singapore", "sg"), ("Europe/London", "gb"), ("Europe/Berlin", "de"),
        ("Europe/Paris", "fr"), ("America/Toronto", "ca"), ("America/Vancouver", "ca"),
        ("America/Edmonton", "ca"), ("America/Winnipeg", "ca"),
        ("Australia/", "au"), ("America/", "us"), ("Pacific/Honolulu", "us"),
    ]
    for pref, rid in prefix_map:
        if tz == pref or tz.startswith(pref):
            return rid
    return OVERSEAS_ID


def current_origin(catalog=None):
    cat = catalog or load_catalog()
    st = load_state()
    saved = st.get("origin") or "auto"
    if saved != "auto":
        try:
            return find_region(saved, cat)["id"]
        except RegionError:
            pass
    env_origin = os.environ.get("AUGUS_REGION_ORIGIN", "").strip()
    if env_origin:
        try:
            return find_region(env_origin, cat)["id"]
        except RegionError:
            pass
    return _tz_to_region(detect_timezone(), cat)


def origin_region(catalog=None):
    cat = catalog or load_catalog()
    return find_region(current_origin(cat), cat)


def can_simulate(catalog=None):
    cat = catalog or load_catalog()
    origin = current_origin(cat)
    oreg = find_region(origin, cat)
    if origin == MAINLAND_ID:
        return False, ("当前基础地区为「%s」；按策略，中国大陆地区不启用区域模拟。"
                       "可先把基础地区改为中国香港或其他非中国大陆地区。" % oreg["name"])
    return True, ("当前基础地区为「%s」（非中国大陆），可启用软件级区域模拟；"
                  "模拟不会改变公网出口 IP。" % oreg["name"])


def set_origin(ref, catalog=None):
    cat = catalog or load_catalog()
    st = load_state()
    if str(ref).strip().lower() in ("auto", "自动", ""):
        st["origin"] = "auto"
    else:
        r = find_region(ref, cat)
        st["origin"] = r["id"]
    st["updated_at"] = _now()
    save_state(st)
    return st


# ---------------------------------------------------------------------------
# 模拟档案生成与应用
# ---------------------------------------------------------------------------
def _locale_available(locale_name):
    if not locale_name:
        return False
    try:
        p = subprocess.run(["locale", "-a"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           text=True, timeout=3)
        avail = {x.strip().lower().replace("-", "") for x in p.stdout.splitlines() if x.strip()}
        target = locale_name.lower().replace("-", "")
        base = target.split(".")[0]
        return target in avail or any(a.split(".")[0] == base for a in avail)
    except Exception:  # noqa: BLE001
        return False


def _port_from_state(state):
    try:
        p = int(os.environ.get("AUGUS_REGION_PORT") or state.get("port") or DEFAULT_PORT)
        return p if 1024 <= p <= 65535 else DEFAULT_PORT
    except Exception:  # noqa: BLE001
        return DEFAULT_PORT


def build_profile(region_ref, city_ref=None, catalog=None, port=None):
    cat = catalog or load_catalog()
    allowed, reason = can_simulate(cat)
    if not allowed:
        raise RegionError(reason)
    region = find_region(region_ref, cat)
    city = find_city(city_ref, region, cat)
    origin_id = current_origin(cat)
    origin_name = find_region(origin_id, cat)["name"]
    port = int(port or os.environ.get("AUGUS_REGION_PORT") or DEFAULT_PORT)
    tz = city.get("timezone") or region.get("timezone") or "UTC"
    profile = {
        "simulated": True,
        "version": VERSION,
        "region_id": region["id"],
        "region_code": region.get("code", ""),
        "region_name": region["name"],
        "region_name_en": region.get("name_en", ""),
        "city_id": city["id"],
        "city_name": city["name"],
        "city_name_en": city.get("name_en", ""),
        "lat": city.get("lat"),
        "lng": city.get("lng"),
        "timezone": tz,
        "locale": region.get("locale", "en_US.UTF-8"),
        "lang": region.get("lang", "en-US"),
        "currency": region.get("currency", ""),
        "currency_symbol": region.get("currency_symbol", ""),
        "date_format": region.get("date_format", ""),
        "measure": region.get("measure", "metric"),
        "simulated_ip": city.get("ip", ""),
        "ip_note": cat.get("note", "模拟 IP 为 RFC 5737 文档保留地址，非真实公网 IP。"),
        "origin_id": origin_id,
        "origin_name": origin_name,
        "port": port,
        "mock_geo_url": "http://%s:%d/v1/geolocate" % (HOST, port),
        "mock_api_base": "http://%s:%d" % (HOST, port),
        "note": "本模拟仅改变本机时区/语言/区域格式/定位 API 与模拟画像，不会改变公网出口 IP。",
        "applied_at": _now(),
    }
    return profile


def _sh_quote(v):
    return "'" + str(v).replace("'", "'\"'\"'") + "'"


def write_env_file(profile):
    data_dir()
    lines = ["# Augus OS 27 January 区域模拟环境变量（%s）" % VERSION,
             "# source ~/.config/augusos/region/env.sh"]
    if profile:
        loc_ok = _locale_available(profile.get("locale"))
        lines += [
            "export AUGUS_REGION_SIM=1",
            "export AUGUS_REGION_ID=%s" % _sh_quote(profile["region_id"]),
            "export AUGUS_REGION_CODE=%s" % _sh_quote(profile["region_code"]),
            "export AUGUS_REGION_NAME=%s" % _sh_quote(profile["region_name"]),
            "export AUGUS_REGION_CITY_ID=%s" % _sh_quote(profile["city_id"]),
            "export AUGUS_REGION_CITY=%s" % _sh_quote(profile["city_name"]),
            "export AUGUS_REGION_LOCALE=%s" % _sh_quote(profile["locale"]),
            "export AUGUS_REGION_LANG=%s" % _sh_quote(profile["lang"]),
            "export AUGUS_REGION_CURRENCY=%s" % _sh_quote(profile["currency"]),
            "export AUGUS_SIMULATED_IP=%s" % _sh_quote(profile["simulated_ip"]),
            "export AUGUS_SIM_GEO_LAT=%s" % _sh_quote(profile["lat"]),
            "export AUGUS_SIM_GEO_LNG=%s" % _sh_quote(profile["lng"]),
            "export AUGUS_REGION_GEO_URL=%s" % _sh_quote(profile["mock_geo_url"]),
            "# 模拟 IP 为 RFC 5737 文档地址，仅本机可见，并非真实公网出口 IP",
            "export TZ=%s" % _sh_quote(profile["timezone"]),
            "export LANGUAGE=%s" % _sh_quote(profile["lang"] + ":en_US:en"),
        ]
        if loc_ok:
            loc = profile["locale"]
            lines += [
                "export LANG=%s" % _sh_quote(loc),
                "export LC_TIME=%s" % _sh_quote(loc),
                "export LC_NUMERIC=%s" % _sh_quote(loc),
                "export LC_MONETARY=%s" % _sh_quote(loc),
                "export LC_MEASUREMENT=%s" % _sh_quote(loc),
            ]
        else:
            lines.append("# 本机 locales 未生成 %s，未覆盖 LANG；可运行 sudo locale-gen 后重新应用" % profile["locale"])
    else:
        lines += [
            "unset AUGUS_REGION_SIM AUGUS_REGION_ID AUGUS_REGION_CODE AUGUS_REGION_NAME",
            "unset AUGUS_REGION_CITY_ID AUGUS_REGION_CITY AUGUS_REGION_LOCALE AUGUS_REGION_LANG",
            "unset AUGUS_REGION_CURRENCY AUGUS_SIMULATED_IP AUGUS_SIM_GEO_LAT AUGUS_SIM_GEO_LNG",
            "unset AUGUS_REGION_GEO_URL",
            "unset TZ LANGUAGE",
        ]
    with open(env_file(), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    try:
        os.chmod(env_file(), 0o644)
    except OSError:
        pass


def child_env(profile=None):
    env = os.environ.copy()
    if not profile:
        for k in ("AUGUS_REGION_SIM", "AUGUS_REGION_ID", "AUGUS_REGION_CODE", "AUGUS_REGION_NAME",
                  "AUGUS_REGION_CITY_ID", "AUGUS_REGION_CITY", "AUGUS_REGION_LOCALE",
                  "AUGUS_REGION_LANG", "AUGUS_REGION_CURRENCY", "AUGUS_SIMULATED_IP",
                  "AUGUS_SIM_GEO_LAT", "AUGUS_SIM_GEO_LNG", "AUGUS_REGION_GEO_URL"):
            env.pop(k, None)
        return env
    env.update({
        "AUGUS_REGION_SIM": "1",
        "AUGUS_REGION_ID": str(profile["region_id"]),
        "AUGUS_REGION_CODE": str(profile["region_code"]),
        "AUGUS_REGION_NAME": str(profile["region_name"]),
        "AUGUS_REGION_CITY_ID": str(profile["city_id"]),
        "AUGUS_REGION_CITY": str(profile["city_name"]),
        "AUGUS_REGION_LOCALE": str(profile["locale"]),
        "AUGUS_REGION_LANG": str(profile["lang"]),
        "AUGUS_REGION_CURRENCY": str(profile["currency"]),
        "AUGUS_SIMULATED_IP": str(profile["simulated_ip"]),
        "AUGUS_SIM_GEO_LAT": str(profile["lat"]),
        "AUGUS_SIM_GEO_LNG": str(profile["lng"]),
        "AUGUS_REGION_GEO_URL": str(profile["mock_geo_url"]),
        "TZ": str(profile["timezone"]),
        "LANGUAGE": "%s:en_US:en" % profile["lang"],
    })
    if _locale_available(profile.get("locale")):
        loc = str(profile["locale"])
        for k in ("LANG", "LC_TIME", "LC_NUMERIC", "LC_MONETARY", "LC_MEASUREMENT"):
            env[k] = loc
    return env


def write_geo_file(profile):
    data_dir()
    with open(geo_file(), "w", encoding="utf-8") as f:
        json.dump(profile or {"simulated": False}, f, ensure_ascii=False, indent=1)


def write_browser_prefs(profile, port=None):
    pdir = browser_profile_dir()
    try:
        os.makedirs(pdir, exist_ok=True)
    except OSError as exc:
        raise RegionError("无法创建模拟浏览器配置目录: %s" % exc)
    if not profile:
        lines = ["// 区域模拟已停止：关闭 Firefox 地理定位模拟端点，恢复浏览器默认行为。",
                 "// 若要再次启用，请运行 augus-region use <地区> <城市>。",
                 "user_pref(\"geo.enabled\", false);",
                 "user_pref(\"geo.provider.network.url\", \"\");"]
        path = os.path.join(pdir, "user.js")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except OSError:
            pass
        return path
    port = int(port or os.environ.get("AUGUS_REGION_PORT") or DEFAULT_PORT)
    geo_url = "http://%s:%d/v1/geolocate" % (HOST, port)
    prefs = [
        ('geo.enabled', True),
        ('geo.provider.network.url', geo_url),
        ('geo.provider.use_corelocation', False),
        ('geo.provider.use_gpsd', False),
        ('geo.provider.use_geoclue', False),
        ('geo.provider.network.logging.enabled', True),
        ('intl.locale.requested', profile.get("lang", "en-US")),
        ('intl.accept_languages', "%s,%s" % (profile.get("lang", "en-US"), "en")),
        ('general.useragent.locale', profile.get("lang", "en-US")),
        ('browser.search.region', profile.get("region_code", "US")),
        ('javascript.use_us_english_locale', profile.get("lang") == "en-US"),
        ('privacy.spoof_english', 0),
    ]
    lines = ["// Augus OS 27 January 区域模拟 Firefox profile（%s）" % VERSION,
             "// 仅覆盖浏览器 Geolocation API 提供方指向本机模拟服务；不修改公网出口 IP。"]
    for k, v in prefs:
        lines.append("user_pref(%s, %s);" % (json.dumps(k), json.dumps(v)))
    path = os.path.join(pdir, "user.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def _try_apply_system_timezone(tz):
    """尝试修改系统时区（需要 root）。优先 timedatectl，失败时回退 /etc/localtime 软链。"""
    if not tz:
        return False
    if shutil.which("timedatectl"):
        try:
            p = subprocess.run(["timedatectl", "set-timezone", tz], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, timeout=5)
            if p.returncode == 0:
                return True
        except Exception:  # noqa: BLE001
            pass
    if os.geteuid() != 0:
        return False
    zone = os.path.join("/usr/share/zoneinfo", tz)
    if not os.path.exists(zone):
        return False
    try:
        if os.path.lexists("/etc/localtime"):
            if os.path.isdir("/etc/localtime") and not os.path.islink("/etc/localtime"):
                return False
            os.remove("/etc/localtime")
        os.symlink(zone, "/etc/localtime")
        with open("/etc/timezone", "w", encoding="utf-8") as f:
            f.write(tz + "\n")
        return True
    except OSError:
        return False


def _restore_system_timezone(orig_tz):
    if orig_tz:
        return _try_apply_system_timezone(orig_tz)
    return False


def simulate(region_ref, city_ref=None, catalog=None, apply_system=False, port=None):
    cat = catalog or load_catalog()
    profile = build_profile(region_ref, city_ref, cat, port=port)
    st = load_state()
    st["enabled"] = True
    st["profile"] = profile
    st["port"] = int(profile.get("port") or DEFAULT_PORT)
    st["updated_at"] = _now()
    was_applied = bool(st.get("system_timezone_applied"))
    orig_tz = st.get("original_timezone") or ""
    if apply_system:
        if not was_applied:
            orig_tz = detect_timezone() or ""
        ok = _try_apply_system_timezone(profile["timezone"])
        if ok:
            st["system_timezone_applied"] = True
            st["original_timezone"] = orig_tz
        else:
            # 切换失败时尽量恢复之前应用过的原始时区，避免停留在不确定状态
            if was_applied and orig_tz:
                _restore_system_timezone(orig_tz)
            st["system_timezone_applied"] = False
            st["original_timezone"] = ""
    else:
        if was_applied and orig_tz:
            _restore_system_timezone(orig_tz)
        st["system_timezone_applied"] = False
        st["original_timezone"] = ""
    profile["system_timezone_applied"] = bool(st.get("system_timezone_applied"))
    profile["original_timezone"] = st.get("original_timezone") or ""
    save_state(st)
    write_env_file(profile)
    write_geo_file(profile)
    write_browser_prefs(profile, port=st["port"])
    return profile


def stop_simulation():
    st = load_state()
    if st.get("system_timezone_applied") and st.get("original_timezone"):
        _restore_system_timezone(st["original_timezone"])
    st["enabled"] = False
    st["profile"] = None
    st["system_timezone_applied"] = False
    st["original_timezone"] = ""
    st["updated_at"] = _now()
    save_state(st)
    write_env_file(None)
    write_geo_file(None)
    write_browser_prefs(None)
    return st


def active_profile():
    st = load_state()
    if st.get("enabled") and isinstance(st.get("profile"), dict):
        return copy.deepcopy(st["profile"])
    return None


def status(catalog=None):
    cat = catalog or load_catalog()
    st = load_state()
    origin_id = current_origin(cat)
    origin = find_region(origin_id, cat)
    allowed, reason = can_simulate(cat)
    profile = active_profile()
    port = _port_from_state(st)
    return {
        "app": APP_NAME,
        "version": VERSION,
        "origin_id": origin_id,
        "origin_name": origin["name"],
        "origin_name_en": origin.get("name_en", ""),
        "can_simulate": allowed,
        "reason": reason,
        "enabled": bool(profile),
        "profile": profile,
        "port": port,
        "server_running": server_running(port),
        "env_file": env_file(),
        "geo_file": geo_file(),
        "browser_profile": browser_profile_dir(),
        "state_file": state_file(),
        "note": "软件级区域模拟不能改变公网出口 IP；模拟 IP 为 RFC 5737 文档保留地址。",
    }


# ---------------------------------------------------------------------------
# 本机定位模拟服务（GeoJSON / Mozilla / 通用格式）
# ---------------------------------------------------------------------------
def geo_payload(profile, style="generic"):
    profile = profile or {}
    lat = profile.get("lat")
    lng = profile.get("lng")
    if style == "mozilla":
        return {"location": {"lat": lat, "lng": lng}, "accuracy": 50.0}
    if style == "google":
        return {"location": {"lat": lat, "lng": lng}, "accuracy": 50.0}
    if style == "ip":
        return {
            "ip": profile.get("simulated_ip"),
            "country": profile.get("region_name"),
            "country_code": profile.get("region_code"),
            "region": profile.get("region_name"),
            "city": profile.get("city_name"),
            "latitude": lat,
            "longitude": lng,
            "timezone": profile.get("timezone"),
            "simulated": True,
            "note": profile.get("ip_note") or "RFC 5737 文档保留地址，仅本机模拟值",
        }
    return {
        "ok": True,
        "simulated": True,
        "service": "augus-region-mock",
        "version": VERSION,
        "region_id": profile.get("region_id"),
        "region_code": profile.get("region_code"),
        "region_name": profile.get("region_name"),
        "region_name_en": profile.get("region_name_en"),
        "city_id": profile.get("city_id"),
        "city_name": profile.get("city_name"),
        "city_name_en": profile.get("city_name_en"),
        "latitude": lat,
        "longitude": lng,
        "timezone": profile.get("timezone"),
        "locale": profile.get("locale"),
        "lang": profile.get("lang"),
        "currency": profile.get("currency"),
        "currency_symbol": profile.get("currency_symbol"),
        "simulated_ip": profile.get("simulated_ip"),
        "ip_note": profile.get("ip_note"),
        "note": profile.get("note"),
    }


class GeoHandler(http.server.BaseHTTPRequestHandler):
    server_version = "AugusRegionMock/" + VERSION

    def log_message(self, fmt, *args):
        log_path = getattr(self.server, "log_path", None)
        line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), fmt % args)
        if log_path:
            try:
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()

    def _current_profile(self):
        # 显式传入 profile 的线程服务使用静态快照；后台 serve 动态读取最新模拟状态，
        # 这样切换城市/停止模拟后无需重启端口也能立即生效。
        prof = getattr(self.server, "profile", None)
        if prof is not None:
            return prof
        return load_geo_profile()

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        profile = self._current_profile()
        if path == "/health":
            self._send(200, {"ok": True, "service": "augus-region-mock", "version": VERSION,
                             "simulated": bool(profile)})
            return
        if path in ("/geolocate", "/v1/geolocate", "/mozilla"):
            if not profile:
                self._send(404, {"error": "no active region simulation"})
                return
            self._send(200, geo_payload(profile, "mozilla"))
            return
        if path in ("/json", "/google"):
            if not profile:
                self._send(404, {"error": "no active region simulation"})
                return
            self._send(200, geo_payload(profile, "google"))
            return
        if path in ("/ip", "/ip.json", "/ipinfo"):
            if not profile:
                self._send(404, {"error": "no active region simulation"})
                return
            self._send(200, geo_payload(profile, "ip"))
            return
        if path in ("/", "/geo", "/geo.json", "/whereami"):
            if not profile:
                self._send(404, {"error": "no active region simulation"})
                return
            self._send(200, geo_payload(profile, "generic"))
            return
        self._send(404, {"error": "unknown endpoint", "path": path,
                         "endpoints": ["/", "/geo", "/geolocate", "/v1/geolocate", "/json", "/ip", "/health"]})


class GeoServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def load_geo_profile():
    prof = active_profile()
    if prof:
        return prof
    try:
        with open(geo_file(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("simulated"):
            return data
    except Exception:  # noqa: BLE001
        pass
    return None


def make_server(port=None, host=HOST, profile=None):
    port = int(port or os.environ.get("AUGUS_REGION_PORT") or DEFAULT_PORT)
    srv = GeoServer((host, port), GeoHandler)
    # None 表示动态模式：每个请求重新读取 state/geo；传 dict 表示固定快照。
    srv.profile = profile
    srv.log_path = server_log_file()
    return srv


def serve_forever(port=None, host=HOST, profile=None):
    srv = make_server(port, host, profile)
    print("%s 定位模拟服务已启动: http://%s:%d/  （Ctrl+C 停止）" % (APP_NAME, host, srv.server_address[1]))
    print("接口: /geo /geolocate /v1/geolocate /json /ip /health")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止定位模拟服务")
    finally:
        srv.server_close()


def start_thread_server(port=None, host=HOST, profile=None):
    srv = make_server(port, host, profile)
    t = threading.Thread(target=srv.serve_forever, daemon=True, name="augus-region-mock")
    t.start()
    return srv, t


def server_running(port=None, host=HOST):
    port = int(port or os.environ.get("AUGUS_REGION_PORT") or DEFAULT_PORT)
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def ensure_server(port=None, profile=None):
    """确保后台定位模拟服务在运行（CLI 使用；找不到可执行文件时返回 False）。"""
    port = int(port or os.environ.get("AUGUS_REGION_PORT") or DEFAULT_PORT)
    if server_running(port):
        return True, "already-running"
    if os.environ.get("AUGUS_REGION_NO_SERVER"):
        return False, "disabled-by-env"
    binary = os.environ.get("AUGUS_REGION_BIN") or "/usr/local/bin/augus-region"
    if not os.path.exists(binary):
        return False, "missing-binary"
    try:
        logf = open(server_log_file(), "ab")
        env = child_env(profile or load_geo_profile())
        p = subprocess.Popen([binary, "serve", "--port", str(port)],
                             stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
                             env=env, start_new_session=True)
        try:
            logf.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            with open(server_pid_file(), "w", encoding="utf-8") as f:
                f.write(str(p.pid))
        except OSError:
            pass
        for _ in range(30):
            if server_running(port):
                return True, "started"
            time.sleep(0.05)
        return False, "start-timeout"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def stop_background_server():
    pid = None
    try:
        with open(server_pid_file(), "r", encoding="utf-8") as f:
            pid = int(f.read().strip())
        os.kill(pid, signal.SIGTERM)
    except Exception:  # noqa: BLE001
        pid = None
    if pid:
        for _ in range(20):
            try:
                os.kill(pid, 0)
            except OSError:
                break
            time.sleep(0.05)
        else:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    try:
        os.remove(server_pid_file())
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 模拟浏览器启动
# ---------------------------------------------------------------------------
def find_firefox():
    for cand in ("firefox", "/opt/firefox/firefox", "firefox-esr"):
        if os.path.sep in cand:
            if os.path.exists(cand) and os.access(cand, os.X_OK):
                return cand
        else:
            p = shutil.which(cand)
            if p:
                return p
    return None


def browser_command(profile, url=None, port=None):
    port = int(port or os.environ.get("AUGUS_REGION_PORT") or DEFAULT_PORT)
    write_browser_prefs(profile, port=port)
    if not url:
        url = "https://www.openstreetmap.org/#map=12/%s/%s" % (profile.get("lat"), profile.get("lng"))
    ff = find_firefox()
    if not ff:
        raise RegionError("未找到 Firefox（请安装 firefox 或使用系统浏览器手动访问模拟端点）")
    return [ff, "--new-instance", "--profile", browser_profile_dir(), url]


def launch_browser(profile, url=None, port=None):
    if not profile:
        raise RegionError("当前没有启用的区域模拟")
    port = int(port or os.environ.get("AUGUS_REGION_PORT") or DEFAULT_PORT)
    started, how = ensure_server(port, profile)
    cmd = browser_command(profile, url=url, port=port)
    env = child_env(profile)
    try:
        p = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        return {"ok": True, "pid": p.pid, "command": cmd, "server": how,
                "geo_url": "http://%s:%d/v1/geolocate" % (HOST, port)}
    except Exception as exc:  # noqa: BLE001
        raise RegionError("启动模拟浏览器失败: %s" % exc)


# ---------------------------------------------------------------------------
# 本机自检与真实出口 IP 对照（诚实检查，不做任何网络劫持）
# ---------------------------------------------------------------------------
def _http_json(url, timeout=3.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8", "replace"))


def real_egress_ip(timeout=4.0):
    """查询真实公网出口 IP（仅用于诚实对照；失败返回 (None, 原因)。"""
    endpoints = [
        ("https://api.ipify.org?format=json", lambda d: d.get("ip")),
        ("https://ipinfo.io/json", lambda d: d.get("ip")),
        ("https://ifconfig.co/json", lambda d: d.get("ip")),
    ]
    err = "network unavailable"
    for url, pick in endpoints:
        try:
            data = _http_json(url, timeout=timeout)
            ip = pick(data)
            if ip:
                return str(ip), url
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
    return None, err


def verify(profile=None, online=False):
    """检查模拟环境是否真正落地到本机文件/服务，并可对照真实公网出口 IP。"""
    prof = profile or active_profile()
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    if not prof:
        add("active", False, "当前没有启用的区域模拟")
        return {"ok": False, "enabled": False, "checks": checks,
                "note": "先运行 augus-region use <地区> <城市>"}
    add("active", True, "%s · %s（%s）" % (prof["region_name"], prof["city_name"], prof["simulated_ip"]))
    # env.sh
    env_ok = False
    try:
        txt = open(env_file(), encoding="utf-8").read()
        env_ok = ("TZ=" in txt and prof["timezone"] in txt and "AUGUS_SIMULATED_IP" in txt)
        detail = "已写入 TZ=%s 与 AUGUS_REGION_* / AUGUS_SIMULATED_IP" % prof["timezone"]
        if "未生成" in txt:
            detail += "；注意：本机未生成 %s locale，LANG 未覆盖" % prof["locale"]
    except OSError as exc:
        detail = "读取 env.sh 失败: %s" % exc
    add("env_file", env_ok, detail)
    # geo.json
    geo_ok = False
    try:
        g = json.load(open(geo_file(), encoding="utf-8"))
        geo_ok = bool(g.get("simulated") and g.get("city_id") == prof.get("city_id"))
        detail = "geo.json 城市=%s 坐标=%s,%s" % (g.get("city_name"), g.get("lat"), g.get("lng"))
    except Exception as exc:  # noqa: BLE001
        detail = "读取 geo.json 失败: %s" % exc
    add("geo_file", geo_ok, detail)
    # Firefox prefs
    ff_ok = False
    try:
        prefs = open(os.path.join(browser_profile_dir(), "user.js"), encoding="utf-8").read()
        ff_ok = ("geo.provider.network.url" in prefs and str(prof.get("port", DEFAULT_PORT)) in prefs
                 and "geo.enabled" in prefs and "false" not in prefs.split("geo.enabled")[1].split(";")[0])
        detail = "Firefox 地理定位指向 127.0.0.1:%s" % prof.get("port", DEFAULT_PORT)
    except Exception as exc:  # noqa: BLE001
        detail = "读取 Firefox user.js 失败: %s" % exc
    add("browser_prefs", ff_ok, detail)
    # mock server + geolocate response
    port = int(prof.get("port") or DEFAULT_PORT)
    server_ok = False
    detail = "本机定位服务未运行（%s:%d）" % (HOST, port)
    if server_running(port):
        try:
            data = _http_json("http://%s:%d/v1/geolocate" % (HOST, port), timeout=2.0)
            lat = (data.get("location") or {}).get("lat")
            lng = (data.get("location") or {}).get("lng")
            server_ok = (abs(float(lat) - float(prof["lat"])) < 1e-3
                         and abs(float(lng) - float(prof["lng"])) < 1e-3)
            detail = "GET /v1/geolocate -> %s, %s" % (lat, lng)
        except Exception as exc:  # noqa: BLE001
            detail = "请求定位端点失败: %s" % exc
    add("mock_server", server_ok, detail)
    # system timezone note (not a failure if user didn't request --system)
    add("system_timezone", True,
        "系统时区已切换为 %s（--system 生效）" % prof["timezone"]
        if prof.get("system_timezone_applied")
        else "未修改系统时区（仅当前会话/启动应用通过 TZ 与 env.sh 生效；可加 --system 以 root 切换）")
    result = {
        "ok": all(c["ok"] for c in checks if c["name"] != "system_timezone"),
        "enabled": True,
        "checks": checks,
        "profile": {"region": prof["region_name"], "city": prof["city_name"],
                    "timezone": prof["timezone"], "simulated_ip": prof["simulated_ip"]},
        "honesty": "纯软件模拟不会改变公网出口 IP；远端网站仍看到真实网络来源。",
    }
    if online:
        ip, src = real_egress_ip()
        if ip:
            result["online"] = {"ok": True, "real_ip": ip, "source": src,
                                "same_as_simulated": ip == prof.get("simulated_ip"),
                                "verdict": ("真实出口 IP 与模拟文档地址不同：这是预期结果，"
                                            "模拟不会代理或改写你的网络流量。")}
        else:
            result["online"] = {"ok": False, "error": src}
    return result


# ---------------------------------------------------------------------------
# 文本摘要（CLI/GUI 共用）
# ---------------------------------------------------------------------------
def summarize_status(st=None, catalog=None):
    st = st or status(catalog)
    lines = ["%s · %s" % (APP_NAME, VERSION),
             "基础地区    %s（%s）" % (st["origin_name"], st["origin_id"]),
             "模拟权限    %s" % ("✓ 可模拟" if st["can_simulate"] else "✗ 不可模拟"),
             "说明        %s" % st["reason"]]
    prof = st.get("profile")
    if st.get("enabled") and prof:
        lines += [
            "模拟状态    ● 运行中",
            "模拟地区    %s（%s）" % (prof["region_name"], prof["region_name_en"]),
            "模拟城市    %s（%s）" % (prof["city_name"], prof["city_name_en"]),
            "时区 / 语言 %s · %s" % (prof["timezone"], prof["lang"]),
            "坐标        %s, %s" % (prof["lat"], prof["lng"]),
            "模拟 IP     %s  （RFC 5737 文档地址，仅本机画像，非真实公网 IP）" % prof["simulated_ip"],
            "本机服务    http://%s:%d/  %s" % (HOST, st["port"], "运行中" if st["server_running"] else "未启动"),
            "环境文件    %s" % st["env_file"],
        ]
    else:
        lines.append("模拟状态    ○ 未启用")
    lines += ["边界        %s" % st["note"]]
    return "\n".join(lines)
