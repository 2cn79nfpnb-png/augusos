#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Augus OS 27 January —— Augus 语令（中文自然语言系统指令 + 预览动作卡 + 撤销栈，V1.0.0 原型）。

能力范围：
  · 本地规则解析，不依赖任何 API/网络；
  · 先预览，再确认执行（confirm plan）；每个动作保存执行前快照，可撤销；
  · 支持：主题、五模式、系统级帧生成、区域模拟、Frost 冰封/解冻、Shift 异构负载、打开系统应用；
  · 多动作可写成「打开深色模式，然后开启帧生成」。
边界：非任意自然语言理解；未匹配到内置动作会明确拒绝并给出示例，不会假装执行。
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import time

VERSION = "V1.0.0"
STATE_DIR = os.environ.get("AUGUS_LINGO_STATE") or os.path.expanduser("~/.config/augusos/lingo")

PALETTE = {
    "theme.set": "🎨", "mode.set": "⚙️", "framegen.set": "🎞️", "region.use": "🌍",
    "frost.freeze": "❄️", "frost.thaw": "🔥", "shift.run": "⚡", "shift.bench": "🧪",
    "breathe.request": "🧬", "app.launch": "🚀",
    "egress.up": "🌐", "egress.down": "🔌", "egress.status": "📡", "egress.verify": "✅",
    "egress.doctor": "🩺", "egress.watchdog": "🛡️",
    "remote.start": "📱", "remote.stop": "📱", "remote.control": "👁",
}

APP_ALIASES = [
    (("设置中心", "系统设置", "设置"), "augus-settings", "Augus 设置"),
    (("设置向导", "首次设置", "初始化"), "augus-setup", "设置向导"),
    (("应用库", "应用中心", "启动台", "hub"), "augus-hub", "应用库"),
    (("欢迎中心", "欢迎"), "augusos-welcome", "欢迎中心"),
    (("聚焦搜索", "spotlight", "搜索"), "augus-spotlight", "Spotlight 聚焦搜索"),
    (("快捷指令",), "augus-shortcuts-gui", "快捷指令"),
    (("快速使用", "快捷键"), "augus-quickuse-gui", "AUGUS 快速使用"),
    (("区域模拟", "地区模拟"), "augus-region-gui", "区域模拟"),
    (("冰封窗口", "冰封", "frost"), "augus-frost-gui", "Augus Frost"),
    (("异构调度", "shift", "任务调度"), "augus-shift-gui", "Augus Shift"),
    (("语令", "lingo"), "augus-lingo-gui", "Augus 语令"),
    (("呼吸引擎", "呼吸", "breathe", "自适应"), "augus-breathe-gui", "Augus Breathe 呼吸引擎"),
    (("远程桌面", "远程控制", "remotedesk", "remote desk"), "augus-remote-gui", "Augus RemoteDesk 远程桌面"),
    (("自动更新", "驱动更新", "autoupdate", "updater"), "augus-autoupdate-gui", "Augus 自动更新"),
    (("灵动岛", "island"), "augus-island", "灵动岛"),
    (("终端", "terminal"), "xfce4-terminal", "终端"),
    (("文件管理器", "文件", "thunar"), "thunar", "文件管理器"),
    (("浏览器", "firefox", "网页"), "firefox", "Firefox 浏览器"),
    (("编辑器", "文本编辑器", "mousepad"), "mousepad", "文本编辑器"),
    (("计算器", "calculator"), "gnome-calculator", "计算器"),
]

MODE_LABELS = {"work": "💼 工作模式（Work）", "game": "🎮 游戏模式（Game）", "studio": "🎬 工作站模式（Studio）",
               "root": "🔓 开发者模式（Root）", "server": "🖥️ 服务器模式（Server，纯命令行）"}
MODE_ALIASES = [
    (("长时间工作模式", "工作模式", "办公模式", "省电模式", "work模式", "work"), "work"),
    (("游戏模式", "game模式", "game", "gaming"), "game"),
    (("工作站模式", "studio模式", "studio"), "studio"),
    (("开发者模式", "root模式", "root", "编码模式", "极客模式"), "root"),
    (("服务器模式", "纯命令行模式", "命令行模式", "server模式", "server"), "server"),
]
THEME_LABELS = {"light": "浅色", "dark": "深色", "night": "夜间", "auto": "自动"}


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _state_dir():
    try:
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    except OSError:
        pass
    return STATE_DIR


def _write_json(path, obj):
    tmp = path + ".tmp.%d" % os.getpid()
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError:
        pass
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def _bin(name, env_var=None):
    """解析外部命令：环境变量 > PATH > /usr/local/bin > 脚本同目录。"""
    if env_var and os.environ.get(env_var):
        return os.environ[env_var]
    p = shutil.which(name)
    if p:
        return p
    cand = os.path.join("/usr/local/bin", name)
    if os.path.exists(cand):
        return cand
    sibling = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))), "bin", name)
    return sibling if os.path.exists(sibling) else name


def _run(argv, timeout=90):
    try:
        r = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", "找不到命令：%s" % argv[0]
    except subprocess.TimeoutExpired:
        return 124, "", "命令执行超时"
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


# ------------------------------ 区域目录 ------------------------------
_REGION_CACHE = None


def _load_regions():
    global _REGION_CACHE
    if _REGION_CACHE is not None:
        return _REGION_CACHE
    paths = []
    if os.environ.get("AUGUS_REGION_CATALOG"):
        paths.append(os.environ["AUGUS_REGION_CATALOG"])
    paths.append("/etc/augusos/region/regions.json")
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))))
    paths.append(os.path.join(base, "etc", "augusos", "region", "regions.json"))
    for p in paths:
        d = _read_json(p)
        if isinstance(d, dict) and isinstance(d.get("regions"), list):
            _REGION_CACHE = d["regions"]
            return _REGION_CACHE
    _REGION_CACHE = []
    return _REGION_CACHE


def _region_aliases(reg):
    aliases = {reg.get("name", ""), reg.get("name_en", ""), reg.get("id", ""), reg.get("code", "")}
    n = reg.get("name", "")
    for prefix in ("中国",):
        if n.startswith(prefix) and len(n) > 2:
            aliases.add(n[len(prefix):])
    extra = {"中国香港": {"香港"}, "中国台湾": {"台湾"}, "中国澳门": {"澳门"}, "美国": {"美帝", "漂亮国"},
             "英国": {"大不列颠", "英格兰"}, "澳大利亚": {"澳洲"}, "韩国": {"南韩"}, "新加坡": {"狮城"}}
    aliases |= extra.get(n, set())
    return {a.lower() for a in aliases if a}


def _match_region(text):
    low = text.lower()
    best = None
    for reg in _load_regions():
        for a in _region_aliases(reg):
            if a and a in low:
                if best is None or len(a) > best[1]:
                    best = (reg, len(a), a)
    return best[0] if best else None


def _match_city(reg, text):
    cities = reg.get("cities") or []
    best = None
    for c in cities:
        names = {c.get("name", ""), c.get("name_en", ""), c.get("id", "")}
        for a in names:
            if a and a.lower() in text.lower():
                if best is None or len(a) > best[1]:
                    best = (c, len(a))
    if best:
        return best[0]
    return cities[0] if cities else None


# ------------------------------ 解析 ------------------------------
def _norm(text):
    t = str(text or "").strip()
    t = t.replace("，", ",").replace("。", "。").replace("；", ";")
    t = re.sub(r"^(?:请|麻烦|帮我|能不能|可以|我想|我要|那就|先|再|然后)\s*", "", t)
    t = re.sub(r"^(?:请|麻烦|帮我|能不能|可以|我想|我要|那就|先|再|然后)\s*", "", t)
    t = re.sub(r"(?:吧|一下|好吗|谢谢|谢谢你|呀|啊|呢)\s*[!！。.]?$", "", t)
    return t.strip(" \t\r\n,;。.!！")


def _action(kind, **kw):
    d = {"kind": kind, "icon": PALETTE.get(kind, "✨"), "undoable": False}
    d.update(kw)
    return d


def _parse_theme(raw, t):
    low = t.lower()
    mode = None
    if re.search(r"浅色|亮色|白天|日间|light", low):
        mode = "light"
    elif re.search(r"深色|暗色|暗黑|黑色|dark", low):
        mode = "dark"
    elif re.search(r"夜间|夜晚|night", low):
        mode = "night"
    elif re.search(r"自动|auto", low):
        mode = "auto"
    if not mode:
        return None
    has_theme_word = bool(re.search(r"主题|外观|配色|壁纸|模式", t))
    if mode == "auto" and not has_theme_word and not re.fullmatch(
            r"(?:打开|开启|启用|切换|切到|切换到|换为|换成|改为|改成|调成|调为|设为|设成)?(?:一下)?(?:自动|auto)", t):
        # 「打开自动更新」等是应用启动句，不应被「自动」主题抢走；主题句需带「主题/外观…」或就是单独的自动
        return None
    has_verb = bool(re.search(r"切换|切到|切为|换成|换为|改为|改成|调成|调为|设为|设成|变成|变为|开启|打开|启用|关闭|关掉|取消|退出|用|换|改|调|切|设", t))
    off = bool(re.search(r"关闭|关掉|取消|退出|停用|禁用", t))
    if off:
        if mode in ("dark", "night"):
            return _action("theme.set", mode="light", raw=raw, target_label=THEME_LABELS["light"],
                           title="🎨 关闭深色/夜间主题，切换为浅色", detail="关闭深色类主题时切到浅色主题，便于看清内容。")
        if mode == "light":
            return _action("theme.set", mode="dark", raw=raw, target_label=THEME_LABELS["dark"],
                           title="🎨 关闭浅色主题，切换为深色", detail="将主题切换为深色。")
    if not (has_theme_word or has_verb or re.fullmatch(r"(?:浅色|亮色|深色|暗色|夜间|自动)", t)):
        return None
    if not (has_verb or has_theme_word or raw.strip() in ("浅色", "深色", "夜间", "自动")):
        return None
    return _action("theme.set", mode=mode, raw=raw, target_label=THEME_LABELS.get(mode, mode),
                   title="🎨 切换主题 → %s" % THEME_LABELS.get(mode, mode),
                   detail="调用 augus theme %s%s" % (mode, "（auto 会按时间自动切换晨/昼/暮/夜）" if mode == "auto" else ""))


def _parse_mode(raw, t):
    low = t.lower()
    low = low.replace(" ", "")
    for aliases, mode in MODE_ALIASES:
        for a in aliases:
            al = a.lower().replace(" ", "")
            if al in low:
                # 避免把“打开游戏模式设置”等误判？仍是一个可预览动作，可接受。
                has_verb = bool(re.search(r"切换|切到|切为|进入|开启|打开|退出|关闭|改成|改为|换成|换为|设为|设成|启用|停用|用|切|换|改|开|关", t))
                if not has_verb and not re.search(r"模式", a):
                    continue
                off = bool(re.search(r"退出|关闭|关掉|取消|停用|禁用", t))
                if off:
                    if mode == "work":
                        return None
                    return _action("mode.set", mode="work", raw=raw, off_from=mode,
                                   title="⚙️ 退出%s，回到工作模式" % MODE_LABELS[mode],
                                   detail="退出 %s 会还原模式快照并回到省电的 Work 工作模式。" % mode)
                return _action("mode.set", mode=mode, raw=raw,
                               title="⚙️ 切换系统模式 → %s" % MODE_LABELS[mode],
                               detail="调用 augus mode %s；需要管理员权限时可能提示授权（sudo）。" % mode)
    if re.search(r"退出.{0,6}模式|关闭.{0,6}模式|退出root|退出\s*root|恢复默认模式|切回默认模式", low):
        return _action("mode.set", mode="work", raw=raw,
                       title="⚙️ 退出当前特殊模式，回到工作模式", detail="调用 augus mode work。")
    return None


def _parse_framegen(raw, t):
    if not re.search(r"帧生成|补帧|插帧|framegen|frame\s*gen", t, re.I):
        return None
    if re.search(r"关闭|关掉|停用|禁用|取消|停止|关一下|别开", t):
        act, label, title = "off", "关闭", "🎞️ 关闭系统级帧生成"
    elif re.search(r"开启|打开|启用|启动|开一下|打开一下|开", t):
        act, label, title = "on", "开启", "🎞️ 开启系统级帧生成"
    elif re.search(r"切换|开关|toggle|状态|看看|查", t):
        act, label, title = "toggle", "切换", "🎞️ 查看/切换系统级帧生成开关"
    else:
        act, label, title = "toggle", "切换", "🎞️ 切换系统级帧生成"
    return _action("framegen.set", action=act, raw=raw, title=title,
                   detail="调用 augus framegen %s；通过灵动岛或快捷指令也可开关。" % act)


def _parse_egress(raw, t):
    """真实出口语令：启动/断开/状态/校验/节点体检/断线守护开关。"""
    if not re.search(r"真实出口|出口节点|节点体检|出口体检|出口校验|断线守护|egress", t, re.I):
        return None
    if "断线守护" in t:
        if re.search(r"关闭|关掉|停用|停止|关一下|关|别|off", t, re.I):
            return _action("egress.watchdog", action="off", raw=raw,
                           title="🛡️ 关闭真实出口断线守护",
                           detail="调用 augus-region egress watchdog off；当前真实出口保持运行，自动重连关闭。")
        if re.search(r"状态|看看|查看|是否|开着|开了", t) and not re.search(r"开启|打开|启动|启用|打开一下|开", t):
            return _action("egress.watchdog", action="status", raw=raw,
                           title="🛡️ 查看断线守护状态", detail="调用 augus-region egress watchdog status --json。")
        return _action("egress.watchdog", action="on", raw=raw,
                       title="🛡️ 开启真实出口断线守护",
                       detail="调用 augus-region egress watchdog on；后台每 20 秒检查，掉线自动重连并按间隔复验，复验失败自动停机。")
    if re.search(r"体检|诊断", t):
        return _action("egress.doctor", raw=raw,
                       title="🩺 真实出口节点体检",
                       detail="调用 augus-region egress doctor；在线校验出口 IP/国家/城市，并按系统级隧道、Kill-Switch、代理泄漏面分级（只读，不停隧道）。")
    if re.search(r"校验|验证|复验|check|verify", t, re.I):
        return _action("egress.verify", raw=raw,
                       title="✅ 复验真实出口 IP 归属",
                       detail="调用 augus-region egress verify；在线校验出口 IP/国家/城市，失败会自动停止真实出口（失败关闭）。")
    if re.search(r"断开|关闭|停用|停止|关掉|下线|\bdown\b", t, re.I):
        return _action("egress.down", raw=raw,
                       title="🔌 断开真实出口",
                       detail="调用 augus-region egress down；停止隧道、移除 Kill-Switch 并关闭断线守护。断开后 run/browser 会失败关闭拒绝直连，直到重新启动。")
    if re.search(r"开启|打开|启动|连接|启用|上线|\bup\b|连上", t, re.I):
        return _action("egress.up", raw=raw,
                       title="🌐 启动真实出口并在线校验",
                       detail="调用 augus-region egress up；需要已配置合法外部节点，在线校验出口 IP/国家/城市失败会自动回滚关闭。")
    if re.search(r"状态|查看|看看|怎么样|如何|看看|多少", t):
        return _action("egress.status", raw=raw,
                       title="📡 查看真实出口状态",
                       detail="调用 augus-region egress status --json，显示节点类型、目标国家/城市、Kill-Switch 与断线守护状态。")
    return None


def _parse_region(raw, t):
    reg = _match_region(t)
    if not reg:
        return None
    # 避免“打开区域模拟/设置”这种应用启动句
    if reg.get("id") in ("overseas",) and not re.search(r"地区|区域|位置|ip", t, re.I):
        return None
    if not re.search(r"地区|区域|地区模拟|区域模拟|位置|定位|\bip\b|模拟|切换|切到|改成|改为|换成|选", t, re.I):
        return None
    # “打开区域模拟” 没有具体地区时 reg 匹配不到；有具体地区才算区域动作
    if reg.get("id") == "cn-mainland":
        return {"error": "「中国大陆」是基础地区标记，不能作为模拟目标。区域模拟仅能在基础地区设为非中国大陆时，模拟其他地区/城市。"}
    cities = reg.get("cities") or []
    if not cities:
        return {"error": "地区「%s」没有可选城市，无法启用模拟。" % reg.get("name")}
    city = _match_city(reg, t)
    return _action("region.use", region_id=reg["id"], region_name=reg["name"], city_id=city["id"],
                   city_name=city["name"], raw=raw,
                   title="🌍 启用区域模拟 → %s · %s" % (reg["name"], city["name"]),
                   detail="调用 augus-region use %s %s。注意：这是软件级地区环境模拟，模拟 IP 为 RFC 5737 文档占位地址，不会改变真实公网出口 IP。仅当基础地区不是中国大陆时可用。" % (reg["id"], city["id"]))


def _clean_target(x):
    s = str(x or "").strip(" 「」\"'“”")
    s = re.sub(r"^(?:窗口|应用|程序|进程|一下|掉|这个|那个)\s*", "", s)
    s = re.sub(r"\s*(?:窗口|应用|程序|进程|掉|一下)$", "", s).strip()
    return s


def _parse_frost(raw, t):
    m = re.search(r"(?:解冻|解封)\s*(?:一下)?\s*(.+)$", t)
    if m:
        target = _clean_target(m.group(1))
        if not target:
            return {"error": "请告诉我要解冻哪个窗口/进程，例如「解冻微信」。"}
        return _action("frost.thaw", target=target, raw=raw, title="🔥 解冻 → %s" % target,
                       detail="调用 augus-frost thaw %s；恢复进程运行并重新映射窗口（不可撤销，可重新冻结）。" % target)
    m = re.search(r"^(.+?)(?:窗口|应用|程序|进程)?\s*(?:冻结|冰封|冻住)(?:一下|掉|起来)?$", t)
    if not m:
        m = re.search(r"^(?:冻结|冰封|冻住)(?:一下)?\s*(?:窗口|应用|程序|进程)?\s*(.+)$", t)
    if m:
        target = _clean_target(m.group(1))
        target = re.sub(r"^(?:把|将)\s*", "", target)
        if not target:
            return {"error": "请告诉我要冻结哪个窗口/进程，例如「冻结 1234」或「冰封 微信」。"}
        return _action("frost.freeze", target=target, raw=raw, title="❄️ 冰封 → %s" % target,
                       detail="调用 augus-frost freeze %s。有 cgroup+swap 时冻结进程树并尽量换出内存；否则退化为仅暂停（不释放 RAM）。" % (
                           ("--pid %s" % target) if target.isdigit() else ("--title 「%s」" % target)))
    return None


def _parse_shift(raw, t):
    if re.search(r"基准测试|跑分|benchmark|bench", t, re.I):
        if re.search(r"shif|调度|异构|性能|任务|矩阵|哈希|文本|跑|测试|运行", t, re.I):
            return _action("shift.bench", raw=raw, title="🧪 运行 Augus Shift 基准测试",
                           detail="真实执行 hash / matmul / textindex 三个负载；无 GPU 时记录 CPU 回退，不伪造 GPU 数据。")
    workload = None
    if re.search(r"矩阵乘法|矩阵乘|matmul|矩阵", t, re.I):
        workload = "matmul"
    elif re.search(r"哈希|散列|hash", t, re.I):
        workload = "hash"
    elif re.search(r"文本索引|文本分词|分词索引|textindex", t, re.I):
        workload = "textindex"
    if not workload:
        return None
    if not re.search(r"运行|跑|执行|测试|调度|加速|分析|用", t):
        return None
    backend = "auto"
    if re.search(r"强制\s*gpu|用\s*gpu|使用\s*gpu|走\s*gpu|gpu\s*跑|用\s*gpu\s*跑", t, re.I):
        backend = "gpu"
    elif re.search(r"强制\s*cpu|用\s*cpu|使用\s*cpu|走\s*cpu", t, re.I):
        backend = "cpu"
    size = None
    m = (re.search(r"(?:size|规模|大小)\s*[=:：]?\s*(\d{1,5})", t, re.I)
         or re.search(r"(\d{1,5})\s*(?:×|x|阶|大小|规模)", t, re.I)
         or re.search(r"(?:跑|运行|执行|测试|调度|跑个)\s*(?:一下)?\s*(\d{1,5})\s*(?:阶|的)?\s*(?:矩阵|哈希|文本)", t, re.I))
    if m:
        size = int(m.group(1))
    label = {"matmul": "矩阵乘法", "hash": "哈希", "textindex": "文本索引"}[workload]
    return _action("shift.run", workload=workload, size=size, backend=backend, raw=raw,
                   title="⚡ 调度并运行 %s（%s）" % (label, backend.upper()),
                   detail="调用 augus-shift run %s%s --backend %s；真实执行并记录耗时（不可撤销）。%s" % (
                       workload, (" --size %d" % size) if size else "", backend,
                       "若强制 GPU 但本机无 CUDA/PyTorch 后端会失败并如实报错。" if backend == "gpu" else ""))


def _parse_breathe(raw, t):
    # 「让系统呼吸：优化性能」→ 生成可编辑的 Breathe 提案（不直接改系统）
    m = re.search(r"^(?:让系统|请)?\s*(?:呼吸|breathe)(?:一下)?\s*[：:，,\s]+(.+)$", str(raw or "").strip(), re.I)
    if not m:
        return None
    req = m.group(1).strip()
    if not req:
        return None
    return _action("breathe.request", request=req, raw=raw,
                   title="🧬 呼吸引擎：为「%s」生成优化提案" % req[:24],
                   detail="调用 augus-breathe request 只读诊断并生成可编辑提案；执行修改必须在 🔓 Root 模式运行 augus-breathe apply。")


def _parse_remote(raw, t):
    low = t.lower().strip()
    names = r"(?:远程桌面|远程控制|augus\s*remotedesk|remotedesk)"
    if re.match(r"^(?:启动|开启|启用)\s*" + names + r"$", low, re.I):
        return _action("remote.start", raw=raw,
                       title="📱 启动 Augus RemoteDesk 远程桌面",
                       detail="调用 augus-remote start：首次启动自动生成自签 HTTPS/WSS 证书，并在 ufw 启用时只放行 RemoteDesk 的 TCP 端口；Server 纯命令行模式会被拒绝。")
    if re.match(r"^(?:关闭|停止|断开|关掉)\s*" + names + r"$", low, re.I):
        return _action("remote.stop", raw=raw,
                       title="📱 停止 Augus RemoteDesk 远程桌面",
                       detail="调用 augus-remote stop：停止远程桌面服务；不会自动移除 ufw 放行规则与登录自启（可在控制中心或 augus remote firewall/autostart 管理）。")
    m = re.match(r"^(?:把|将)?\s*(?:恢复|切换|设置)?\s*" + names + r"\s*(?:切换为|切换到|设为|设置为|锁为|锁成|改成|改到|恢复为|恢复成)?\s*(只读查看|只读模式|只读)$", low, re.I)
    if m:
        return _action("remote.control", allow=False, raw=raw,
                       title="👁 远程桌面切换为只读查看",
                       detail="服务端丢弃所有鼠标、键盘、触摸输入并即时通知已连接客户端；不需要重启服务。")
    m = re.match(r"^(?:把|将)?\s*(?:恢复|切换|设置)?\s*" + names + r"\s*(?:切换为|切换到|设为|设置为|改成|改到|恢复为|恢复成)?\s*(允许操作|允许控制|可操作|恢复操作)$", low, re.I)
    if m:
        return _action("remote.control", allow=True, raw=raw,
                       title="🖱 远程桌面恢复允许操作",
                       detail="重新允许已登录的手机/平板控制鼠标与键盘；即时生效。")
    return None


def _parse_app(raw, t):
    m = re.search(r"^(?:打开|启动|运行|进入|开|launch|open)\s*(?:一下)?\s*(.+)$", t, re.I)
    if not m:
        return None
    target = m.group(1).strip(" 「」\"'“”").lower()
    for aliases, cmd, label in APP_ALIASES:
        for a in aliases:
            al = a.lower()
            if al == target or al in target:
                return _action("app.launch", app_cmd=cmd, app_label=label, raw=raw,
                               title="🚀 打开 %s" % label, detail="启动命令：%s（不可撤销）。" % cmd)
    return None


def parse_part(raw):
    """解析单条语令；返回 action dict / {"error": str} / None。"""
    if not raw or not raw.strip():
        return None
    t = _norm(raw)
    for fn in (_parse_theme, _parse_mode, _parse_framegen, _parse_egress, _parse_region, _parse_frost, _parse_shift, _parse_breathe, _parse_remote, _parse_app):
        r = fn(raw, t)
        if r is not None:
            if isinstance(r, dict) and "kind" in r:
                r.setdefault("normalized", t)
            return r
    return None


SPLIT_RE = re.compile(r"[，,;；。\n]+|\s*(?:然后|接着|随后|并且|同时)\s*|\s+并\s+")
RESPLIT_RE = re.compile(r"(?<=.)再(?=(?:打开|把|将|切|换|改|调|设置|设|启动|运行|执行|关|开|冻结|解冻|冰封|模拟|用|进入))")


def split_commands(text):
    parts = []
    for chunk in SPLIT_RE.split(str(text or "")):
        for sub in RESPLIT_RE.split(chunk):
            sub = sub.strip()
            if sub:
                parts.append(sub)
    return parts


def help_text():
    return (
        "Augus 语令 · 内置中文指令示例\n"
        "  🎨 主题：「切换深色主题」「打开浅色模式」「主题设为自动」\n"
        "  ⚙️ 模式：「切换到工作模式」「开启游戏模式」「进入开发者模式」「切到服务器模式」「退出游戏模式」\n"
        "  🎞️ 帧生成：「打开帧生成」「关闭系统级帧生成」「切换帧生成」\n"
        "  🌍 区域模拟：「把地区切换到美国」「模拟日本东京」——仅基础地区非中国大陆时可用；默认只改本机画像，真实出口需另配外部节点\n"
        "  📡 真实出口：「启动真实出口」「断开真实出口」「真实出口状态」「校验真实出口」「节点体检」「开启断线守护」「关闭断线守护」\n"
        "  ❄️ 冰封：「冻结 1234」「把微信窗口冻结」「解冻微信」\n"
        "  ⚡ 调度：「运行哈希任务」「运行矩阵乘法」「用 GPU 跑 256 矩阵乘法」「跑一下 Shift 基准测试」\n"
        "  🧬 Breathe：「让系统呼吸：优化性能」「打开呼吸引擎」——只生成可编辑提案，执行修改需 Root 模式\n"
        "  📱 Augus RemoteDesk（远程桌面）：「打开远程桌面」打开控制中心；「启动远程桌面」「停止远程桌面」「把远程控制设为只读」「把远程控制设为允许操作」直接操作真实服务\n"
        "  🚀 应用：「打开设置」「打开应用库」「打开终端」「打开区域模拟」「打开远程桌面」「打开自动更新」\n"
        "  🔗 多动作：「打开深色模式，然后开启帧生成」\n"
        "先预览，确认后才执行；每个可撤销动作都可运行 augus-lingo undo 撤回上一步。"
    )


def preview(text):
    """解析并生成预览计划（保存为 pending，不执行任何动作）。"""
    raw = str(text or "").strip()
    if not raw:
        return {"ok": False, "error": "语令为空。", "help": help_text()}
    if _norm(raw).lower() in ("帮助", "help", "你能做什么", "你会什么", "怎么用", "使用说明"):
        return {"ok": False, "error": "这是帮助请求，不是可执行动作。", "help": help_text()}
    parts = split_commands(raw)
    actions = []
    notes = []
    for idx, part in enumerate(parts, 1):
        a = parse_part(part)
        if a is None:
            return {"ok": False, "error": "无法解析第 %d 段「%s」。%s" % (idx, part, help_text()), "raw": raw}
        if isinstance(a, dict) and "error" in a:
            return {"ok": False, "error": a["error"], "raw": raw}
        a = dict(a)
        a["part"] = part
        a["index"] = idx
        actions.append(a)
    if not actions:
        return {"ok": False, "error": "没有识别到可执行动作。", "raw": raw}
    has_region = any(x["kind"] in ("region.use",) for x in actions)
    if has_region:
        notes.append("🌍 区域模拟默认只改本机地区画像，不改变真实公网出口 IP（模拟 IP 为 RFC 5737 文档占位地址）；若要真实改变出口 IP，需另行配置并启动真实出口节点。")
    eg_kinds = {x["kind"] for x in actions if x["kind"].startswith("egress.")}
    if "egress.up" in eg_kinds:
        notes.append("🌐 启动真实出口会调用外部节点并在线校验出口 IP/国家/城市，失败自动回滚关闭；未配置节点时会明确报错，不会假装已出海。")
    if "egress.down" in eg_kinds:
        notes.append("🔌 断开真实出口会停止隧道、移除 Kill-Switch 并关闭断线守护；期间 run/browser 按失败关闭拒绝直连。")
    if eg_kinds & {"egress.doctor", "egress.verify", "egress.status"}:
        notes.append("📡 真实出口检查动作只读/在线校验，不修改节点配置；verify 失败时会自动停止真实出口。")
    if any(x["kind"] == "egress.watchdog" and x.get("action") == "on" for x in actions):
        notes.append("🛡️ 断线守护会在后台自动重连并周期复验，复验失败自动停机；可用「关闭断线守护」停止。")
    if any(x["kind"] == "mode.set" and x.get("mode") in ("root", "server", "game", "studio") for x in actions):
        notes.append("⚠️ Game/Studio 仅接电源时可用；Root 模式解除安全护栏，Server 模式将关闭桌面进入纯命令行（退出用 sudo augus mode work）。")
    if any(x["kind"] == "frost.freeze" for x in actions):
        notes.append("⚠️ 冻结整个进程树可能导致网络/音频/定时器断开或超时，请先保存文档。")
    if any(x["kind"] == "shift.run" and x.get("backend") == "gpu" for x in actions):
        notes.append("⚡ 强制 GPU 需要本机已安装 PyTorch + CUDA 且可用；否则命令会失败并给出原因，不会伪造 GPU 结果。")
    if any(x["kind"] == "breathe.request" for x in actions):
        notes.append("🧬 Breathe 只读诊断并生成可编辑提案；AI 修改系统仅在 🔓 Root 模式允许，执行前自动快照、执行后验证。")
    rm_kinds = {x["kind"] for x in actions if x.get("kind", "").startswith("remote.")}
    if "remote.start" in rm_kinds:
        notes.append("📱 启动 RemoteDesk 需要当前有图形会话（Server 纯命令行模式会被拒绝）；首次启动会尝试生成自签 HTTPS 证书并放行 ufw 单端口，若提权失败会在结果中如实提示，不会假装已放行。")
    if "remote.stop" in rm_kinds:
        notes.append("📱 停止 RemoteDesk 只停服务，不会关闭登录自启或移除 ufw 端口规则。")
    if "remote.control" in rm_kinds:
        notes.append("👁 只读查看/允许操作由 RemoteDesk 服务端即时切换；HTTPS 自签证书首次访问仍需浏览器手动信任，未启用 HTTPS 时公网 IPv6 为明文传输。")

    plan_id = "lingo-%s-%s" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
                               hashlib.sha1((raw + str(time.time())).encode()).hexdigest()[:4])
    public_actions = []
    for a in actions:
        b = dict(a)
        b.pop("raw", None)
        b.pop("normalized", None)
        b["plan_action_id"] = "%s-%d" % (plan_id, a["index"])
        b["undo_hint"] = _undo_hint(a)
        public_actions.append(b)
    plan = {
        "plan_id": plan_id, "raw": raw, "created_at": _now(), "status": "pending",
        "actions": public_actions, "notes": notes,
        "internal": actions,
        "preview_text": "",
    }
    plan["preview_text"] = format_plan(plan)
    _write_json(_plan_path(plan_id), plan)
    _trim_plans()
    _append_history({"ts": _now(), "type": "preview", "plan_id": plan_id, "raw": raw,
                     "status": "pending", "title": "；".join(a["title"] for a in public_actions)})
    return {"ok": True, "plan": _public_plan(plan)}


def _public_plan(plan):
    return {k: v for k, v in plan.items() if k != "internal"}


def _undo_hint(a):
    k = a["kind"]
    if k == "theme.set":
        return "可撤销：恢复执行前的主题"
    if k == "mode.set":
        return "可撤销：恢复执行前的模式"
    if k == "framegen.set":
        return "可撤销：恢复执行前的帧生成开关"
    if k == "region.use":
        return "可撤销：恢复执行前的区域模拟状态"
    if k == "frost.freeze":
        return "可撤销：解冻该进程树并恢复窗口"
    if k == "frost.thaw":
        return "不可撤销（需要时可重新冻结）"
    if k in ("shift.run", "shift.bench"):
        return "不可撤销（仅执行负载并记录日志）"
    if k == "remote.start":
        return "可撤销：停止刚启动的 RemoteDesk 服务（已在运行时不产生撤销项）"
    if k == "remote.stop":
        return "可撤销：重新启动 RemoteDesk"
    if k == "remote.control":
        return "可撤销：恢复执行前的只读/允许操作状态"
    if k == "app.launch":
        return "不可撤销（只启动应用，不会自动关闭）"
    return "不可撤销"


def format_plan(plan):
    lines = ["🗣️ Augus 语令 · 执行预览（尚未执行任何操作）",
             "   原文：%s" % plan["raw"],
             "   计划 ID：%s" % plan["plan_id"], ""]
    for a in plan.get("actions", []):
        lines.append("  %d. %s" % (a.get("index", 0), a.get("title", "")))
        if a.get("detail"):
            lines.append("     " + a["detail"])
        lines.append("     撤销：" + a.get("undo_hint", ""))
    for n in plan.get("notes") or []:
        lines.append("  " + n)
    lines += ["", "✅ 确认执行： augus-lingo confirm %s" % plan["plan_id"],
              "❌ 取消：     augus-lingo cancel %s" % plan["plan_id"]]
    return "\n".join(lines)


# ------------------------------ 执行与撤销 ------------------------------
def _plans_dir():
    d = os.path.join(_state_dir(), "plans")
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
    except OSError:
        pass
    return d


def _plan_path(plan_id):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(plan_id))
    return os.path.join(_plans_dir(), safe + ".json")


def _trim_plans(keep=60):
    try:
        files = sorted((os.path.join(_plans_dir(), f) for f in os.listdir(_plans_dir()) if f.endswith(".json")),
                       key=lambda p: os.path.getmtime(p), reverse=True)
        for p in files[keep:]:
            os.unlink(p)
    except OSError:
        pass


def load_plan(plan_id):
    return _read_json(_plan_path(plan_id))


def latest_pending_plan():
    plans = []
    try:
        for f in os.listdir(_plans_dir()):
            if f.endswith(".json"):
                p = _read_json(os.path.join(_plans_dir(), f))
                if p and p.get("status") == "pending":
                    plans.append(p)
    except OSError:
        pass
    plans.sort(key=lambda p: (p.get("created_at", ""), p.get("plan_id", "")))
    return plans[-1] if plans else None


def _history_path():
    return os.path.join(_state_dir(), "history.json")


def _append_history(entry):
    hist = _read_json(_history_path(), []) or []
    hist.insert(0, entry)
    _write_json(_history_path(), hist[:40])


def _undo_path():
    return os.path.join(_state_dir(), "undo.json")


def _load_undo():
    d = _read_json(_undo_path(), {"records": []})
    if not isinstance(d, dict) or not isinstance(d.get("records"), list):
        return {"records": []}
    return d


def _save_undo(d):
    d["records"] = d["records"][-50:]
    _write_json(_undo_path(), d)


def _current_theme():
    p = os.path.join(os.path.expanduser("~"), ".config", "augusos", "theme-mode")
    try:
        m = open(p, "r", encoding="utf-8").read().strip()
        if m:
            return m
    except OSError:
        pass
    rc, out, _ = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "theme", "status"], timeout=10)
    if rc == 0:
        m = re.search(r"模式:\s*(\w+)", out)
        if m:
            return m.group(1)
    return "auto"


def _current_mode():
    rc, out, _ = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "mode", "status", "--json"], timeout=10)
    if rc == 0:
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                cur = json.loads(m.group(0)).get("current")
                if cur:
                    return cur
            except Exception:  # noqa: BLE001
                pass
    try:
        p = "/run/augusos/mode/current"
        m = open(p, "r", encoding="utf-8").read().strip()
        if m:
            return m
    except OSError:
        pass
    return "work"


def _current_framegen():
    rc, out, _ = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "framegen", "status", "--json"], timeout=10)
    if rc == 0:
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                return bool(json.loads(m.group(0)).get("enabled"))
            except Exception:  # noqa: BLE001
                pass
    # 直接读配置文件兜底
    for p in (os.environ.get("AUGUS_FRAMEGEN_CONF") or "/etc/augusos/framegen.conf",):
        try:
            for line in open(p, "r", encoding="utf-8"):
                if line.strip().startswith("enabled"):
                    return line.split("=", 1)[1].strip().strip('"').lower() == "true"
        except OSError:
            pass
    return False


def _region_status():
    rc, out, _ = _run([_bin("augus-region", "AUGUS_LINGO_REGION"), "status", "--json"], timeout=20)
    if rc == 0:
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:  # noqa: BLE001
                pass
    return None


def _snapshot(action):
    k = action["kind"]
    if k == "theme.set":
        return {"kind": "theme.set", "mode": _current_theme(), "desc": "恢复主题"}
    if k == "mode.set":
        return {"kind": "mode.set", "mode": _current_mode(), "desc": "恢复系统模式"}
    if k == "framegen.set":
        return {"kind": "framegen.set", "enabled": _current_framegen(), "desc": "恢复系统级帧生成开关"}
    if k == "region.use":
        st = _region_status()
        if isinstance(st, dict):
            prev = {"kind": "region.use", "enabled": bool(st.get("enabled")), "status": st, "desc": "恢复区域模拟状态"}
            prof = st.get("profile") if isinstance(st.get("profile"), dict) else {}
            if prev["enabled"] and prof.get("region_id") and prof.get("city_id"):
                prev["region_id"] = prof["region_id"]
                prev["city_id"] = prof["city_id"]
            return prev
        return {"kind": "region.use", "enabled": None, "status": None, "desc": "恢复区域模拟状态（未能读取执行前状态）"}
    if k == "frost.freeze":
        return {"kind": "frost.thaw", "entry_id": None, "desc": "解冻该进程树"}
    return None


def _do_action(action, snapshot):
    """执行单个动作；返回 (ok, message, undo_entry 或 None)。"""
    k = action["kind"]
    if k == "theme.set":
        mode = action["mode"]
        rc, out, err = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "theme", mode])
        if rc != 0:
            return False, err or out or "主题切换失败", None
        same = bool(snapshot and snapshot.get("mode") == mode)
        und = None if same or not snapshot else snapshot
        return True, ("主题已是 %s，无需重复切换" % THEME_LABELS.get(mode, mode)) if same else (out or ("已切换主题为 %s" % THEME_LABELS.get(mode, mode))), und
    if k == "mode.set":
        mode = action["mode"]
        rc, out, err = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "mode", mode], timeout=180)
        if rc != 0:
            return False, err or out or "模式切换失败（可能需要管理员权限）", None
        same = bool(snapshot and snapshot.get("mode") == mode)
        und = None if same or not snapshot else snapshot
        return True, ("当前已经是 %s，无需重复切换" % MODE_LABELS.get(mode, mode)) if same else (out or ("已切换到 %s" % mode)), und
    if k == "framegen.set":
        act = action["action"]
        rc, out, err = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "framegen", act], timeout=60)
        if rc != 0:
            return False, err or out or "帧生成操作失败", None
        und = snapshot if snapshot and isinstance(snapshot.get("enabled"), bool) else None
        if snapshot and isinstance(snapshot.get("enabled"), bool) and act != "toggle":
            new_enabled = (act == "on")
            if new_enabled == snapshot["enabled"]:
                und = None
                return True, "帧生成已经处于%s状态，无需重复操作" % ("开启" if new_enabled else "关闭"), None
        return True, out or ("帧生成 %s" % act), und
    if k in ("egress.up", "egress.down", "egress.status", "egress.verify", "egress.doctor", "egress.watchdog"):
        region_bin = _bin("augus-region", "AUGUS_LINGO_REGION")
        if k == "egress.up":
            argv = [region_bin, "egress", "up", "--json"]
        elif k == "egress.down":
            argv = [region_bin, "egress", "down", "--json"]
        elif k == "egress.status":
            argv = [region_bin, "egress", "status", "--json"]
        elif k == "egress.verify":
            argv = [region_bin, "egress", "verify", "--json"]
        elif k == "egress.doctor":
            argv = [region_bin, "egress", "doctor", "--json"]
        else:
            act = action.get("action") or "status"
            argv = [region_bin, "egress", "watchdog", act]
            if act in ("on", "off"):
                argv.append("--json")
        rc, out, err = _run(argv, timeout=120)
        if rc != 0:
            return False, err or out or "真实出口操作失败", None
        j = None
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                j = json.loads(m.group(0))
            except Exception:  # noqa: BLE001
                j = None
        if k == "egress.up":
            eg = (j or {}).get("egress") or {}
            lv = eg.get("last_verify") or {}
            msg = "真实出口已启动并通过在线校验：%s · 出口 IP %s（%s）%s" % (
                eg.get("kind") or "-", lv.get("ip") or "-", lv.get("country") or "-",
                (" · 城市 " + lv["city"]) if lv.get("city") else "")
        elif k == "egress.down":
            stopped = bool((j or {}).get("stopped"))
            msg = "已断开真实出口并关闭断线守护（Kill-Switch 已移除）" if stopped else "真实出口当前未运行"
        elif k == "egress.status":
            eg = j or {}
            if not eg.get("configured"):
                msg = "真实出口未配置；当前仅本机环境模拟，不改变公网出口 IP"
            else:
                lv = (eg.get("last_verify") or {}) if eg.get("active") else {}
                msg = "真实出口 %s：%s · 目标 %s%s%s%s" % (
                    "运行中" if eg.get("active") else "未运行", eg.get("kind"),
                    eg.get("expect_country") or "-",
                    (" / " + eg["expect_city"]) if eg.get("expect_city") else "",
                    (" · 出口 IP %s（%s）" % (lv.get("ip"), lv.get("country"))) if lv.get("ip") else "",
                    " · Kill-Switch 已启用" if eg.get("killswitch_active") else "")
        elif k == "egress.verify":
            if (j or {}).get("ok"):
                msg = "真实出口复验通过：出口 IP %s 归属 %s%s" % (
                    j.get("ip"), j.get("country"), (" · 城市 " + j["city"]) if j.get("city") else "")
            else:
                msg = "真实出口复验失败：%s" % ((j or {}).get("error") or "未知错误")
                if (j or {}).get("stopped_on_fail"):
                    msg += "；已自动停止真实出口"
        elif k == "egress.doctor":
            res = j or {}
            msg = "节点体检等级：%s（%s）" % (res.get("grade"), res.get("grade_label"))
            if res.get("warnings"):
                msg += "；提示：" + "；".join(res["warnings"][:3])
        else:
            if action.get("action") == "on":
                wd = (j or {}).get("watchdog") or {}
                msg = "断线守护已启动（PID %s，间隔 %s 秒）" % (wd.get("pid"), wd.get("interval"))
            elif action.get("action") == "off":
                msg = "断线守护已关闭" if (j or {}).get("stopped") else "断线守护当前未运行"
            else:
                wd = j or {}
                msg = "断线守护%s" % (("运行中（PID %s）" % wd.get("pid")) if wd.get("running") else "未运行")
        return True, msg, None
    if k == "region.use":
        rc, out, err = _run([_bin("augus-region", "AUGUS_LINGO_REGION"), "use",
                             action["region_id"], action["city_id"]], timeout=60)
        if rc != 0:
            return False, err or out or "区域模拟启用失败", None
        return True, out or ("已启用区域模拟：%s · %s（未配置真实出口时仅本机画像，不改变公网出口 IP）" % (
            action["region_name"], action["city_name"])), snapshot
    if k == "breathe.request":
        rc, out, err = _run([_bin("augus-breathe"), "request", action["request"], "--json"], timeout=120)
        if rc != 0:
            return False, err or out or "Breathe 提案生成失败", None
        msg = out
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                j = json.loads(m.group(0))
                p = j.get("proposal") or {}
                msg = "已生成 Breathe 提案 %s（%s）：%s；普通模式只读，切到 Root 模式后运行 augus-breathe apply %s" % (
                    p.get("id"), p.get("status"), p.get("title"), p.get("id"))
            except Exception:  # noqa: BLE001
                pass
        return True, msg, None
    if k == "frost.freeze":
        target = action["target"]
        argv = [_bin("augus-frost", "AUGUS_LINGO_FROST"), "freeze"]
        if str(target).isdigit():
            argv += ["--pid", str(target), "--json"]
        else:
            argv += ["--title", str(target), "--json"]
        rc, out, err = _run(argv, timeout=30)
        if rc != 0:
            return False, err or out or "冰封失败", None
        eid = None
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                eid = json.loads(m.group(0)).get("id")
            except Exception:  # noqa: BLE001
                pass
        if not eid:
            return False, "冰封命令已返回但未能解析冻结项 ID：%s" % (out or err)[:200], None
        und = {"kind": "frost.thaw", "entry_id": eid, "desc": "解冻 %s" % (action.get("target") or eid)}
        return True, "已冰封 %s（%s）" % (target, eid), und
    if k == "frost.thaw":
        rc, out, err = _run([_bin("augus-frost", "AUGUS_LINGO_FROST"), "thaw", str(action["target"])], timeout=30)
        if rc != 0:
            return False, err or out or "解冻失败", None
        return True, out or ("已解冻 %s" % action["target"]), None
    if k == "shift.run":
        argv = [_bin("augus-shift", "AUGUS_LINGO_SHIFT"), "run", action["workload"], "--backend", action["backend"]]
        if action.get("size"):
            argv += ["--size", str(action["size"])]
        argv.append("--json")
        rc, out, err = _run(argv, timeout=120)
        if rc != 0:
            return False, err or out or "Shift 负载执行失败", None
        msg = out
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                j = json.loads(m.group(0))
                msg = "已执行 %s（size=%s）→ %s 后端，耗时 %s ms；%s" % (
                    j.get("workload"), j.get("size"), j.get("backend_used"), j.get("elapsed_ms"), j.get("reason"))
            except Exception:  # noqa: BLE001
                pass
        return True, msg, None
    if k == "shift.bench":
        rc, out, err = _run([_bin("augus-shift", "AUGUS_LINGO_SHIFT"), "bench", "--json"], timeout=120)
        if rc != 0:
            return False, err or out or "Shift 基准测试失败", None
        msg = out
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            try:
                r = json.loads(m.group(0))
                msg = "已完成基准：" + "；".join("%s %.2f ms (%s)" % (
                    j.get("workload"), j.get("elapsed_ms", 0), j.get("backend_used")) for j in r.get("jobs", []))
            except Exception:  # noqa: BLE001
                pass
        return True, msg, None
    if k == "remote.start":
        rc, out, err = _run([_bin("augus-remote", "AUGUS_LINGO_REMOTE"), "start", "--no-qr"], timeout=95)
        if rc != 0:
            return False, err or out or "Augus RemoteDesk 启动失败", None
        if "已在运行" in (out or ""):
            return True, "Augus RemoteDesk 已在运行，未重复启动", None
        msgs = []
        for line in (out or "").splitlines():
            line = line.strip()
            if line.startswith("✓") or line.startswith("✗"):
                msgs.append(line.lstrip("✓✗ ").strip())
        msg = "已启动 Augus RemoteDesk 远程桌面" + ("（" + "；".join(msgs) + "）" if msgs else "") + "；用 augus remote status / url 查看地址与二维码，或打开控制中心"
        und = {"kind": "remote.stop", "desc": "停止 Augus RemoteDesk 远程桌面"}
        return True, msg, und
    if k == "remote.stop":
        rc, out, err = _run([_bin("augus-remote", "AUGUS_LINGO_REMOTE"), "stop"], timeout=30)
        if rc != 0:
            return False, err or out or "Augus RemoteDesk 停止失败", None
        stopped = any(x in (out or "") for x in ("已停止", "未运行"))
        und = {"kind": "remote.start", "desc": "重新启动 Augus RemoteDesk 远程桌面"} if stopped else None
        return True, (out.splitlines()[0].strip() if out else "已停止 Augus RemoteDesk 远程桌面"), und
    if k == "remote.control":
        want = bool(action.get("allow"))
        rc, out, err = _run([_bin("augus-remote", "AUGUS_LINGO_REMOTE"), "status", "--json"], timeout=20)
        prev = None
        if rc == 0:
            try:
                j = json.loads(out)
                if isinstance(j.get("allow_input"), bool):
                    prev = j.get("allow_input")
            except Exception:  # noqa: BLE001
                pass
        if prev is not None and prev == want:
            return True, ("远程桌面已是允许操作状态，无需重复切换" if want else "远程桌面已是只读查看状态，无需重复切换"), None
        rc, out, err = _run([_bin("augus-remote", "AUGUS_LINGO_REMOTE"), "control", "on" if want else "off"], timeout=30)
        if rc != 0:
            return False, err or out or "远程桌面控制切换失败", None
        und = {"kind": "remote.control", "allow": prev, "desc": "恢复远程桌面为%s" % ("允许操作" if prev else "只读查看")} if prev is not None else None
        return True, ("已允许远程桌面操作（即时生效）" if want else "已切换为只读查看（服务端丢弃输入，即时生效）"), und
    if k == "app.launch":
        cmd = action["app_cmd"]
        path = shutil.which(cmd) or (os.path.join("/usr/local/bin", cmd) if os.path.exists(os.path.join("/usr/local/bin", cmd)) else None)
        if not path:
            return False, "找不到应用命令：%s" % cmd, None
        try:
            subprocess.Popen([path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception as exc:  # noqa: BLE001
            return False, "启动失败：%s" % exc, None
        return True, "已启动 %s（%s）" % (action.get("app_label", cmd), cmd), None
    return False, "未知动作：%s" % k, None


def execute(plan_id=None):
    """确认并执行 pending 计划。plan_id 为空时取最近一份 pending 计划。"""
    if plan_id:
        plan = load_plan(plan_id)
        if not plan:
            return {"ok": False, "error": "找不到计划：%s" % plan_id}
    else:
        plan = latest_pending_plan()
        if not plan:
            return {"ok": False, "error": "没有待确认的语令计划；先用 augus-lingo \"你的指令\" 预览。"}
    pid = plan["plan_id"]
    if plan.get("status") == "executed":
        return {"ok": False, "error": "计划 %s 已经执行过，不会重复执行。" % pid, "plan": _public_plan(plan)}
    if plan.get("status") != "pending":
        return {"ok": False, "error": "计划 %s 状态为 %s，不能执行（可能已取消）。" % (pid, plan.get("status"))}
    # 兼容：旧计划可能没有 internal 字段
    internal = plan.get("internal")
    if not isinstance(internal, list) or not internal:
        internal = []
        for a in plan.get("actions", []):
            b = dict(a)
            for k in ("plan_action_id", "undo_hint", "index", "icon", "undoable"):
                b.pop(k, None)
            internal.append(b)
    plan["status"] = "running"
    plan["started_at"] = _now()
    _write_json(_plan_path(pid), plan)
    results, undo_entries = [], []
    failed = False
    for a in internal:
        snap = _snapshot(a)
        ok, msg, und = _do_action(a, snap)
        results.append({"action": a.get("title"), "ok": bool(ok), "message": msg,
                        "icon": "✅" if ok else "❌"})
        if ok and und:
            undo_entries.append(und)
        elif not ok:
            failed = True
            break
    plan["status"] = "failed" if failed else "executed"
    plan["finished_at"] = _now()
    plan["results"] = results
    _write_json(_plan_path(pid), plan)
    undo_record = None
    if undo_entries:
        rec = {"id": pid, "ts": _now(), "raw": plan.get("raw", ""),
               "label": "；".join(a.get("title", "") for a in plan.get("actions", []) if a.get("title")),
               "actions": undo_entries, "status": "available", "undone_at": None}
        ud = _load_undo()
        ud["records"].append(rec)
        _save_undo(ud)
        undo_record = rec
    _append_history({"ts": _now(), "type": "execute", "plan_id": pid, "raw": plan.get("raw", ""),
                     "status": plan["status"], "ok": any(r["ok"] for r in results),
                     "results": results, "undo_available": bool(undo_entries)})
    out = {"ok": (not failed), "plan_id": pid, "status": plan["status"], "results": results,
           "undo_available": bool(undo_entries), "undo_record": undo_record}
    if failed:
        out["error"] = results[-1]["message"] if results else "执行失败"
        if undo_entries:
            out["note"] = "前面的动作已生效并已加入撤销栈；可运行 augus-lingo undo 撤回。"
    return out


def cancel(plan_id=None):
    if plan_id:
        plan = load_plan(plan_id)
    else:
        plan = latest_pending_plan()
    if not plan:
        return {"ok": False, "error": "没有可取消的 pending 计划。"}
    if plan.get("status") != "pending":
        return {"ok": False, "error": "计划 %s 当前状态为 %s，无法取消。" % (plan["plan_id"], plan.get("status"))}
    plan["status"] = "cancelled"
    plan["cancelled_at"] = _now()
    _write_json(_plan_path(plan["plan_id"]), plan)
    _append_history({"ts": _now(), "type": "cancel", "plan_id": plan["plan_id"], "raw": plan.get("raw", "")})
    return {"ok": True, "plan_id": plan["plan_id"], "status": "cancelled"}


def list_undo():
    ud = _load_undo()
    return ud["records"]


def _do_undo_action(u):
    k = u["kind"]
    if k == "theme.set":
        rc, out, err = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "theme", u["mode"]])
        return rc == 0, (out or err or "恢复主题")
    if k == "mode.set":
        rc, out, err = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "mode", u["mode"]], timeout=180)
        return rc == 0, (out or err or "恢复模式")
    if k == "framegen.set":
        act = "on" if u.get("enabled") else "off"
        rc, out, err = _run([_bin("augus", "AUGUS_LINGO_AUGUS"), "framegen", act], timeout=60)
        return rc == 0, (out or err or "恢复帧生成")
    if k == "region.use":
        if u.get("region_id") and u.get("city_id"):
            rc, out, err = _run([_bin("augus-region", "AUGUS_LINGO_REGION"), "use", u["region_id"], u["city_id"]], timeout=60)
            return rc == 0, (out or err or "恢复区域模拟")
        rc, out, err = _run([_bin("augus-region", "AUGUS_LINGO_REGION"), "off"], timeout=30)
        return rc == 0, (out or err or "关闭区域模拟")
    if k == "remote.stop":
        rc, out, err = _run([_bin("augus-remote", "AUGUS_LINGO_REMOTE"), "stop"], timeout=30)
        return rc == 0, (out.splitlines()[0].strip() if out else (err or "停止 RemoteDesk"))
    if k == "remote.start":
        rc, out, err = _run([_bin("augus-remote", "AUGUS_LINGO_REMOTE"), "start", "--no-qr"], timeout=95)
        return rc == 0, (out.splitlines()[0].strip() if out else (err or "启动 RemoteDesk"))
    if k == "remote.control":
        if not isinstance(u.get("allow"), bool):
            return False, "缺少要恢复的远程控制状态"
        rc, out, err = _run([_bin("augus-remote", "AUGUS_LINGO_REMOTE"), "control", "on" if u["allow"] else "off"], timeout=30)
        return rc == 0, ("已恢复远程桌面为%s" % ("允许操作" if u["allow"] else "只读查看")) if rc == 0 else (err or out or "恢复失败")
    if k == "frost.thaw":
        if not u.get("entry_id"):
            return False, "缺少要解冻的冻结项 ID"
        rc, out, err = _run([_bin("augus-frost", "AUGUS_LINGO_FROST"), "thaw", u["entry_id"]], timeout=30)
        return rc == 0, (out or err or "解冻")
    return False, "未知撤销动作：%s" % k


def undo(plan_id=None):
    """撤销最近一条可撤销记录（也可指定 plan_id）。返回结果字典。"""
    ud = _load_undo()
    rec = None
    if plan_id:
        for r in reversed(ud["records"]):
            if r.get("id") == plan_id and r.get("status") in ("available", "partial"):
                rec = r
                break
        if not rec:
            return {"ok": False, "error": "找不到可撤销的记录：%s" % plan_id}
    else:
        for r in reversed(ud["records"]):
            if r.get("status") in ("available", "partial"):
                rec = r
                break
        if not rec:
            return {"ok": False, "error": "没有可撤销的操作。"}
    done = []
    failed = False
    for u in reversed(rec.get("actions") or []):
        ok, msg = _do_undo_action(u)
        done.append({"kind": u["kind"], "desc": u.get("desc", ""), "ok": ok, "message": msg})
        if not ok:
            failed = True
            break
    rec["status"] = "partial" if failed else "undone"
    rec["undone_at"] = _now()
    rec["undo_results"] = done
    _save_undo(ud)
    # 同时更新 plan 文件记录（如果存在）
    plan = load_plan(rec["id"])
    if plan:
        plan["status"] = "undone" if not failed else plan.get("status", "executed")
        plan["undone_at"] = _now()
        _write_json(_plan_path(rec["id"]), plan)
    _append_history({"ts": _now(), "type": "undo", "plan_id": rec["id"], "raw": rec.get("raw", ""),
                     "ok": not failed, "results": done})
    out = {"ok": not failed, "record_id": rec["id"], "status": rec["status"], "results": done}
    if failed:
        out["error"] = "撤销未完全成功：%s" % (done[-1]["message"] if done else "未知错误")
    return out


def status():
    ud = _load_undo()
    hist = _read_json(_history_path(), []) or []
    pending = []
    try:
        for f in os.listdir(_plans_dir()):
            if f.endswith(".json"):
                p = _read_json(os.path.join(_plans_dir(), f))
                if p and p.get("status") == "pending":
                    pending.append({"plan_id": p["plan_id"], "raw": p.get("raw", ""), "created_at": p.get("created_at", "")})
    except OSError:
        pass
    pending.sort(key=lambda x: x.get("created_at", ""))
    undoable = [r for r in ud["records"] if r.get("status") in ("available", "partial")]
    return {"version": VERSION, "state_dir": state_dir_str(), "pending_count": len(pending),
            "pending": pending[-5:], "undoable_count": len(undoable),
            "last_undoable": undoable[-1] if undoable else None,
            "history": hist[:10], "help": help_text()}


def state_dir_str():
    return _state_dir()


def format_execution(result):
    if not result.get("ok") and result.get("error") and not result.get("results"):
        return "❌ " + result["error"]
    lines = ["🗣️ Augus 语令 · 执行结果（%s）" % result.get("plan_id", "")]
    for r in result.get("results", []):
        lines.append("  %s %s：%s" % (r.get("icon", "•"), r.get("action", ""), r.get("message", "")))
    if result.get("error"):
        lines.append("  ❌ " + result["error"])
    if result.get("note"):
        lines.append("  " + result["note"])
    if result.get("undo_available"):
        lines.append("  ↩️ 可撤销：augus-lingo undo")
    return "\n".join(lines)


def format_undo(result):
    if not result.get("ok") and not result.get("results"):
        return "❌ " + result.get("error", "撤销失败")
    lines = ["↩️ Augus 语令 · 撤销结果（%s）" % result.get("record_id", "")]
    for r in result.get("results", []):
        lines.append("  %s %s：%s" % ("✅" if r.get("ok") else "❌", r.get("desc") or r.get("kind"), r.get("message", "")))
    if result.get("error"):
        lines.append("  ❌ " + result["error"])
    return "\n".join(lines)
