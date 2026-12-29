#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— 区域模拟核心引擎（V1.0.0，版本永久冻结）。

包含两层能力（必须如实区分）：
  · 本机环境模拟：时区、语言/区域格式、货币、坐标、本地定位 API（Firefox 可配置为
    读取本机模拟端点）以及一个“模拟 IP 画像”字段；不改变公网出口 IP。
  · 真实出口模式（可选）：通过外部 SOCKS5/HTTP 代理、SSH 动态隧道、WireGuard 或
    OpenVPN 节点真正改变程序/系统的出口 IP；启动前必须在线校验出口 IP 为公网地址且
    归属目标国家，失败自动回滚关闭；需要外部节点，不是纯本机软件模拟。
  · simulated_ip 使用 RFC 5737 文档保留地址，仅在未启用真实出口时用于本机画像展示，不可路由。
"""

import base64
import copy
import datetime
import hashlib
import http.server
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import unicodedata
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
        cfg, rt = _active_egress()
        if cfg and rt:
            kind = cfg.get("kind")
            lines += ["", "# 真实出口模式：%s（%s）" % (kind, cfg.get("expect_country", "")),
                      "export AUGUS_REGION_EGRESS=1",
                      "export AUGUS_REGION_EGRESS_KIND=%s" % _sh_quote(kind),
                      "export AUGUS_REGION_EXPECT_COUNTRY=%s" % _sh_quote(cfg.get("expect_country", ""))]
            pvars = _proxy_env_vars(cfg, rt)
            if pvars:
                lines.append("# 以下代理变量只对按代理设置的程序生效（非全局 VPN）；真实出口节点提供方会看到连接元数据")
                for k in ("ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy",
                          "NO_PROXY", "no_proxy"):
                    lines.append("export %s=%s" % (k, _sh_quote(pvars[k])))
            else:
                lines.append("# WireGuard/OpenVPN 为系统级隧道，无需代理环境变量；请勿在隧道外运行敏感程序")
        else:
            try:
                cfg_only = load_egress_config()
            except RegionError:
                cfg_only = {}
            if cfg_only.get("kind") and cfg_only.get("enabled", True):
                lines.append("# 已配置真实出口（%s）但尚未运行；augus-region run / browser 会拒绝直连，请先 augus-region egress up" % cfg_only.get("kind"))
    else:
        lines += [
            "unset AUGUS_REGION_SIM AUGUS_REGION_ID AUGUS_REGION_CODE AUGUS_REGION_NAME",
            "unset AUGUS_REGION_CITY_ID AUGUS_REGION_CITY AUGUS_REGION_LOCALE AUGUS_REGION_LANG",
            "unset AUGUS_REGION_CURRENCY AUGUS_SIMULATED_IP AUGUS_SIM_GEO_LAT AUGUS_SIM_GEO_LNG",
            "unset AUGUS_REGION_GEO_URL",
            "unset AUGUS_REGION_EGRESS AUGUS_REGION_EGRESS_KIND AUGUS_REGION_EXPECT_COUNTRY",
            "unset ALL_PROXY all_proxy HTTP_PROXY http_proxy HTTPS_PROXY https_proxy NO_PROXY no_proxy",
            "unset TZ LANGUAGE",
        ]
    with open(env_file(), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    try:
        # 可能包含代理认证信息，按私密文件保存
        os.chmod(env_file(), 0o600)
    except OSError:
        pass


def child_env(profile=None):
    env = os.environ.copy()
    for k in ("AUGUS_REGION_EGRESS", "AUGUS_REGION_EGRESS_KIND", "AUGUS_REGION_EXPECT_COUNTRY"):
        env.pop(k, None)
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
    cfg, rt = _active_egress()
    if cfg and rt:
        env.update(_egress_marker_vars(cfg))
        env.update(_proxy_env_vars(cfg, rt))
    else:
        env["AUGUS_REGION_EGRESS"] = "0"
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
        lines = ["// 区域模拟已停止：关闭 Firefox 地理定位模拟端点，恢复浏览器默认网络行为。",
                 "// 若要再次启用，请运行 augus-region use <地区> <城市>。",
                 "user_pref(\"geo.enabled\", false);",
                 "user_pref(\"geo.provider.network.url\", \"\");",
                 "user_pref(\"network.proxy.type\", 0);",
                 "user_pref(\"media.peerconnection.enabled\", true);"]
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
    lines = ["// Augus OS 27 January 区域模拟 Firefox profile（%s）" % VERSION]
    cfg, rt = _active_egress()
    if cfg and rt:
        kind = cfg.get("kind")
        lines.append("// 真实出口模式：%s；浏览器代理指向真实出口，并关闭 WebRTC/DNS 预取等直连泄漏面。" % kind)
        if kind == "http":
            prefs += [
                ('network.proxy.type', 1),
                ('network.proxy.http', cfg.get("host")),
                ('network.proxy.http_port', int(cfg.get("port"))),
                ('network.proxy.ssl', cfg.get("host")),
                ('network.proxy.ssl_port', int(cfg.get("port"))),
                ('network.proxy.share_proxy_settings', True),
                ('network.proxy.failover_direct', False),
                ('network.proxy.no_proxies_on', "localhost, 127.0.0.1, ::1"),
                ('network.proxy.allow_hijacking_localhost', False),
            ]
        elif kind in ("socks5", "ssh"):
            if kind == "ssh":
                phost, pport = "127.0.0.1", int(rt.get("local_port"))
            else:
                phost, pport = cfg.get("host"), int(cfg.get("port"))
            prefs += [
                ('network.proxy.type', 1),
                ('network.proxy.socks', phost),
                ('network.proxy.socks_port', pport),
                ('network.proxy.socks_version', 5),
                ('network.proxy.socks_remote_dns', True),
                ('network.proxy.failover_direct', False),
                ('network.proxy.no_proxies_on', "localhost, 127.0.0.1, ::1"),
                ('network.proxy.allow_hijacking_localhost', False),
            ]
        # 对所有真实出口类型关闭 WebRTC 主机候选与 DNS 预取，减少旁路直连泄漏
        prefs += [
            ('media.peerconnection.enabled', False),
            ('media.peerconnection.ice.proxy_only', True),
            ('media.peerconnection.ice.default_address_only', True),
            ('media.peerconnection.ice.no_host', True),
            ('network.dns.disablePrefetch', True),
            ('network.prefetch-next', False),
            ('network.predictor.enabled', False),
        ]
    else:
        lines.append("// 仅覆盖浏览器 Geolocation API 提供方指向本机模拟服务；不修改公网出口 IP。")
        try:
            cfg_only = load_egress_config()
        except RegionError:
            cfg_only = {}
        if cfg_only.get("kind") and cfg_only.get("enabled", True):
            lines.append("// 警告：已配置真实出口（%s）但当前未运行；augus-region browser 会拒绝启动，避免原 IP 直连泄漏。" % cfg_only.get("kind"))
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
    # 若已配置真实出口，启动模拟前必须先把真实出口拉起并通过国别校验；失败关闭，不进入“看似已模拟”的状态
    try:
        egress_cfg = load_egress_config()
    except RegionError:
        raise
    if egress_cfg.get("kind") and egress_cfg.get("enabled", True):
        start_egress(config=egress_cfg, profile=profile)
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
    # 先停止真实出口；若 WireGuard/OpenVPN 需要 root 而拿不到权限，保留模拟状态并如实报错，不假装已停止
    stop_egress(update_files=False)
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
        "egress": egress_status(cat),
        "note": "未启用真实出口时，本机环境模拟不改变公网出口 IP（模拟 IP 为 RFC 5737 文档地址）；"
                "配置并启动真实出口后，网站看到的是出口节点 IP。",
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
    # 失败关闭：配置了真实出口但未运行/未通过校验时，拒绝启动浏览器，防止真实 IP 直连泄漏
    _require_egress_ready(profile)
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


# ---------------------------------------------------------------------------
# 真实出口模式（Real Egress）：SOCKS5 / HTTP 代理 / SSH 隧道 / WireGuard / OpenVPN
# 说明：本模式必须借助外部出口节点，不是纯本机软件模拟。启动前进行在线校验，
# 只有出口 IP 归属目标国家且不是 RFC 5737/私网地址时才会标记为已启用。
# ---------------------------------------------------------------------------

EGRESS_KINDS = ("socks5", "http", "ssh", "wireguard", "openvpn")
DEFAULT_SSH_LOCAL_PORT = 1080
EGRESS_TABLE_NAME = "augus_egress"
EGRESS_CHECK_ENDPOINTS = (
    ("https://ipinfo.io/json", ("ip",), ("country",), ("city",), ("org",)),
    ("https://ifconfig.co/json", ("ip",), ("country_iso", "country"), ("city",), ("asn_org", "org")),
    ("https://ipapi.co/json/", ("ip",), ("country_code", "country"), ("city",), ("org", "asn")),
    ("https://ipwho.is/", ("ip",), ("country_code", "country"), ("city",), ("connection", "org")),
)
EGRESS_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


def egress_config_file():
    return os.path.join(config_dir(), "egress.json")


def egress_runtime_file():
    return os.path.join(config_dir(), "egress-runtime.json")


def egress_pid_file():
    return os.path.join(config_dir(), "egress-openvpn.pid")


def egress_log_file():
    return os.path.join(config_dir(), "egress.log")


def egress_profiles_dir():
    d = os.path.join(config_dir(), "egress-profiles")
    data_dir()
    os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def egress_watch_pid_file():
    return os.path.join(config_dir(), "egress-watch.pid")


def egress_watch_log_file():
    return os.path.join(config_dir(), "egress-watch.log")


def _allow_nonroot_egress_test():
    """仅隔离测试使用；生产环境必须 root 才能操作系统级隧道。"""
    return os.environ.get("AUGUS_REGION_TEST_ALLOW_NONROOT") == "1"


def _require_root_egress(action):
    if os.geteuid() != 0 and not _allow_nonroot_egress_test():
        raise RegionError("%s 需要 root 权限（例如：sudo augus-region egress up）" % action)


def _write_private_text(path, text):
    data_dir()
    tmp = "%s.tmp.%d" % (path, os.getpid())
    fd = None
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            fd = None
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _write_private_json(path, data):
    _write_private_text(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def load_egress_config():
    """读取真实出口配置；不存在返回 {}，损坏则抛 RegionError。"""
    path = egress_config_file()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("不是 JSON 对象")
        return data
    except Exception as exc:  # noqa: BLE001
        raise RegionError("读取真实出口配置失败: %s" % exc)


def save_egress_config(cfg):
    _write_private_json(egress_config_file(), cfg)


def load_egress_runtime():
    path = egress_runtime_file()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_egress_runtime(rt):
    _write_private_json(egress_runtime_file(), rt)


def _clear_egress_runtime():
    try:
        os.remove(egress_runtime_file())
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _egress_fingerprint(cfg):
    return hashlib.sha256(
        json.dumps(cfg or {}, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _valid_port(value, name="端口", minimum=1):
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise RegionError("%s 必须是整数" % name)
    if port < minimum or port > 65535:
        raise RegionError("%s 超出范围（%d-65535）" % (name, minimum))
    return port


def _validate_host(host, name="主机"):
    h = str(host or "").strip()
    if not h or len(h) > 255:
        raise RegionError("%s 无效" % name)
    if h.startswith("-") or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in h):
        raise RegionError("%s 含非法字符" % name)
    return h


def _parse_host_port(endpoint, default_port=None, name="地址"):
    s = str(endpoint or "").strip()
    if not s:
        raise RegionError("%s 不能为空" % name)
    if "@" in s and "://" not in s:
        raise RegionError("不要在%s里直接写用户名密码；请用 --username / --password-file" % name)
    host = None
    port = None
    try:
        if "://" in s:
            u = urllib.parse.urlsplit(s)
            if u.path not in ("", "/") or u.query or u.fragment:
                raise RegionError("%s 不应包含路径或参数" % name)
            if u.username is not None or u.password is not None:
                raise RegionError("不要在%s里直接写用户名密码；请用 --username / --password-file" % name)
            host, port = u.hostname, u.port
        else:
            if "/" in s:
                raise RegionError("%s 格式应为 host:port" % name)
            u = urllib.parse.urlsplit("//" + s)
            host, port = u.hostname, u.port
    except ValueError as exc:
        raise RegionError("%s 格式无效: %s" % (name, exc))
    if not host:
        raise RegionError("%s 格式应为 host:port" % name)
    host = _validate_host(host)
    if port is None:
        port = default_port
    if port is None:
        raise RegionError("%s 需要包含端口（host:port）" % name)
    port = _valid_port(port, name="%s端口" % name)
    return host, port


def _parse_ssh_target(target):
    s = str(target or "").strip()
    if s.count("@") != 1:
        raise RegionError("SSH 目标格式应为 user@host")
    user, host = s.split("@", 1)
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", user or "") or user.startswith("-"):
        raise RegionError("SSH 用户名无效")
    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not re.fullmatch(r"[A-Za-z0-9.:_-]{1,255}", host or "") or host.startswith("-"):
        raise RegionError("SSH 主机名无效")
    return user, host


def _resolve_expect_country(ref, profile=None):
    cat = load_catalog()
    if ref:
        region = find_region(ref, cat)
        code = str(region.get("code") or "").upper()
    else:
        code = str((profile or {}).get("region_code") or "US").upper()
    if not re.fullmatch(r"[A-Z]{2}", code):
        raise RegionError("无法确定目标国家代码，请用 --country 指定（例如 US）")
    return code


def _resolve_expect_city(ref, country, profile=None):
    """把 --city 解析为 (显示名, 英文名)。支持 auto / 当前档案城市 id / name / name_en。"""
    raw = str(ref or "").strip()
    if not raw:
        return "", ""
    if len(raw) > 64 or any(ord(c) < 32 for c in raw):
        raise RegionError("目标城市名称无效（最长 64 个字符，不能包含控制字符）")
    low = raw.lower()
    prof_match = (profile and str(profile.get("region_code") or "").upper() == str(country or "").upper()
                  and low in ("auto", str(profile.get("city_id") or "").lower(),
                              str(profile.get("city_name") or "").lower(),
                              str(profile.get("city_name_en") or "").lower()))
    if prof_match:
        return (str(profile.get("city_name") or raw),
                str(profile.get("city_name_en") or profile.get("city_id") or ""))
    # 尝试在当前国家目录内按 id/name/name_en 查找，补充英文名
    try:
        region = find_region(country)
        for c in region_cities(region):
            if low in (str(c.get("id") or "").lower(), str(c.get("name") or "").lower(),
                       str(c.get("name_en") or "").lower()):
                return str(c.get("name") or raw), str(c.get("name_en") or "")
    except Exception:  # noqa: BLE001
        pass
    return raw, ""


def configure_egress(kind, endpoint=None, expect_country=None, username=None, password=None,
                     password_file=None, ssh_port=22, identity=None, local_port=None,
                     expect_city=None, killswitch=None, auto_reconnect=None):
    """校验并保存真实出口配置（只保存，不启动；enabled=True 表示启用真实出口模式）。"""
    kind = str(kind or "").strip().lower()
    if kind not in EGRESS_KINDS:
        raise RegionError("真实出口类型只支持：%s" % " / ".join(EGRESS_KINDS))
    prof = active_profile()
    country = _resolve_expect_country(expect_country, prof)
    if password_file:
        if password:
            raise RegionError("--password 与 --password-file 不能同时使用")
        try:
            with open(os.path.expanduser(password_file), "r", encoding="utf-8") as f:
                password = f.read().rstrip("\r\n")
        except OSError as exc:
            raise RegionError("读取密码文件失败: %s" % exc)
    username = str(username or "")
    password = str(password or "")
    if len(username) > 255 or len(password) > 512:
        raise RegionError("代理用户名或密码过长")
    if "\n" in username or "\r" in username or "\n" in password or "\r" in password:
        raise RegionError("代理用户名或密码不能包含换行")

    city_name, city_name_en = _resolve_expect_city(expect_city, country, prof)
    want_killswitch = bool(killswitch)
    if want_killswitch and kind not in ("wireguard", "openvpn"):
        raise RegionError("Kill-Switch 只支持 WireGuard / OpenVPN 系统级隧道；"
                          "SOCKS5/HTTP/SSH 是按应用代理，无法用全局防火墙拦截其他程序直连")
    cfg = {
        "version": VERSION,
        "enabled": True,
        "kind": kind,
        "expect_country": country,
        "expect_city": city_name,
        "expect_city_en": city_name_en,
        "killswitch": want_killswitch,
        "auto_reconnect": bool(auto_reconnect),
        "updated_at": _now(),
    }
    if kind in ("socks5", "http"):
        host, port = _parse_host_port(endpoint, name="代理地址")
        cfg.update({"host": host, "port": port, "username": username, "password": password})
    elif kind == "ssh":
        user, host = _parse_ssh_target(endpoint)
        sp = _valid_port(ssh_port, name="SSH 端口")
        lp = _valid_port(local_port if local_port else DEFAULT_SSH_LOCAL_PORT,
                         name="本地隧道端口", minimum=1024)
        if lp == DEFAULT_PORT:
            raise RegionError("本地隧道端口不能与本机定位服务端口 %d 冲突" % DEFAULT_PORT)
        ident = ""
        if identity:
            ident = os.path.abspath(os.path.expanduser(identity))
            if not os.path.isfile(ident):
                raise RegionError("SSH 私钥文件不存在: %s" % ident)
        cfg.update({"ssh_user": user, "ssh_host": host, "ssh_port": sp,
                    "identity": ident, "local_port": lp})
    else:
        path = os.path.abspath(os.path.expanduser(str(endpoint or "")))
        if not path or not os.path.isfile(path):
            raise RegionError("%s 配置文件不存在: %s" % (kind, path))
        cfg["config_path"] = path

    # 配置变化前先停止旧的真实出口，避免旧隧道/旧 Kill-Switch 规则残留
    old_rt = load_egress_runtime()
    if old_rt:
        stop_egress(update_files=False, stop_watchdog=False)
    save_egress_config(cfg)
    _refresh_region_files_if_active()
    return cfg


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except OSError:
        return False
    try:
        with open("/proc/%d/stat" % pid, "r", encoding="utf-8", errors="replace") as f:
            stat = f.read()
        # 进程名可能包含空格或括号，取最后一个 ')' 后面的状态字符
        tail = stat[stat.rfind(")") + 2:]
        if tail[:1] == "Z":
            return False
    except OSError:
        pass
    return True


def _tcp_open(host, port, timeout=0.35):
    try:
        with socket.create_connection((str(host), int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _terminate_pid(pid, group=False, wait=2.0):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return
    if pid <= 1:
        return
    if not _pid_alive(pid):
        return

    def _send(sig):
        if group:
            try:
                os.killpg(pid, sig)
                return
            except OSError:
                pass
        try:
            os.kill(pid, sig)
        except OSError:
            pass

    _send(signal.SIGTERM)
    deadline = time.time() + wait
    while time.time() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.05)
    _send(signal.SIGKILL)


def _wg_quick_down(config_path):
    wg_quick = shutil.which("wg-quick")
    if not wg_quick:
        raise RegionError("找不到 wg-quick，无法关闭 WireGuard 隧道")
    _require_root_egress("关闭 WireGuard 真实出口")
    p = subprocess.run([wg_quick, "down", str(config_path)], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True, timeout=30)
    if p.returncode != 0:
        msg = (p.stderr or p.stdout or "").strip()[:300]
        raise RegionError("wg-quick down 失败: %s" % (msg or "退出码 %d" % p.returncode))


def _resolve_endpoint_ips(host, port, proto="udp"):
    """把 endpoint 主机解析为 IP 列表（纯数字 IP 不触发 DNS，便于隔离测试）。"""
    h = str(host or "").strip()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    p = _valid_port(port, name="节点端口")
    proto = "udp" if str(proto or "udp").lower().startswith("udp") else "tcp"
    try:
        ip_obj = ipaddress.ip_address(h)
        return [(str(ip_obj), p, proto)]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(h, p, socket.AF_UNSPEC, 0)
    except OSError as exc:
        raise RegionError("无法解析节点地址 %s: %s" % (h, exc))
    out = []
    for info in infos:
        addr = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(str(addr).split("%")[0])
        except ValueError:
            continue
        item = (str(ip_obj), p, proto)
        if item not in out:
            out.append(item)
    if not out:
        raise RegionError("节点地址 %s 没有解析到可用 IP" % h)
    return out


def _wg_config_endpoint(config_path):
    endpoint = ""
    section = ""
    try:
        with open(config_path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                if line.startswith("[") and line.endswith("]"):
                    section = line[1:-1].strip().lower()
                    continue
                if section == "peer" and "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip().lower() == "endpoint":
                        endpoint = v.strip()
    except OSError as exc:
        raise RegionError("读取 WireGuard 配置失败: %s" % exc)
    if not endpoint:
        raise RegionError("WireGuard 配置缺少 [Peer] Endpoint，无法建立 Kill-Switch 允许规则")
    host, port = _parse_host_port(endpoint, name="WireGuard Endpoint")
    return _resolve_endpoint_ips(host, port, "udp")


def _wg_interface_name(config_path):
    stem = os.path.splitext(os.path.basename(str(config_path or "")))[0]
    if not re.fullmatch(r"[A-Za-z0-9_=+.-]{1,15}", stem or ""):
        raise RegionError("WireGuard 配置文件名不能作为接口名（需 1-15 位字母数字 _=+.-）: %s" % stem)
    return stem


def _openvpn_remotes_and_dev(config_path):
    remotes = []
    dev = ""
    try:
        with open(config_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError as exc:
        raise RegionError("读取 OpenVPN 配置失败: %s" % exc)
    for raw in lines:
        line = raw.split("#", 1)[0].split(";", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        key = parts[0].lower()
        if key == "dev" and len(parts) >= 2:
            dev = parts[1]
        elif key == "remote" and len(parts) >= 2:
            host = parts[1]
            port = 1194
            proto = "udp"
            rest = parts[2:]
            if rest and rest[0].isdigit():
                port = int(rest.pop(0))
            if rest:
                cand = rest[0].lower()
                if cand.startswith(("udp", "tcp")):
                    proto = cand
            remotes.extend(_resolve_endpoint_ips(host, port, proto))
    if not remotes:
        raise RegionError("OpenVPN 配置缺少 remote 行，无法建立 Kill-Switch 允许规则")
    return remotes, dev


def _openvpn_tunnel_if(config_path, dev=""):
    if not dev:
        _rem, dev = _openvpn_remotes_and_dev(config_path)
    if dev and re.fullmatch(r"(tun|tap)\d+", dev):
        return dev
    if dev and dev not in ("tun", "tap"):
        return dev
    # 配置写的是通用 "dev tun/tap"：尝试从日志里找真实设备名
    try:
        with open(egress_log_file(), "r", encoding="utf-8", errors="replace") as f:
            tail = f.read()[-20000:]
        found = re.findall(r"\b(tun\d+|tap\d+)\b", tail)
        if found:
            return found[-1]
    except OSError:
        pass
    return (dev or "tun") + "0"


def _killswitch_plan(cfg):
    kind = cfg.get("kind")
    if kind == "wireguard":
        iface = _wg_interface_name(cfg.get("config_path"))
        endpoints = _wg_config_endpoint(cfg.get("config_path"))
    elif kind == "openvpn":
        endpoints, dev = _openvpn_remotes_and_dev(cfg.get("config_path"))
        iface = _openvpn_tunnel_if(cfg.get("config_path"), dev)
    else:
        raise RegionError("Kill-Switch 只支持 WireGuard / OpenVPN 系统级隧道")
    return iface, endpoints


def _killswitch_ruleset(iface, endpoints):
    rules = [
        'table inet %s {' % EGRESS_TABLE_NAME,
        '    chain output {',
        '        type filter hook output priority 0; policy drop;',
        '        oifname "lo" accept',
        '        ct state established,related accept',
        '        udp sport 68 udp dport 67 accept',
        '        oifname "%s" accept' % iface,
    ]
    for ip, port, proto in endpoints:
        if ":" in ip:
            rules.append('        ip6 daddr %s %s dport %d accept' % (ip, proto, port))
        else:
            rules.append('        ip daddr %s %s dport %d accept' % (ip, proto, port))
    rules += ['    }', '}', '']
    return "\n".join(rules)


def _killswitch_apply(cfg, rt=None):
    """为系统级隧道安装 nftables 默认拒绝出站规则（需 root）。"""
    _require_root_egress("启用 Kill-Switch")
    nft = shutil.which("nft")
    if not nft:
        raise RegionError("未找到 nft 命令；请安装 nftables 后再启用 Kill-Switch")
    iface, endpoints = _killswitch_plan(cfg)
    if not _allow_nonroot_egress_test() and not os.path.isdir("/sys/class/net/%s" % iface):
        raise RegionError("未找到隧道接口 %s；Kill-Switch 已拒绝启用以免误断网络" % iface)
    ruleset = _killswitch_ruleset(iface, endpoints)
    # 清理可能残留的旧表（失败忽略，后面 -f 会给出真正错误）
    subprocess.run([nft, "delete", "table", "inet", EGRESS_TABLE_NAME],
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
    p = subprocess.run([nft, "-f", "-"], input=ruleset, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True, timeout=10)
    if p.returncode != 0:
        msg = (p.stderr or p.stdout or "").strip()[:300]
        raise RegionError("启用 Kill-Switch 失败: %s" % (msg or "退出码 %d" % p.returncode))
    return {
        "active": True, "table": "inet %s" % EGRESS_TABLE_NAME, "interface": iface,
        "endpoints": [{"ip": ip, "port": port, "proto": proto} for ip, port, proto in endpoints],
        "applied_at": _now(),
    }


def _killswitch_remove():
    """移除 Kill-Switch nftables 表；表不存在视为已清理。"""
    _require_root_egress("移除 Kill-Switch 规则")
    nft = shutil.which("nft")
    if not nft:
        raise RegionError("未找到 nft 命令，无法移除 Kill-Switch 规则（可手动 nft delete table inet %s）" % EGRESS_TABLE_NAME)
    p = subprocess.run([nft, "delete", "table", "inet", EGRESS_TABLE_NAME],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
    if p.returncode != 0:
        msg = (p.stderr or p.stdout or "").strip()
        low = msg.lower()
        if "no such file" not in low and "does not exist" not in low:
            raise RegionError("移除 Kill-Switch 规则失败: %s" % (msg[:300] or "退出码 %d" % p.returncode))
    return True


def _stop_runtime_processes(rt):
    kind = (rt or {}).get("kind")
    if kind == "ssh":
        _terminate_pid(rt.get("pid"), group=True, wait=2.0)
    elif kind == "openvpn":
        pid = rt.get("pid")
        if not pid:
            try:
                pid = int(open(egress_pid_file(), "r", encoding="utf-8").read().strip())
            except (OSError, ValueError):
                pid = None
        _terminate_pid(pid, group=False, wait=3.0)
        try:
            if os.path.exists(egress_pid_file()):
                os.remove(egress_pid_file())
        except OSError:
            pass
    elif kind == "wireguard":
        cfg_path = rt.get("config_path")
        if cfg_path:
            _wg_quick_down(cfg_path)


def _runtime_healthy(cfg, rt):
    if not isinstance(rt, dict) or not rt.get("active"):
        return False
    if cfg and rt.get("fingerprint") and rt["fingerprint"] != _egress_fingerprint(cfg):
        return False
    kind = rt.get("kind") or (cfg or {}).get("kind")
    if kind == "ssh":
        return _pid_alive(rt.get("pid")) and _tcp_open("127.0.0.1", rt.get("local_port"), timeout=0.35)
    if kind == "openvpn":
        return _pid_alive(rt.get("pid"))
    if kind in ("socks5", "http"):
        host = rt.get("host") or (cfg or {}).get("host")
        port = rt.get("port") or (cfg or {}).get("port")
        return bool(host and port and _tcp_open(host, port, timeout=0.35))
    if kind == "wireguard":
        return not bool(rt.get("tunnel_stopped"))
    return False


def _active_egress():
    """返回当前健康运行的真实出口 (cfg, runtime)；无则 (None, None)。"""
    try:
        cfg = load_egress_config()
    except RegionError:
        return None, None
    if not (cfg.get("kind") and cfg.get("enabled", True)):
        return None, None
    rt = load_egress_runtime()
    if _runtime_healthy(cfg, rt):
        return cfg, rt
    return None, None


def egress_required():
    """是否要求必须走真实出口（配置存在且 enabled）。配置损坏时也按要求处理（失败关闭）。"""
    try:
        cfg = load_egress_config()
    except RegionError:
        return True
    return bool(cfg.get("kind") and cfg.get("enabled", True))


def _proxy_env_vars(cfg, rt):
    if not cfg or not rt:
        return {}
    kind = cfg.get("kind")
    if kind not in ("socks5", "http", "ssh"):
        return {}
    if kind == "ssh":
        host, port = "127.0.0.1", rt.get("local_port")
        scheme, user, password = "socks5h", "", ""
    else:
        host, port = cfg.get("host"), cfg.get("port")
        scheme = "socks5h" if kind == "socks5" else "http"
        user, password = cfg.get("username") or "", cfg.get("password") or ""
    if not host or not port:
        return {}
    auth = ""
    if user and kind != "ssh":
        auth = "%s:%s@" % (urllib.parse.quote(str(user), safe=""),
                           urllib.parse.quote(str(password), safe=""))
    host_text = "[%s]" % host if ":" in str(host) and not str(host).startswith("[") else str(host)
    url = "%s://%s%s:%d" % (scheme, auth, host_text, int(port))
    return {
        "ALL_PROXY": url, "all_proxy": url,
        "HTTP_PROXY": url, "http_proxy": url,
        "HTTPS_PROXY": url, "https_proxy": url,
        "NO_PROXY": "localhost,127.0.0.1,::1", "no_proxy": "localhost,127.0.0.1,::1",
    }


def _egress_marker_vars(cfg):
    if not cfg:
        return {}
    return {"AUGUS_REGION_EGRESS": "1",
            "AUGUS_REGION_EGRESS_KIND": str(cfg.get("kind") or ""),
            "AUGUS_REGION_EXPECT_COUNTRY": str(cfg.get("expect_country") or "")}


def _refresh_region_files_if_active():
    prof = active_profile()
    if prof:
        write_env_file(prof)
        write_browser_prefs(prof, port=prof.get("port"))


def _require_egress_ready(profile=None):
    """运行程序/浏览器前的失败关闭检查：配置了真实出口就必须健康运行且校验通过。"""
    try:
        cfg = load_egress_config()
    except RegionError as exc:
        raise RegionError("真实出口配置损坏，拒绝直连: %s" % exc)
    if not (cfg.get("kind") and cfg.get("enabled", True)):
        return None
    if profile and cfg.get("expect_country") and profile.get("region_code"):
        if str(cfg["expect_country"]).upper() != str(profile["region_code"]).upper():
            raise RegionError("真实出口目标国别 %s 与当前模拟地区 %s 不一致；请重新配置 --country %s" % (
                cfg["expect_country"], profile["region_code"], profile["region_code"]))
    if profile and not _profile_city_matches(cfg, profile):
        raise RegionError("真实出口目标城市 %s 与当前模拟城市 %s 不一致；请重新配置目标城市" % (
            cfg.get("expect_city") or cfg.get("expect_city_en"), profile.get("city_name")))
    rt = load_egress_runtime()
    if not _runtime_healthy(cfg, rt):
        raise RegionError("已配置真实出口（%s）但未运行或进程已退出；为防原 IP 泄漏拒绝直连。"
                          "请运行 augus-region egress up（或重新 augus-region use）" % cfg.get("kind"))
    if not (rt.get("verify") or {}).get("ok"):
        raise RegionError("真实出口尚未通过出口国别在线校验；请先运行 augus-region egress verify")
    return cfg, rt


def require_egress_ready(profile=None):
    """公开的失败关闭检查（CLI/GUI 在运行程序或浏览器前调用）。"""
    return _require_egress_ready(profile)


# ---------------------------------------------------------------------------
# 通过 SOCKS5 / HTTP 代理发起 HTTPS 校验请求（纯标准库，确保请求真的走出口）
# ---------------------------------------------------------------------------
def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise RegionError("代理连接提前关闭")
        buf += chunk
    return buf


def _socks5_connect(proxy_host, proxy_port, dest_host, dest_port, username="", password="", timeout=6.0):
    s = socket.create_connection((str(proxy_host), int(proxy_port)), timeout=timeout)
    try:
        s.settimeout(timeout)
        methods = [0x00] + ([0x02] if username else [])
        s.sendall(bytes([5, len(methods)]) + bytes(methods))
        ver, method = _recv_exact(s, 2)
        if ver != 5:
            raise RegionError("SOCKS5 握手响应版本异常")
        if method == 0xFF:
            raise RegionError("SOCKS5 代理拒绝认证方式")
        if method == 0x02:
            if not username:
                raise RegionError("SOCKS5 代理要求用户名密码认证")
            ub = str(username).encode("utf-8")
            pb = str(password).encode("utf-8")
            if len(ub) > 255 or len(pb) > 255:
                raise RegionError("SOCKS5 用户名或密码过长")
            s.sendall(bytes([1, len(ub)]) + ub + bytes([len(pb)]) + pb)
            av, status = _recv_exact(s, 2)
            if av != 1 or status != 0:
                raise RegionError("SOCKS5 用户名密码认证失败")
        elif method != 0x00:
            raise RegionError("SOCKS5 代理返回不支持的认证方式 %d" % method)

        try:
            ip = ipaddress.ip_address(str(dest_host))
            addr = (b"\x01" + ip.packed) if ip.version == 4 else (b"\x04" + ip.packed)
        except ValueError:
            hb = str(dest_host).encode("idna")
            if len(hb) > 255:
                raise RegionError("目标主机名过长")
            addr = b"\x03" + bytes([len(hb)]) + hb
        s.sendall(b"\x05\x01\x00" + addr + int(dest_port).to_bytes(2, "big"))
        ver, rep, _rsv, atyp = _recv_exact(s, 4)
        if ver != 5 or rep != 0:
            raise RegionError("SOCKS5 CONNECT 失败（reply=%d）" % rep)
        if atyp == 1:
            _recv_exact(s, 4)
        elif atyp == 4:
            _recv_exact(s, 16)
        elif atyp == 3:
            ln = _recv_exact(s, 1)[0]
            _recv_exact(s, ln)
        else:
            raise RegionError("SOCKS5 返回未知地址类型 %d" % atyp)
        _recv_exact(s, 2)
        return s
    except Exception:
        try:
            s.close()
        except OSError:
            pass
        raise


def _tls_wrap(sock, host, timeout):
    ctx = ssl.create_default_context()
    tls = ctx.wrap_socket(sock, server_hostname=str(host))
    tls.settimeout(timeout)
    return tls


def _host_header(host, port, scheme):
    h = "[%s]" % host if ":" in str(host) and not str(host).startswith("[") else str(host)
    default = 443 if scheme == "https" else 80
    return h if int(port) == default else "%s:%d" % (h, int(port))


def _read_http_body(sock):
    raw = b""
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        raw += chunk
        if len(raw) > 2 * 1024 * 1024:
            raise RegionError("出口校验接口响应过大")
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        raise RegionError("出口校验接口 HTTP 响应格式无效")
    lines = head.split(b"\r\n")
    status_line = lines[0].decode("latin-1", "replace")
    parts = status_line.split()
    code = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    if code != 200:
        raise RegionError("出口校验接口返回 %s" % status_line)
    headers = {}
    for line in lines[1:]:
        if b":" in line:
            k, v = line.split(b":", 1)
            headers[k.decode("latin-1").strip().lower()] = v.decode("latin-1").strip()
    if "chunked" in headers.get("transfer-encoding", "").lower():
        data = body
        out = b""
        while True:
            idx = data.find(b"\r\n")
            if idx < 0:
                break
            size_text = data[:idx].split(b";")[0].strip()
            try:
                size = int(size_text, 16)
            except ValueError:
                break
            data = data[idx + 2:]
            if size == 0:
                break
            out += data[:size]
            data = data[size + 2:]
        body = out
    elif "content-length" in headers:
        try:
            body = body[:int(headers["content-length"])]
        except ValueError:
            pass
    return body


def _http_request_json(url, connect_sock, proxy_mode="socks", proxy_auth_header=""):
    """connect_sock 已连到代理/目标；proxy_mode: socks / connect / http_proxy。"""
    parts = urllib.parse.urlsplit(url)
    scheme = (parts.scheme or "http").lower()
    host = parts.hostname
    if scheme not in ("http", "https") or not host:
        raise RegionError("不支持的校验 URL: %s" % url)
    port = parts.port or (443 if scheme == "https" else 80)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    timeout = connect_sock.gettimeout() or 6.0
    sock = connect_sock
    try:
        if proxy_mode == "connect":
            host_hdr = _host_header(host, port, scheme)
            req = "CONNECT %s HTTP/1.1\r\nHost: %s\r\n%s\r\n" % (host_hdr, host_hdr, proxy_auth_header)
            sock.sendall(req.encode("latin-1"))
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    raise RegionError("HTTP 代理 CONNECT 连接关闭")
                buf += chunk
                if len(buf) > 65536:
                    raise RegionError("HTTP 代理 CONNECT 响应过大")
            head, _sep, rest = buf.partition(b"\r\n\r\n")
            status = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            sp = status.split()
            if len(sp) < 2 or sp[1] != "200":
                raise RegionError("HTTP 代理 CONNECT 失败: %s" % status)
            if rest:
                raise RegionError("HTTP 代理 CONNECT 返回异常额外数据")
            sock = _tls_wrap(sock, host, timeout)
            target = path
        elif scheme == "https":
            sock = _tls_wrap(sock, host, timeout)
            target = path
        elif proxy_mode == "http_proxy":
            target = "%s://%s%s" % (scheme, _host_header(host, port, scheme), path)
        else:
            target = path
        host_hdr = _host_header(host, port, scheme)
        req = ("GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: AugusRegion/%s\r\n"
               "Accept: application/json\r\nConnection: close\r\n%s\r\n") % (
            target, host_hdr, VERSION, proxy_auth_header)
        sock.sendall(req.encode("latin-1"))
        body = _read_http_body(sock)
        return json.loads(body.decode("utf-8", "replace"))
    finally:
        try:
            sock.close()
        except OSError:
            pass

def _socks5_proxy_get_json(url, proxy_host, proxy_port, username, password, timeout):
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname
    if not host:
        raise RegionError("校验 URL 无效: %s" % url)
    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    raw = _socks5_connect(proxy_host, proxy_port, host, port, username, password, timeout)
    return _http_request_json(url, raw, proxy_mode="socks", proxy_auth_header="")


def _http_proxy_get_json(url, proxy_host, proxy_port, username, password, timeout):
    raw = socket.create_connection((str(proxy_host), int(proxy_port)), timeout=timeout)
    auth_header = ""
    if username:
        token = base64.b64encode(("%s:%s" % (username, password or "")).encode("utf-8")).decode("ascii")
        auth_header = "Proxy-Authorization: Basic %s\r\n" % token
    parts = urllib.parse.urlsplit(url)
    proxy_mode = "connect" if parts.scheme.lower() == "https" else "http_proxy"
    return _http_request_json(url, raw, proxy_mode=proxy_mode, proxy_auth_header=auth_header)


def _direct_http_json(url, timeout=4.0):
    """显式绕过环境代理的直连请求；用于 WireGuard/OpenVPN 隧道内直接探测出口。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8", "replace"))


def _egress_fetch_json(kind, cfg, rt, url, timeout):
    if kind == "socks5":
        return _socks5_proxy_get_json(url, cfg["host"], int(cfg["port"]),
                                      cfg.get("username") or "", cfg.get("password") or "", timeout)
    if kind == "ssh":
        return _socks5_proxy_get_json(url, "127.0.0.1", int(rt["local_port"]), "", "", timeout)
    if kind == "http":
        return _http_proxy_get_json(url, cfg["host"], int(cfg["port"]), cfg.get("username") or "",
                                    cfg.get("password") or "", timeout)
    return _direct_http_json(url, timeout=timeout)


def _pick_first(data, keys):
    for k in keys or ():
        v = data.get(k)
        if isinstance(v, dict):
            for sub in ("org", "isp", "asn", "name"):
                if v.get(sub):
                    return str(v[sub]).strip()
        elif v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _extract_check(data, ip_keys, country_keys, city_keys=(), org_keys=()):
    if not isinstance(data, dict):
        return {}
    ip = _pick_first(data, ip_keys)
    country = _pick_first(data, country_keys)
    city = _pick_first(data, city_keys or ("city", "city_name", "locality"))
    org = _pick_first(data, org_keys or ("org", "asn_org", "isp", "organization"))
    if not org and isinstance(data.get("connection"), dict):
        org = str(data["connection"].get("org") or data["connection"].get("isp") or "").strip()
    asn = str(data.get("asn") or "").strip()
    if not asn and isinstance(data.get("connection"), dict):
        asn = str(data["connection"].get("asn") or "").strip()
    region = str(data.get("region") or data.get("regionName") or data.get("region_name") or "").strip()
    return {"ip": ip, "country": country, "city": city, "region": region, "org": org, "asn": asn}


def _norm_geo_text(value):
    s = unicodedata.normalize("NFKD", str(value or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.casefold()
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s)


def _city_ok(raw_city, cfg):
    expected = [str((cfg or {}).get("expect_city") or ""), str((cfg or {}).get("expect_city_en") or "")]
    expected = [x for x in expected if x.strip()]
    if not expected:
        return True
    rc = _norm_geo_text(raw_city)
    if not rc:
        return False
    for exp in expected:
        en = _norm_geo_text(exp)
        if not en:
            continue
        if en == rc or (len(en) >= 4 and (en in rc or rc in en)):
            return True
    return False


def _profile_city_matches(cfg, profile):
    if not profile:
        return True
    if not str((cfg or {}).get("expect_city") or "").strip() and not str((cfg or {}).get("expect_city_en") or "").strip():
        return True
    for k in ("city_name", "city_name_en", "city_id"):
        if profile.get(k) and _city_ok(profile[k], cfg):
            return True
    return False


def _country_ok(raw_country, expected_code):
    c = str(raw_country or "").strip().upper()
    exp = str(expected_code or "").strip().upper()
    if not c or not exp:
        return False
    if c == exp:
        return True
    # 有些接口返回国家英文名，按地区目录的 name_en 再比对一次
    try:
        reg = find_region(exp)
        name_en = str(reg.get("name_en") or "").strip().upper()
        if name_en and c == name_en:
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def verify_egress(config=None, profile=None, runtime=None, timeout=None):
    """通过真实出口请求 IP/国家校验接口；出口 IP 必须是公网地址且国家匹配才 ok。"""
    try:
        cfg = copy.deepcopy(config if config is not None else load_egress_config())
    except RegionError as exc:
        return {"ok": False, "error": str(exc), "checked_at": _now()}
    kind = (cfg or {}).get("kind", "")
    expected = str((profile or {}).get("region_code") or (cfg or {}).get("expect_country") or "US").upper()
    base = {"ok": False, "via": kind, "expected_country": expected, "checked_at": _now()}
    if kind not in EGRESS_KINDS:
        base["error"] = "尚未配置真实出口"
        return base
    rt = runtime if runtime is not None else load_egress_runtime()
    if kind == "ssh":
        if not rt or not rt.get("active") or not rt.get("local_port"):
            base["error"] = "SSH 真实出口未启动"
            return base
    elif kind in ("wireguard", "openvpn"):
        if not rt or not rt.get("active"):
            base["error"] = "%s 真实出口未启动" % kind
            return base
    try:
        timeout = float(timeout or os.environ.get("AUGUS_REGION_EGRESS_TIMEOUT") or 6.0)
    except ValueError:
        timeout = 6.0
    override = os.environ.get("AUGUS_REGION_EGRESS_CHECK_URL")
    if override:
        endpoints = ((override, ("ip", "query"), ("country_code", "country", "country_iso"),
                      ("city", "city_name"), ("org", "asn_org", "connection")),)
    else:
        endpoints = EGRESS_CHECK_ENDPOINTS
    errors = []
    for url, ip_keys, country_keys, city_keys, org_keys in endpoints:
        try:
            t0 = time.time()
            data = _egress_fetch_json(kind, cfg, rt, url, timeout)
            latency_ms = int(round((time.time() - t0) * 1000))
            info = _extract_check(data, ip_keys, country_keys, city_keys, org_keys)
            ip = info.get("ip", "")
            country = info.get("country", "")
            city = info.get("city", "")
            if not ip:
                errors.append("%s: 响应缺少 IP" % url)
                continue
            try:
                ip_obj = ipaddress.ip_address(ip)
                is_public = bool(ip_obj.is_global)
            except ValueError:
                errors.append("%s: 返回的 IP 格式无效 %s" % (url, ip))
                continue
            matches = _country_ok(country, expected)
            expects_city = bool(str(cfg.get("expect_city") or "").strip() or str(cfg.get("expect_city_en") or "").strip())
            city_ok = True if not expects_city else _city_ok(city, cfg)
            ok = bool(is_public and matches and city_ok)
            if ok:
                err = ""
            elif not matches:
                err = "出口 IP %s 归属 %s，与目标 %s 不一致" % (ip, str(country).upper() or "未知", expected)
            elif not city_ok:
                target_city = str(cfg.get("expect_city") or cfg.get("expect_city_en") or "").strip()
                if not city:
                    err = ("出口 IP %s 归属国家正确，但校验接口未返回城市，无法确认目标城市 %s"
                           % (ip, target_city))
                else:
                    err = "出口 IP %s 城市为 %s，与目标城市 %s 不一致" % (ip, city, target_city)
            else:
                err = "出口 IP %s 不是公网地址" % ip
            res = dict(base)
            res.update({
                "ok": ok, "ip": ip, "country": str(country).upper(), "city": city,
                "region": info.get("region", ""), "org": info.get("org", ""), "asn": info.get("asn", ""),
                "latency_ms": latency_ms, "source": url, "public_ip": is_public,
                "country_ok": matches, "city_ok": city_ok,
                "expected_city": str(cfg.get("expect_city") or ""),
                "expected_city_en": str(cfg.get("expect_city_en") or ""),
                "error": err,
            })
            return res
        except Exception as exc:  # noqa: BLE001
            errors.append("%s: %s" % (url, exc))
    base["error"] = "; ".join(errors)[-500:] or "出口校验失败"
    return base


def recheck_egress(stop_on_fail=True):
    """运行中复验：通过则刷新运行态校验结果；失败则按失败关闭自动停止隧道（仍保留守护进程配置）。"""
    res = verify_egress()
    rt = load_egress_runtime()
    if rt.get("active"):
        rt["verify"] = res
        rt["last_verify_epoch"] = time.time()
        try:
            save_egress_runtime(rt)
        except Exception:  # noqa: BLE001
            pass
        if not res.get("ok") and stop_on_fail:
            try:
                stop_egress(update_files=True, stop_watchdog=False)
                res["stopped_on_fail"] = True
                res["stop_reason"] = "运行中复验未通过，已自动停止真实出口，避免继续使用异常出口"
            except Exception as exc:  # noqa: BLE001
                res["stopped_on_fail"] = False
                res["stop_error"] = str(exc)
    return res


def start_egress(config=None, profile=None, verify_now=True):
    """启动真实出口并做在线校验；失败自动清理，不留下未校验的“假生效”状态。"""
    try:
        cfg = copy.deepcopy(config if config is not None else load_egress_config())
    except RegionError:
        raise
    if not cfg or not cfg.get("kind"):
        raise RegionError("尚未配置真实出口；先用：augus-region egress set <类型> <地址> --country US")
    if not cfg.get("enabled", True):
        raise RegionError("真实出口配置当前未启用")
    kind = cfg.get("kind")
    if kind not in EGRESS_KINDS:
        raise RegionError("未知真实出口类型: %s" % kind)
    if profile and cfg.get("expect_country") and profile.get("region_code"):
        if str(cfg["expect_country"]).upper() != str(profile["region_code"]).upper():
            raise RegionError("真实出口目标国别 %s 与模拟地区 %s 不一致；请重新配置 --country %s" % (
                cfg["expect_country"], profile["region_code"], profile["region_code"]))
    if profile and not _profile_city_matches(cfg, profile):
        raise RegionError("真实出口目标城市 %s 与模拟城市 %s 不一致；请重新配置目标城市" % (
            cfg.get("expect_city") or cfg.get("expect_city_en"), profile.get("city_name")))

    # 先清理旧运行态（含旧 Kill-Switch 规则），避免新旧隧道叠加
    old_rt = load_egress_runtime()
    if old_rt:
        stop_egress(update_files=False, stop_watchdog=False)

    fp = _egress_fingerprint(cfg)
    rt = {"active": True, "kind": kind, "started_at": _now(), "fingerprint": fp}
    try:
        if kind in ("socks5", "http"):
            rt.update({"host": cfg["host"], "port": int(cfg["port"])})
        elif kind == "ssh":
            ssh_bin = shutil.which("ssh")
            if not ssh_bin:
                raise RegionError("找不到 ssh 命令")
            local_port = int(cfg.get("local_port") or DEFAULT_SSH_LOCAL_PORT)
            if _tcp_open("127.0.0.1", local_port, timeout=0.25):
                raise RegionError("本地隧道端口 127.0.0.1:%d 已被占用" % local_port)
            args = [ssh_bin, "-N", "-D", "127.0.0.1:%d" % local_port,
                    "-o", "ExitOnForwardFailure=yes", "-o", "BatchMode=yes",
                    "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
                    "-o", "StrictHostKeyChecking=accept-new"]
            if cfg.get("identity"):
                args += ["-i", str(cfg["identity"])]
            args += ["-p", str(int(cfg.get("ssh_port") or 22)),
                     "%s@%s" % (cfg.get("ssh_user"), cfg.get("ssh_host"))]
            data_dir()
            log_fd = os.open(egress_log_file(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log_fd,
                                        stderr=log_fd, start_new_session=True)
            finally:
                os.close(log_fd)
            deadline = time.time() + 8.0
            opened = False
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                if _tcp_open("127.0.0.1", local_port, timeout=0.25):
                    opened = True
                    break
                time.sleep(0.15)
            if not opened:
                _terminate_pid(proc.pid, group=True, wait=1.5)
                tail = ""
                try:
                    tail = open(egress_log_file(), "r", encoding="utf-8", errors="replace").read()[-300:]
                except OSError:
                    pass
                raise RegionError("SSH SOCKS 隧道启动失败（端口未监听）%s" % (": " + tail.strip() if tail.strip() else ""))
            rt.update({"pid": proc.pid, "local_port": local_port})
        elif kind == "wireguard":
            _require_root_egress("WireGuard 真实出口")
            wg_quick = shutil.which("wg-quick")
            if not wg_quick:
                raise RegionError("找不到 wg-quick 命令")
            p = subprocess.run([wg_quick, "up", str(cfg["config_path"])], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, timeout=30)
            if p.returncode != 0:
                msg = (p.stderr or p.stdout or "").strip()[:300]
                raise RegionError("wg-quick up 失败: %s" % (msg or "退出码 %d" % p.returncode))
            rt.update({"config_path": cfg["config_path"]})
        elif kind == "openvpn":
            _require_root_egress("OpenVPN 真实出口")
            ovpn = shutil.which("openvpn")
            if not ovpn:
                raise RegionError("找不到 openvpn 命令")
            data_dir()
            pidfile = egress_pid_file()
            try:
                if os.path.exists(pidfile):
                    os.remove(pidfile)
            except OSError:
                pass
            args = [ovpn, "--config", str(cfg["config_path"]), "--cd", os.path.dirname(cfg["config_path"]),
                    "--writepid", pidfile, "--log-append", egress_log_file(),
                    "--daemon", "augus-region-egress"]
            p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
            if p.returncode != 0:
                msg = (p.stderr or p.stdout or "").strip()[:300]
                raise RegionError("openvpn 启动失败: %s" % (msg or "退出码 %d" % p.returncode))
            pid = None
            deadline = time.time() + 5.0
            while time.time() < deadline:
                try:
                    pid = int(open(pidfile, "r", encoding="utf-8").read().strip())
                    if _pid_alive(pid):
                        break
                except (OSError, ValueError):
                    pid = None
                time.sleep(0.15)
            if not pid or not _pid_alive(pid):
                raise RegionError("openvpn 已执行但未生成有效 pid 文件")
            rt.update({"pid": pid})

        if cfg.get("killswitch"):
            rt["killswitch"] = _killswitch_apply(cfg, rt)

        if not verify_now:
            raise RegionError("真实出口模式必须通过在线校验后才能启用")
        res = verify_egress(cfg, profile=profile, runtime=rt,
                            timeout=float(os.environ.get("AUGUS_REGION_EGRESS_TIMEOUT") or 8.0))
        if not res.get("ok"):
            raise RegionError("真实出口在线校验失败，已回滚关闭：%s" % (res.get("error") or "出口国家不匹配"))
        rt["verify"] = res
        rt["last_verify_epoch"] = time.time()
        save_egress_runtime(rt)
        _refresh_region_files_if_active()
        return rt
    except Exception as exc:
        # 启动或校验失败：逆序清理已启动的进程/隧道，绝不留下“看似生效”状态。
        # 若清理本身失败（例如 wg-quick down 失败），保留那条失败运行态并标记未通过校验，
        # 以便用户手动执行 `augus-region egress down` 重试，同时 run/browser 仍被失败关闭拦住。
        cleanup_err = ""
        try:
            _stop_runtime_processes(rt)
            if (rt.get("killswitch") or {}).get("active"):
                _killswitch_remove()
        except Exception as ce:  # noqa: BLE001
            cleanup_err = str(ce)
        if cleanup_err:
            rt["verify"] = {"ok": False, "error": "启动失败且清理失败: %s" % exc}
            try:
                save_egress_runtime(rt)
            except Exception:  # noqa: BLE001
                pass
            raise RegionError("%s；清理已启动的真实出口失败：%s（请手动运行 augus-region egress down）" % (exc, cleanup_err))
        _clear_egress_runtime()
        raise


def stop_egress(update_files=True, stop_watchdog=True):
    """停止当前真实出口、移除 Kill-Switch 并清理运行态；WireGuard/OpenVPN 需要 root。"""
    if stop_watchdog:
        try:
            stop_egress_watchdog()
        except Exception:  # noqa: BLE001
            pass
    rt = load_egress_runtime()
    if not rt:
        if update_files:
            _refresh_region_files_if_active()
        return {"stopped": False, "reason": "真实出口未运行"}
    kind = rt.get("kind")
    _stop_runtime_processes(rt)
    if (rt.get("killswitch") or {}).get("active"):
        try:
            _killswitch_remove()
        except Exception:
            # 隧道进程已停但防火墙表移除失败：保留运行态并标记，供手动 down 重试；表仍拦截直连
            rt["tunnel_stopped"] = True
            try:
                save_egress_runtime(rt)
            except Exception:  # noqa: BLE001
                pass
            raise
    _clear_egress_runtime()
    if update_files:
        _refresh_region_files_if_active()
    return {"stopped": True, "kind": kind}


def clear_egress_config():
    rt = load_egress_runtime()
    if rt:
        stop_egress(update_files=False, stop_watchdog=True)
    for path in (egress_config_file(), egress_runtime_file(), egress_pid_file()):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise RegionError("删除真实出口配置失败: %s" % exc)
    _refresh_region_files_if_active()
    return egress_status()


def _egress_endpoint_text(cfg):
    if not cfg or not cfg.get("kind"):
        return ""
    kind = cfg.get("kind")
    if kind in ("socks5", "http"):
        host = cfg.get("host") or ""
        if ":" in host and not host.startswith("["):
            host = "[%s]" % host
        return "%s://%s:%s" % ("socks5" if kind == "socks5" else "http", host, cfg.get("port"))
    if kind == "ssh":
        return "%s@%s:%s（本地 127.0.0.1:%s）" % (
            cfg.get("ssh_user"), cfg.get("ssh_host"), cfg.get("ssh_port"), cfg.get("local_port"))
    return str(cfg.get("config_path") or "")


def _valid_profile_name(name):
    n = str(name or "").strip()
    if not EGRESS_PROFILE_NAME_RE.fullmatch(n):
        raise RegionError("节点档案名无效：需以字母或数字开头，仅含字母/数字/._-，最长 32 位")
    return n


def _egress_profile_path(name):
    return os.path.join(egress_profiles_dir(), _valid_profile_name(name) + ".json")


def save_egress_profile(name):
    """把当前生效的真实出口配置另存为命名档案（含凭据，文件 600，绝不回显密码）。"""
    name = _valid_profile_name(name)
    cfg = load_egress_config()
    if not cfg or not cfg.get("kind"):
        raise RegionError("当前没有可保存的真实出口配置")
    data = {"name": name, "saved_at": _now(), "config": cfg}
    _write_private_json(_egress_profile_path(name), data)
    return {"name": name, "kind": cfg.get("kind"), "expect_country": cfg.get("expect_country", ""),
            "expect_city": cfg.get("expect_city", ""), "endpoint": _egress_endpoint_text(cfg)}


def list_egress_profiles():
    d = egress_profiles_dir()
    try:
        active_cfg = load_egress_config()
    except RegionError:
        active_cfg = {}
    active_fp = _egress_fingerprint(active_cfg) if active_cfg else ""
    out = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        names = []
    for fn in names:
        if not fn.endswith(".json"):
            continue
        path = os.path.join(d, fn)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            cfg = data.get("config") if isinstance(data, dict) else None
            if not isinstance(cfg, dict) or cfg.get("kind") not in EGRESS_KINDS:
                raise ValueError("档案格式无效")
            out.append({
                "name": str(data.get("name") or fn[:-5]),
                "kind": cfg.get("kind", ""),
                "expect_country": str(cfg.get("expect_country") or "").upper(),
                "expect_city": str(cfg.get("expect_city") or ""),
                "endpoint": _egress_endpoint_text(cfg),
                "saved_at": data.get("saved_at") or "",
                "credentials_saved": bool(cfg.get("username") or cfg.get("password")),
                "killswitch": bool(cfg.get("killswitch")),
                "auto_reconnect": bool(cfg.get("auto_reconnect")),
                "active": bool(active_fp and _egress_fingerprint(cfg) == active_fp),
            })
        except Exception as exc:  # noqa: BLE001
            out.append({"name": fn[:-5], "error": str(exc), "active": False})
    return out


def use_egress_profile(name, start=False):
    """载入命名档案为当前真实出口配置，返回配置；可选立即启动校验。"""
    name = _valid_profile_name(name)
    path = _egress_profile_path(name)
    if not os.path.isfile(path):
        raise RegionError("节点档案不存在: %s" % name)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        cfg = data.get("config")
        if not isinstance(cfg, dict) or cfg.get("kind") not in EGRESS_KINDS or not cfg.get("enabled", True):
            raise ValueError("档案不是有效的真实出口配置")
        cfg = copy.deepcopy(cfg)
    except Exception as exc:  # noqa: BLE001
        raise RegionError("读取节点档案失败: %s" % exc)
    if load_egress_runtime():
        stop_egress(update_files=False, stop_watchdog=False)
    save_egress_config(cfg)
    _refresh_region_files_if_active()
    if start:
        start_egress(config=cfg)
    return cfg


def delete_egress_profile(name):
    name = _valid_profile_name(name)
    path = _egress_profile_path(name)
    if not os.path.exists(path):
        raise RegionError("节点档案不存在: %s" % name)
    try:
        os.remove(path)
    except OSError as exc:
        raise RegionError("删除节点档案失败: %s" % exc)
    return True


# ---------------------------------------------------------------------------
# 断线守护（自动重连 + 周期复验；显式开启）
# ---------------------------------------------------------------------------
def _read_pid_file(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def egress_watchdog_status():
    pid = _read_pid_file(egress_watch_pid_file())
    running = bool(pid and _pid_alive(pid))
    try:
        cfg = load_egress_config()
    except RegionError:
        cfg = {}
    return {
        "running": running, "pid": pid if running else None,
        "auto_reconnect": bool(cfg.get("auto_reconnect")),
        "pid_file": egress_watch_pid_file(), "log_file": egress_watch_log_file(),
        "interval": int(cfg.get("watch_interval") or 20),
        "verify_interval": int(cfg.get("watch_verify_interval") or 120),
    }


def stop_egress_watchdog(disable_config=True):
    """停止断线守护进程；默认同时清除配置中的 auto_reconnect 标记。"""
    pid = _read_pid_file(egress_watch_pid_file())
    stopped = False
    if pid and _pid_alive(pid):
        _terminate_pid(pid, group=True, wait=1.0)
        stopped = True
    try:
        if os.path.exists(egress_watch_pid_file()):
            os.remove(egress_watch_pid_file())
    except OSError:
        pass
    if disable_config:
        try:
            cfg = load_egress_config()
            if cfg and cfg.get("auto_reconnect"):
                cfg["auto_reconnect"] = False
                save_egress_config(cfg)
        except Exception:  # noqa: BLE001
            pass
    return stopped


def egress_watch_tick(verify_interval=None):
    """断线守护单次检查：健康则按间隔复验；不健康则自动重连；复验失败则失败关闭并等下次重连。"""
    try:
        cfg = load_egress_config()
    except RegionError as exc:
        return {"ok": False, "action": "config_error", "error": str(exc)}
    if not cfg or not cfg.get("kind") or not cfg.get("enabled", True):
        return {"ok": False, "action": "disabled"}
    rt = load_egress_runtime()
    if rt.get("active") and _runtime_healthy(cfg, rt):
        interval = float(verify_interval if verify_interval is not None
                         else cfg.get("watch_verify_interval") or 120)
        last = float(rt.get("last_verify_epoch") or 0)
        if interval > 0 and (time.time() - last) >= interval:
            res = recheck_egress(stop_on_fail=True)
            if res.get("ok"):
                return {"ok": True, "action": "verified", "ip": res.get("ip"),
                        "country": res.get("country")}
            return {"ok": False, "action": "stopped_verify_fail",
                    "error": res.get("error") or res.get("stop_reason") or "复验失败"}
        return {"ok": True, "action": "ok"}
    if rt:
        try:
            stop_egress(update_files=False, stop_watchdog=False)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "action": "cleanup_failed", "error": str(exc)}
    try:
        new_rt = start_egress(config=cfg)
        lv = new_rt.get("verify") or {}
        return {"ok": True, "action": "restarted", "ip": lv.get("ip"), "country": lv.get("country")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "action": "restart_failed", "error": str(exc)[:400]}


def watchdog_run(interval=20, once=False, verify_interval=None):
    """断线守护主循环（由 augus-region-egressd 调用）。"""
    own_pid = False
    if not once:
        _write_private_text(egress_watch_pid_file(), str(os.getpid()))
        own_pid = True
    fails = 0
    try:
        while True:
            try:
                cfg = load_egress_config()
            except RegionError as exc:
                res = {"ok": False, "action": "config_error", "error": str(exc)}
                cfg = {}
            else:
                if not once and not cfg.get("auto_reconnect"):
                    break
                res = egress_watch_tick(verify_interval=verify_interval)
            print(json.dumps({"at": _now(), **res}, ensure_ascii=False), flush=True)
            if once:
                return 0 if res.get("ok") else 1
            if res.get("ok"):
                fails = 0
                delay = float(interval)
            else:
                fails += 1
                delay = min(float(interval) * (2 ** min(fails, 3)), 300.0)
            time.sleep(max(1.0, delay))
    finally:
        if own_pid:
            try:
                if _read_pid_file(egress_watch_pid_file()) == os.getpid():
                    os.remove(egress_watch_pid_file())
            except OSError:
                pass
    return 0


def start_egress_watchdog(interval=20):
    """显式启动断线守护后台进程，并在配置中记录 auto_reconnect=true。"""
    try:
        interval = int(interval)
    except (TypeError, ValueError):
        raise RegionError("守护间隔必须是整数秒")
    if interval < 5 or interval > 3600:
        raise RegionError("守护间隔需在 5-3600 秒之间")
    cfg = load_egress_config()
    if not cfg or not cfg.get("kind") or not cfg.get("enabled", True):
        raise RegionError("尚未配置可用的真实出口，无法启动断线守护")
    st = egress_watchdog_status()
    if st.get("running"):
        return st
    daemon = os.environ.get("AUGUS_REGION_EGRESSD") or shutil.which("augus-region-egressd")
    if not daemon or not os.path.isfile(daemon):
        raise RegionError("找不到 augus-region-egressd 守护脚本")
    cfg["auto_reconnect"] = True
    cfg["watch_interval"] = int(interval)
    save_egress_config(cfg)
    data_dir()
    log_fd = os.open(egress_watch_log_file(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        proc = subprocess.Popen([daemon, "--interval", str(interval)], stdin=subprocess.DEVNULL,
                                stdout=log_fd, stderr=log_fd, start_new_session=True,
                                env=os.environ.copy())
    finally:
        os.close(log_fd)
    time.sleep(0.2)
    if proc.poll() is not None:
        tail = ""
        try:
            tail = open(egress_watch_log_file(), "r", encoding="utf-8", errors="replace").read()[-300:]
        except OSError:
            pass
        raise RegionError("断线守护启动后立即退出%s" % (": " + tail.strip() if tail.strip() else ""))
    if not _pid_alive(_read_pid_file(egress_watch_pid_file())):
        _write_private_text(egress_watch_pid_file(), str(proc.pid))
    return egress_watchdog_status()


def egress_status(catalog=None):
    """返回脱敏后的真实出口状态（绝不返回密码）。"""
    out = {
        "configured": False, "enabled": False, "active": False, "healthy": False,
        "kind": "", "expect_country": "", "expect_city": "", "endpoint": "", "scope": "",
        "credentials_saved": False, "last_verify": None, "verified": False, "stale": False,
        "killswitch": False, "killswitch_active": False, "auto_reconnect": False,
        "watchdog": egress_watchdog_status(),
        "config_file": egress_config_file(), "runtime_file": egress_runtime_file(),
        "note": "未配置真实出口；当前仅本机环境模拟，不改变公网出口 IP。",
    }
    try:
        cfg = load_egress_config()
    except RegionError as exc:
        out["error"] = str(exc)
        out["note"] = "真实出口配置损坏，已按失败关闭处理：拒绝经配置的代理/隧道启动程序。"
        return out
    if not (cfg and cfg.get("kind")):
        return out
    kind = cfg.get("kind")
    out.update({
        "configured": True, "enabled": bool(cfg.get("enabled", True)), "kind": kind,
        "expect_country": str(cfg.get("expect_country") or "").upper(),
        "expect_city": str(cfg.get("expect_city") or ""),
        "expect_city_en": str(cfg.get("expect_city_en") or ""),
        "endpoint": _egress_endpoint_text(cfg),
        "credentials_saved": bool(cfg.get("username") or cfg.get("password")),
        "killswitch": bool(cfg.get("killswitch")),
        "auto_reconnect": bool(cfg.get("auto_reconnect")),
        "scope": ("system-tunnel" if kind in ("wireguard", "openvpn") else "per-app-proxy"),
    })
    rt = load_egress_runtime()
    healthy = _runtime_healthy(cfg, rt) if cfg.get("enabled", True) else False
    out["active"] = bool(healthy)
    out["healthy"] = bool(healthy)
    if rt and not healthy:
        out["stale"] = True
    if healthy:
        out["last_verify"] = rt.get("verify")
        out["verified"] = bool((rt.get("verify") or {}).get("ok"))
        out["started_at"] = rt.get("started_at")
        out["killswitch_active"] = bool((rt.get("killswitch") or {}).get("active"))
        if kind == "ssh":
            out["local_proxy"] = "socks5h://127.0.0.1:%s" % rt.get("local_port")
        if kind in ("wireguard", "openvpn"):
            out["note"] = ("真实出口隧道运行中（系统级）；所有公网流量应走隧道，"
                           "请用 augus-region egress verify 确认出口 IP 归属。")
            if out["killswitch_active"]:
                out["note"] += " Kill-Switch 已启用（nftables 默认拒绝非隧道出站）。"
            elif cfg.get("killswitch"):
                out["note"] += " Kill-Switch 配置尚未生效，请重启真实出口。"
        else:
            out["note"] = ("真实出口运行中（仅对 augus-region run / 模拟 Firefox 等使用代理设置的程序生效，"
                           "其他程序仍直连，不是全局 VPN）。")
        if not out["verified"]:
            out["note"] = "真实出口进程在运行，但最近一次在线校验未通过；run/browser 已按失败关闭拒绝启动，请重新校验。"
    elif cfg.get("enabled", True):
        if out["stale"]:
            out["note"] = "已配置真实出口但运行进程/隧道已退出；请重新运行 augus-region egress up；期间 run/browser 会拒绝直连。"
        else:
            out["note"] = "已配置真实出口但未启动；运行 augus-region egress up 并通过在线校验后才生效。"
    return out


def diagnose_egress(probe=True):
    """节点体检：在线校验出口，并给出防泄漏分级、警告与改进建议（只读，不停隧道）。"""
    eg = egress_status()
    warnings = []
    tips = []
    if not eg.get("configured"):
        warnings.append("尚未配置真实出口：默认只模拟本机地区环境，不改变公网出口 IP。")
        tips.append("在「区域模拟 → 配置节点」或用 augus-region egress set 配置合法外部节点（SOCKS5/HTTP/SSH/WireGuard/OpenVPN）。")
        return {"ok": False, "configured": False, "grade": "—", "grade_label": "未配置",
                "egress": eg, "verify": None, "warnings": warnings, "recommendations": tips,
                "checked_at": _now()}
    try:
        cfg = load_egress_config()
    except RegionError as exc:
        return {"ok": False, "configured": True, "grade": "D", "grade_label": "配置损坏",
                "egress": eg, "verify": None, "warnings": [str(exc)], "recommendations": [],
                "checked_at": _now()}
    kind = cfg.get("kind")
    scope = eg.get("scope")
    if probe:
        vres = verify_egress(cfg)
    else:
        vres = eg.get("last_verify") or {}
    ok = bool(vres.get("ok"))
    if not eg.get("active"):
        warnings.append("真实出口尚未启动或进程已退出；请先启动并通过校验。")
    if not ok:
        warnings.append("在线校验未通过：%s" % (vres.get("error") or "未知错误"))
    city_check = bool(str(cfg.get("expect_city") or "").strip() or str(cfg.get("expect_city_en") or "").strip())
    ks = bool(cfg.get("killswitch"))
    ks_active = bool(eg.get("killswitch_active"))
    if scope == "per-app-proxy":
        warnings.append("按应用代理（非全局 VPN）：仅 augus-region run 与模拟 Firefox 等遵循代理设置的程序生效，其他应用仍可能直连原 IP。")
        warnings.append("无系统级防火墙隔离：DNS、WebRTC、QUIC/UDP 443 可能绕过代理；Firefox 模拟配置已关闭 WebRTC/DNS 预取，但不覆盖系统其他应用。")
        tips.append("需要全系统可控出口时改用 WireGuard / OpenVPN 系统级隧道并开启 Kill-Switch。")
    else:
        if ks and ks_active:
            tips.append("系统级 Kill-Switch 已启用：nftables 仅放行隧道接口、节点端点与必要 DHCP，其他出站默认拒绝。")
        elif ks:
            warnings.append("Kill-Switch 已配置但当前未激活；重启隧道后才会安装防火墙规则。")
        else:
            warnings.append("未启用系统级 Kill-Switch：隧道运行中断开可能回退物理网卡导致原 IP 泄漏。")
        warnings.append("当前未自动检测 DNS 泄漏与 IPv6 独立出口：请确认节点配置已下发 DNS，并在节点侧接管 IPv6。")
        if not ks:
            tips.append("在 egress set 时加 --killswitch（或在节点配置窗口勾选）并重新启动隧道。")
    if not city_check:
        warnings.append("未设置城市级校验：当前只验证国家，不保证出口节点位于所选城市。")
        tips.append("如需城市级约束，在配置时填写目标城市（--city / GUI 城市栏）；校验接口未返回城市时会按失败关闭拒绝。")
    if ok and vres.get("latency_ms") is not None and int(vres["latency_ms"]) > 1500:
        warnings.append("在线校验延迟较高（%s ms），节点线路可能较慢。" % vres["latency_ms"])
    warnings.append("网站仍可能按 IP 信誉、账号地区、支付方式、Cookie 与浏览器指纹判定；真实出口不等于解锁所有受限服务。")
    if ok and scope == "system-tunnel" and ks_active:
        grade, label = "A", "系统级隧道 + Kill-Switch"
    elif ok and scope == "system-tunnel":
        grade, label = "B+", "系统级隧道（无 Kill-Switch）"
    elif ok:
        grade, label = "B", "按应用代理（非全局 VPN）"
    else:
        grade, label = "D", "未通过校验/不可用"
    return {
        "ok": ok, "configured": True, "grade": grade, "grade_label": label,
        "scope": scope, "kind": kind, "killswitch": ks, "killswitch_active": ks_active,
        "city_check": city_check, "egress": eg, "verify": vres,
        "warnings": warnings, "recommendations": tips, "checked_at": _now(),
    }


def verify(profile=None, online=False):
    """检查模拟环境是否真正落地到本机文件/服务，并可对照/校验真实出口 IP。"""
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
    # real egress mode (only when configured; otherwise legacy local-only behavior)
    eg = egress_status()
    eg_required = bool(eg.get("configured") and eg.get("enabled", True))
    if eg.get("configured"):
        if eg.get("error"):
            add("real_egress", False, "真实出口配置损坏: %s" % eg["error"])
        elif eg_required:
            if not eg.get("active"):
                add("real_egress", False, "已配置 %s 真实出口但未运行/进程已退出：%s" % (
                    eg.get("kind"), eg.get("note")))
            else:
                lv = eg.get("last_verify") or {}
                expected = str(prof.get("region_code") or "").upper()
                ok = bool(lv.get("ok") and lv.get("ip") and lv.get("public_ip", True)
                          and _country_ok(lv.get("country"), expected)
                          and str(lv.get("expected_country") or "").upper() == expected)
                detail = "出口 %s · 归属 %s · 目标 %s · IP %s" % (
                    eg.get("kind"), lv.get("country", "-"), expected, lv.get("ip", "-"))
                if not ok:
                    detail += "；校验未通过/已过期，请运行 augus-region egress verify"
                add("real_egress", ok, detail)
    result = {
        "ok": all(c["ok"] for c in checks if c["name"] != "system_timezone"),
        "enabled": True,
        "checks": checks,
        "profile": {"region": prof["region_name"], "city": prof["city_name"],
                    "timezone": prof["timezone"], "simulated_ip": prof["simulated_ip"]},
        "egress": eg,
        "honesty": ("真实出口模式已启用：网站看到的是出口节点 IP；仍受节点信誉、账号地区、支付方式与浏览器指纹影响。"
                    if eg.get("active") else "未启用真实出口：仅本机环境模拟，不会改变公网出口 IP。"),
    }
    if online:
        if eg.get("active"):
            try:
                fresh = recheck_egress(stop_on_fail=True)
                eg_after = egress_status()
                result["egress"] = eg_after
                extra_city = (" · 城市 %s" % fresh["city"]) if fresh.get("city") else ""
                result["online"] = {
                    "ok": bool(fresh.get("ok")), "real_ip": fresh.get("ip"),
                    "source": fresh.get("source"), "country": fresh.get("country"),
                    "city": fresh.get("city", ""),
                    "expected_country": fresh.get("expected_country"), "via": eg.get("kind"),
                    "egress": True, "same_as_simulated": bool(fresh.get("ip") and fresh.get("ip") == prof.get("simulated_ip")),
                    "stopped_on_fail": bool(fresh.get("stopped_on_fail")),
                    "verdict": (("出口 IP %s 归属 %s%s，与目标 %s 一致（经 %s 真实出口）" % (
                        fresh.get("ip"), fresh.get("country"), extra_city, fresh.get("expected_country"), eg.get("kind")))
                        if fresh.get("ok") else "真实出口校验未通过：%s" % (fresh.get("error") or "未知错误")),
                    "error": fresh.get("error") or "",
                }
                for c in checks:
                    if c["name"] == "real_egress":
                        c["ok"] = bool(fresh.get("ok"))
                        if fresh.get("ok"):
                            c["detail"] = "最新在线校验通过：出口 %s · 归属 %s%s · IP %s" % (
                                eg.get("kind"), fresh.get("country"), extra_city, fresh.get("ip"))
                        else:
                            c["detail"] += "；最新在线校验失败：%s" % (fresh.get("error") or "未知错误")
                            if fresh.get("stopped_on_fail"):
                                c["detail"] += "；已自动停止真实出口"
                result["ok"] = all(c["ok"] for c in checks if c["name"] != "system_timezone")
                if fresh.get("ok"):
                    result["honesty"] = ("真实出口模式已启用：网站看到出口节点 IP；仍受节点信誉、账号地区、"
                                         "支付方式与浏览器指纹影响。")
                else:
                    result["honesty"] = "真实出口在线校验未通过；已按失败关闭处理，run/browser 会拒绝直连。"
            except Exception as exc:  # noqa: BLE001
                result["online"] = {"ok": False, "error": str(exc), "egress": True}
        else:
            ip, src = real_egress_ip()
            if ip:
                result["online"] = {"ok": True, "real_ip": ip, "source": src,
                                    "same_as_simulated": ip == prof.get("simulated_ip"),
                                    "verdict": ("真实出口 IP 与模拟文档地址不同：这是预期结果，"
                                                "未启用真实出口时不会代理或改写你的网络流量。")}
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
    eg = st.get("egress") or {}
    if eg.get("configured"):
        if eg.get("active"):
            lv = eg.get("last_verify") or {}
            lines += [
                "真实出口    ● 运行中 · %s · 目标 %s · 出口 IP %s（%s）" % (
                    eg.get("kind"), eg.get("expect_country") or "-", lv.get("ip") or "-", lv.get("country") or "-"),
                "出口说明    %s" % eg.get("note"),
            ]
        else:
            lines.append("真实出口    ○ 已配置 %s · 目标 %s · 未运行（%s）" % (
                eg.get("kind"), eg.get("expect_country") or "-", eg.get("note")))
    else:
        lines.append("真实出口    未配置（当前仅本机环境模拟，不改变公网出口 IP）")
    lines += ["边界        %s" % st["note"]]
    return "\n".join(lines)
