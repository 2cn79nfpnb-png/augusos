# Augus OS 27 January

**开源仓库：<https://github.com/2cn79nfpnb-png/augusos>（GPL-2.0）**

> 一个不靠模仿任何一家发行版取胜的桌面 Linux：**时间感知的液态玻璃界面**、**开箱即用的中文体验**、**会给自己打分的系统体检**，以及一个能说会道的 `augus` 命令中心。
>
> **版本策略：版本号永久固定为 `V1.0.0`，后续只做功能完善与修复，不再升级版本号。**

| 项目 | 内容 |
|---|---|
| 版本 | **V1.0.0**（版本号永久冻结，不升级） |
| 基础 | Ubuntu 22.04 LTS (jammy) 用户态 + Debian live-boot/casper 架构 |
| 内核 | **Linux 6.8 HWE**（`linux-generic-hwe-22.04`，比 Ubuntu 22.04 原版 5.15 新 3 个次版本系列） |
| 桌面 | Xfce 4.16 + picom（dual_kawase 毛玻璃）+ Plank Dock + LightDM，叠加自研 Liquid Glass 主题层 |
| 镜像 | `out/augusos-V1.0.0-amd64.iso`（BIOS + UEFI 双启动 Live ISO，含 Calamares 安装器） |
| 默认账户 | 用户 `augus` / 密码 `augus`（Live 自动登录，sudo 免密）；`root` / `augus` |
| 语言 / 时区 | 简体中文 / Asia/Shanghai / fcitx5 输入法（拼音） |

---

## 1. 它和别的发行版有什么不一样

### 1.1 时间感知的液态玻璃（Augus Theme Engine）

别的系统换主题要你手动点，Augus OS 的桌面是**活的**：

| 时段 | 模式 | 壁纸 | 外观 |
|---|---|---|---|
| 05:00 – 08:00 | `dawn` 晨曦 | 淡紫玫瑰金玻璃圆环 | 亮色玻璃 |
| 08:00 – 17:00 | `day` 晴昼 | 浅蓝水滴玻璃 | 亮色玻璃 |
| 17:00 – 20:00 | `dusk` 暮光 | 紫红琥珀落日玻璃球 | 暗色玻璃 |
| 20:00 – 05:00 | `night` 深夜 | 深蓝液态玻璃环面 | 暗色玻璃 |

- 后台守护进程 `augus-theme-engine --daemon` 每 5 分钟检查一次，跨时段自动切换壁纸、GTK 主题、面板不透明度、终端配色、暗色开关。
- 想手动锁定？`augus theme night`（或 `augus theme auto` 回到自动）。
- 亮/暗两套主题：`AugusOS-LiquidGlass`（暗）与 `AugusOS-LiquidGlass-Light`（亮），均为“半透明面板 + 冷白描边 + 系统蓝强调色”的玻璃质感。

### 1.2 Augus Hub 控制中心（`augus-hub`）

一个 GTK3 写的仪表盘，把“系统到底健不健康”摆到你面前：

- 大大的 **健康评分 /100**（绿 ≥90，黄 ≥70，红 <70）
- **10 项真实体检**：防火墙、AppArmor、APT 源、自动安全更新、待装更新、磁盘、内存、关键服务、时间同步、负载
- **一键修复**：缺什么补什么（启动 ufw、启用 AppArmor、修复源、清理缓存），需要管理员权限时走 polkit 弹窗
- **主题模式一键切换**：自动 / 晨曦 / 晴昼 / 暮光 / 深夜
- **防火墙开关**、系统更新、Timeshift 快照、Calamares 安装、⚙️ Augus 设置、欢迎中心，以及第二排 ❄️ Frost / ⚡ Shift / 🗣️ 语令 / ⚙️ 设置 / 🌍 区域模拟 / 📱 RemoteDesk / 🧩 快捷指令 / ⌨️ 快速使用 / 🔍 Spotlight 应用入口

### 1.3 `augus` 命令中心

图形界面之外，终端里一条命令解决所有事：

```bash
augus status            # 一眼看清：模型、内核、内存、磁盘、防火墙、主题、更新数
augus doctor            # 10 项体检 + 评分
augus doctor --plain    # 机器可读输出：SCORE|92 / 1|防火墙|ufw active …
augus fix               # 一键修复（sudo augus fix）
augus theme dusk        # auto|dawn|day|dusk|night|light|dark|next
augus update            # 刷新 APT 并升级
augus clean             # 清 APT 缓存、缩略图缓存、journal
augus apps              # 列出内置应用
augus mode game         # 五模式（work|game|studio|root|server；power powersave|performance）
augus framegen on       # 系统级帧生成（on|off|toggle|status）
augus region status     # 区域模拟（本机画像；可选真实出口需外部节点，支持城市校验/档案/体检/断线守护/Kill-Switch）
augus remote status     # 📱 Augus RemoteDesk 远程桌面（手机/平板浏览器控制电脑；start/stop/url/control/tls/autostart/firewall/doctor/gui）
augus frost status      # ❄️ 冰封窗口（freeze/thaw/list/gui）
augus shift bench       # ⚡ 异构任务调度（analyze/run/bench/gui）
augus lingo "打开深色模式，然后开启帧生成"   # 🗣️ 中文语令：预览 → confirm → undo
augus settings          # ⚙️ 打开统一设置中心
augus version           # 版本与构建信息
```

配套的 shell 别名（写进 `~/.bashrc`）：`augus-install`、`welcome`、`theme`、`update`、`ll`、`oc`、`augus-code`。

### 1.4 内置 AI 编程助手：OpenCode（仅 Augus OS 预装预配）

- 预装 **OpenCode 1.19.6**（单文件 ELF，位于 `/usr/local/bin/opencode`，仅依赖 glibc），在终端直接输入 `opencode` 或别名 `oc` 即可使用，无需任何安装。
- **大模型已配置好**：用户骨架里的 `~/.config/opencode/opencode.json`（权限 600）预置了 NVIDIA NIM 提供方与模型 **`nvidia/nemotron-3.5-lightning-30b-a3b`**（配置 `model` 字段写为 `nvidia/nvidia/nemotron-3.5-lightning-30b-a3b`，首个 `nvidia/` 为 provider；Nemotron 3.5 Lightning 30B A3B，131072 token 上下文 / 16384 输出，支持 tool_call），走 `@ai-sdk/openai-compatible`，默认指向本机大模型网关 `http://127.0.0.1:8787/v1`（key 已写入配置文件，不在文档/日志中出现）。
- **入口**：
  - 终端：`opencode` / `oc`，或 `augus-code`（自动切到 `~/Projects`）
  - 桌面与 Dock：应用「OpenCode AI 编程助手」（新徽标图标），Plank Dock 第 13 项
  - 启动目录：`~/Projects`（首次登录自动创建）
- **本地模型中继**：airootfs 内置 `/usr/local/bin/augus-nim-relay`（Python，监听 `127.0.0.1:8787`，把请求转发 NVIDIA API）；`augus-code` 启动器会在中继未运行时自动读取配置里的 key 并拉起中继，因此装到真机后只需联网即可直接用（不把 key 写入文档/脚本，运行时从 0600 配置读取）。
- **网关不可达时**：直接编辑 `~/.config/opencode/opencode.json` 的 `provider.nvidia.options.baseURL` / `apiKey`，或临时用 `OPENCODE_CONFIG` 指向另一份配置，即可接任意 OpenAI 兼容端点；Augus Hub 的「AI 助手」检查会提示配置是否存在、权限是否为 600。
- **保密**：`opencode.json` 只放在 `/etc/skel/.config/opencode/`（600），登录后复制给 `augus` 用户；分享镜像给他人前请删除该文件（`rm /etc/skel/.config/opencode/opencode.json` 后重打 ISO）。

### 1.5 五模式引擎 · Root 性能档 · Server 纯命令行 · 灵动岛 · 多 Wi-Fi · 系统级帧生成

- **五模式引擎 `augus-mode`**：`Work`（默认省电）、`Game`（仅插电，性能调度）、`Studio`（仅插电，工作站极限）、`Root`（无护栏开发者模式：停 AppArmor/ufw、放开 sysctl、root SSH、无过期）、`Server`（V1.0.0 新增，纯命令行服务器模式）。声明式配置在 `/etc/augusos/modes/*.conf`，切换前快照原值，退出/切换时完整还原；`augus-mode-guard` 守护拔电 1 秒内自动降级回 Work（Root / Server 无过期计时）。
- **Root 性能档（V1.0.0）**：在 Root 模式内可随时切换 `powersave`（省电：powersave governor / 低功耗 EPP / no_turbo / 30fps 合成器）与 `performance`（性能：performance governor / 高性能 EPP / 144fps 合成器 / 关闭 vsync）；支持 `sudo augus mode power powersave|performance`、`augus-mode power`、`augus mode root --power performance`，以及灵动岛 / Augus Hub / Spotlight 按钮。切换只重放 Root 的 power 档并保留无护栏配置，退出 Root 仍按原始基线完整还原；上次选择写入 `/etc/augusos/root-power.conf` 下次沿用。
- **Server 纯命令行（V1.0.0）**：`sudo augus mode server` 进入 headless 模式：以 `ConditionPathExists=!` drop-in 锁住显示管理器、`systemctl set-default multi-user.target` 并延迟 isolate 关闭桌面；仅保留 tty 登录（Live 账号 `augus` / 密码 `augus`）、网络、SSH、`augus` CLI。`sudo augus mode work`（或其他模式）会移除锁、恢复默认 target 并拉起 display-manager。`sudo augus mode default server` 可设为开机默认；BIOS isolinux 与 UEFI GRUB 菜单均新增「Server 模式（纯命令行）」独立启动项（`systemd.unit=multi-user.target`）。
- **命令**：`augus mode [work|game|studio|root|server|status] [--dry-run]`、`augus mode power [status|powersave|performance]`、`augus-mode server --default`。
- **灵动岛 `augus-island`**：桌面顶部正中黑色毛玻璃胶囊（GTK3 + Cairo，208×38 收起 / 500×356 展开，点击穿透形状裁剪）。收起态显示模式徽标（含 Server 的 `SV / Server CLI`）与帧生成/多 Wi-Fi 指示点；展开可一键切换五模式、仅在 Root 模式显示「Root 性能档：省电 / 性能」开关、开关系统级帧生成、调音量、看电量/CPU/内存/链路数，并提供 🔍 搜索 / 🗣️ 语令 / 🚀 应用（Hub）/ ⚙️ 设置 / 🔒 锁屏快捷按钮；右键菜单可直达语令、Frost、Shift、设置、截屏与配置。`augus island [show|hide|toggle|on|off]`，配置 `~/.config/augusos/island.conf`。
- **多 Wi-Fi 聚合 `augus-netd` + `augus-net`**：自动发现 Wi-Fi/有线/USB 网卡并采集 SSID/频段/信道/信号/IP/网关/RTT，支持 `smart|balance|mptcp|failover|turbo`（turbo 仅 Studio）五种策略，生成 nexthop 加权 ECMP/主备路由计划（`augus net plan`；`apply --yes` 才下发），`wifi scan/connect` 走 NetworkManager。单块无线网卡只能连一个 AP，真正多 Wi-Fi 需 ≥2 块无线网卡。
- **系统级帧生成 `augus-framegen`**：系统控制面 + 合成器全屏直通/去垂直同步 + 会话帧节拍环境 + 守护进程全屏检测；`on/off/toggle`、`set quality|balanced|performance`、`multiplier 2-4`，默认仅全屏应用生效。**灵动岛展开卡右侧有「帧生成」开关**，收起态显示绿色 `2x` 指示点。真实中间帧插值最终依赖 GPU 驱动或应用支持，本模块不伪造硬件帧率翻倍。

### 1.5.1 V1.0.0 功能打磨（一）（源码已并入 airootfs）

- **Augus Hub 专属控制面板**：在控制中心内直接切换 Work / Game / Studio / Root / Server（当前模式高亮），Root 模式时额外显示「Root 性能档：省电 / 性能」快捷切换（V1.0.0），开关系统级帧生成并选择 quality / balanced / performance 档位，切换智能/均衡/MPTCP/故障切换/Turbo 网络策略，以及展开/收起灵动岛；同时修掉刷新时重复跑一次 `augus doctor` 的问题。
- **Spotlight 更完整**：新增单实例锁与 `SIGUSR1` 唤醒，重复启动只唤起已有窗口；系统动作改用 `pkexec`，普通用户也能弹出授权；Xfce 骨架配置新增 `Super+Space` 快捷键。
- **灵动岛修复与补全**：新增「搜索」快捷按钮；修复「截屏」按钮调用不存在的 `augus capture screenshot`，改为已预装的 `xfce4-screenshooter`。

### 1.5.2 V1.0.0 性能与 UI 升级（源码已并入 airootfs）

- **系统品牌统一**：显示名称统一为 **Augus OS 27 January**，覆盖 `os-release`、`lsb-release`、GRUB 菜单、Calamares 安装器、欢迎中心、Hub、欢迎横幅、桌面入口与 README/目标书。
- **灵动岛性能**：非 Root 模式空闲时不再 60ms 重绘，仅窗口动画和 Root 红色呼吸描边触发绘制；收起态跳过全部控件刷新与 `pactl` 子进程轮询，电源状态改为 4 秒节流。
- **守护进程降耗**：`augus-framegen-daemon` 在帧生成关闭时完全不调用 `xprop`，状态无变化不写 `active.json`；`augus-mode-guard` 仅在状态变化或 30 秒心跳时写盘；`augus-netd` 默认轮询间隔调至 10 秒。
- **Spotlight 索引缓存**：`.desktop` 应用列表只在目录 mtime 变化或 60 秒后重扫，连续打字查询耗时从重复文件扫描降为内存匹配；新增中文 Comment/Keywords 搜索和匹配排序。
- **UI 美化**：灵动岛增加模式色液态玻璃染色、顶部高光、玻璃渐变徽标、CPU / 内存渐变仪表条；Hub 增加渐变面板、版本徽章、自定义 Switch 与圆角下拉框；Spotlight 改为 680×460 玻璃面板，带品牌搜索栏、应用/动作图标、双行结果与底部快捷键提示。

### 1.5.3 V1.0.0 模式扩展（源码已并入 airootfs）

- **Root 模式性能档**：`root.conf` 改为 `[power.powersave]` / `[power.performance]` 双档；`augus-mode power status|powersave|performance` + `augus mode power ...` 可即时切换，状态写入 `state.json` 的 `power_profile` / `power_label` / `power_profiles`，选择同时落到 `/run/augusos/mode/power` 和 `/etc/augusos/root-power.conf`，下次进入 Root 自动沿用。
- **Server 第五模式**：新增 `etc/augusos/modes/server.conf`；模式引擎新增 `headless=true` 处理：快照原默认 target、安装显示管理器 headless drop-in 与 `/etc/augusos/headless.lock`、切 `multi-user.target`、延迟 1.2 秒 isolate（先写完状态再关图形会话）；退出 Server 时自动清锁、`daemon-reload`、恢复原 target 并拉起 `display-manager.service`。`augus-mode-guard` 不会对 Server 做 AC 降级。
- **入口覆盖**：灵动岛五按钮 + Root 性能档行；Augus Hub 五模式按钮 + Root 性能档行；Spotlight 增加 Server 与 Root 性能档动作；`augus` 命令中心支持 `mode server|sv` 和 `mode power`；`augus doctor` 识别 Server 与 Root 当前性能档；BIOS/UEFI 启动菜单增加 Server 纯命令行入口。

### 1.5.4 V1.0.0 快捷指令与快速使用（源码已并入 airootfs）

- **Augus 快捷指令（类 macOS 快捷指令）**：新增 `augus-shortcuts` CLI 与 `augus-shortcuts-gui`（GTK3 液态玻璃界面，WMClass `AugusOS-Shortcuts`）。数据保存在 `~/.config/augusos/shortcuts/shortcuts.json`，内置 5 条示例（专注工作 / 游戏加速 / 夜色玻璃 / 快速截图 / 问候输入）。支持 **19 种动作块**：切换五模式、帧生成开关与档位、Liquid Glass 主题、多链路网络策略、灵动岛、打开应用 / 网址 / 文件、Shell 命令、桌面通知、询问输入、设置变量、等待、音量、屏幕亮度、截屏、锁屏、嵌套运行其他快捷指令；支持 `{{变量}}` 模板、运行输入弹窗、嵌套最多 5 层、dry-run、JSON 导入导出，以及给快捷指令绑定 Xfce 全局快捷键（实时会话走 `xfconf-query`，否则回写 `xfce4-keyboard-shortcuts.xml`，重新登录后生效）。CLI：`augus-shortcuts list|show|run|import|export|delete|seed|bind|last|types|gui`，命令中心入口 `augus shortcuts ...`。
- **AUGUS 快速使用（兼容 Windows / macOS 快捷键）**：新增 `augus-quickuse` CLI、`augus-quickuse-gui`（GTK3 液态玻璃界面，WMClass `AugusOS-QuickUse`）与 X11 动作助手 `augus-quickuse-helper`。三套系统级键位方案（含共享的 `Super+Shift+Y` 打开 Augus 语令）：**Windows 兼容 17 项**（Win+E/D/R/S/I/A/L、Ctrl+Shift+Esc、Win+方向键平铺/最大化、Win+Tab 等）、**macOS 兼容 14 项**（Cmd+Space/Q/W/M/H/`,`、Shift+3/4/5 截图、Ctrl+Cmd+Q 锁屏等）、**Augus 原生 7 项**；Win / Cmd 均映射为 `Super`。切换方案时先清理全部受管键位再写入新方案，状态记录在 `~/.config/augusos/quickuse/state.json`。助手实现 23 个动作（文件管理器、显示桌面切换、聚焦搜索、应用库/控制中心、Augus 设置、语令、Frost、Shift、任务管理器、锁屏、fcitx5 中英切换、关闭/最小化/最大化/左右半屏平铺窗口、全屏/区域/工具截图、Alt+Tab 切换器等）；GUI 提供键帽速查卡片（可点击执行、可搜索）、22 个带 emoji 标志的快速动作网格和方案一键切换；新增 `Super+Shift+Y` 打开 Augus 语令。CLI：`augus-quickuse status|use windows|macos|augus|list|run <动作>|profiles|open`，命令中心入口 `augus quickuse ...`。
- **入口与集成**：新增桌面入口 `augusos-shortcuts.desktop` / `augusos-quickuse.desktop`、Plank Dock 第 13/14 项；全尺寸 `augusos-shortcuts` / `augusos-quickuse` 图标从主徽标派生；Xfce 骨架快捷键新增 `Super+Shift+K` 打开快捷指令、`Super+Shift+U` 打开 AUGUS 快速使用；`augus help` 与子命令已接入 `shortcuts` / `quickuse`。
- **验证**：`shortcuts_engine` 真实执行测试（input → setvar → shell → notify、嵌套快捷指令、dry-run、绑定/清除热点、删除后 reseed）通过；`keymap_engine` 在隔离目录下验证三方案切换与 XML 清理/写入通过；`augus-quickuse-helper` 以伪造的 `xdotool/xprop/wmctrl/fcitx5-remote/xfce4-screenshooter` 逐项验证 16 个动作调用通过；两个 GTK 界面在无头 GTK stub 下验证列表/搜索/新建/编辑/排序/删除/运行/导出导入/绑定快捷键/方案切换/动作回调通过；`py_compile` 与 `bash -n` 通过。真实 Xfce/X11 会话中的渲染与 xfconf 即时生效仍待 ISO 实机验证。

### 1.5.5 V1.0.0 区域模拟（本机环境模拟 + 可选真实出口模式）

- **定位与规则**：新增 `augus-region` CLI、`augus-region-gui`（GTK3 液态玻璃界面，WMClass `AugusOS-Region`）、`region_engine.py` 与 `etc/augusos/region/regions.json`。基础地区（`origin`）为中国大陆时不启用区域模拟；基础地区改为中国香港或其他非中国大陆地区后，可选择目标地区与详细城市启用模拟（例如基础地区选中国香港 → 模拟美国洛杉矶）。分两层能力：**本机环境模拟**（默认，不代理流量）与**真实出口模式**（可选，需外部节点，改变出口 IP）。详见下文“真实出口模式”。
- **可选地区与城市**：内置 **44 个可选地区、121 个城市**（另有 `overseas` 基础地区标记）：中国大陆 4（北京/上海/深圳/广州）、中国香港 5（中环/尖沙咀/旺角/沙田/荃湾）、美国 10（纽约/洛杉矶/旧金山/芝加哥/西雅图/迈阿密/达拉斯/波士顿/华盛顿特区/檀香山）、日本 5（东京/大阪/京都/札幌/福冈）、英国 3、德国 4、法国 3、加拿大 3、澳大利亚 4、韩国 3、中国台湾 3、新加坡 1，以及荷兰、意大利、西班牙、俄罗斯、印度、巴西、墨西哥、土耳其、阿联酋、泰国、越南、马来西亚、印度尼西亚、菲律宾、新西兰、爱尔兰、瑞士、瑞典、挪威、波兰、南非、阿根廷、智利、埃及、以色列、葡萄牙、希腊、捷克、奥地利、比利时、丹麦、芬兰等 32 个地区（各 2~3 个主要城市）。支持常见别名：`uk`→`gb`、`usa`→`us`、`nyc`/`la`/`sf`、`bangalore`→`bengaluru`、`hcmc`→`ho-chi-minh-city` 等；所有城市 IP 均为 RFC 5737 文档保留地址且互不重复。
- **本机模拟内容**：按所选城市/地区生成并应用画像——时区 `TZ`、语言与区域格式（`LANG` / `LC_TIME` / `LC_NUMERIC` / `LC_MONETARY` / `LC_MEASUREMENT`，本机未生成对应 locale 时仅写入提示环境变量而不破坏原语言）、货币与货币符号、日期格式、度量制、精确经纬度，并生成 `~/.config/augusos/region/env.sh`、`geo.json` 与独立 Firefox 模拟配置（`geo.provider.network.url` 指向本机 `http://127.0.0.1:8756/v1/geolocate`）。
- **本机定位模拟服务**：`augus-region serve` 在 `127.0.0.1:8756` 提供 `GET /geo`、`/geolocate`、`/v1/geolocate`、`/json`、`/ip`、`/health`，支持 Mozilla / Google Geolocation 返回格式与通用地理 JSON；后台服务**动态读取最新状态**，切换城市无需重启端口；`augus-region browser` 自动确保服务运行并用独立 Firefox profile 打开模拟坐标地图；`augus-region use` 自动拉起后台服务。
- **真实出口模式（Genuine Egress，V1.0.0 新增）**：通过**外部节点**真正改变程序/系统出口 IP，支持五类：
  - `socks5 <host:port>`（无认证或用户名/密码）、`http <host:port>`（HTTP 代理；HTTPS 走 CONNECT 隧道，可选 Basic 认证）；
  - `ssh <user@host>`（启动 `ssh -N -D 127.0.0.1:<local_port>` 动态 SOCKS5 隧道；可选 `--ssh-port`、`--identity`、`--local-port`）；
  - `wireguard /绝对路径/wg.conf`、`openvpn /绝对路径/client.ovpn`（系统级隧道，**需要 root 权限**；WireGuard 调 `wg-quick up/down`，OpenVPN 以守护进程启动并写 pid 文件）。镜像包列表已加入 `wireguard-tools`、`openvpn`（`openssh-client` 原本已在）。
  - 配置命令示例：
    ```bash
    augus-region egress set socks5 127.0.0.1:1080 --country US --username u --password-file ~/.proxy.pass --up
    augus-region egress set http 127.0.0.1:8080 --country US --up
    augus-region egress set ssh user@us-host --country US --ssh-port 22 --up
    augus-region egress set wireguard /etc/wireguard/us.conf --country US --city 洛杉矶 --killswitch --auto-reconnect --up   # sudo
    augus-region egress set openvpn /etc/openvpn/us.ovpn --country US --city 洛杉矶 --killswitch --up                     # sudo
    augus-region egress status | verify | doctor | down | clear
    augus-region egress profile save home-us | list | use home-us [--up] | delete home-us
    augus-region egress watchdog on [--interval 20] | off | status
    ```
    `egress` 目标国别未传 `--country` 时默认取当前模拟档案地区，否则默认 `US`；配置保存到 `~/.config/augusos/region/egress.json`（chmod 600），运行态 `egress-runtime.json`（600）、日志 `egress.log`，状态输出只显示 `credentials_saved` 布尔值、不回显密码。`egress clear` 在运行中会拒绝，须先 `down`。
  - **目标城市级校验（第二轮）**：`--city` 支持中文名/英文名/城市 id/`auto`；启动与每次 `verify` 都会从出口 IP 接口取 `city` 并与目标城市比对，接口未返回城市或城市不匹配均按失败关闭拒绝（不再只校验国家）。模拟档案与真实出口目标国别/城市不一致时，`use`/`run`/`browser` 前门禁直接拒绝。
  - **多节点档案（第二轮）**：`egress profile save/list/use/delete` 把当前节点（含凭据快照、国家、城市、Kill-Switch、自动重连设置）保存到 `~/.config/augusos/region/egress-profiles/<name>.json`（目录 700、文件 600）；列表只显示脱敏字段并标记当前生效档案（`active`），`use --up` 载入并立即启动校验。
  - **nftables Kill-Switch（第二轮，仅 WireGuard/OpenVPN）**：`--killswitch` 在拉起系统级隧道后、在线校验前安装独立表 `inet augus_egress`，`output` 链 `policy drop`，仅放行 `lo`、已建立/相关连接、DHCP、隧道接口与节点 endpoint IP/端口/协议；校验失败、`egress down` 或停止模拟时自动移除；若移除失败则保留运行态并标记 `tunnel_stopped` 供手动 `down` 重试，不会假装已停止。SOCKS5/HTTP/SSH 属按应用代理，配置 Kill-Switch 会被明确拒绝。
  - **断线守护与自动停机（第二轮）**：`egress watchdog on` 启动后台 `augus-region-egressd`（默认 20 秒检查，默认 120 秒在线复验），发现运行进程/隧道/端口失联自动 `start_egress` 重连并重新校验；周期复验失败调用 `recheck_egress(stop_on_fail=True)` 自动停止真实出口（移除 Kill-Switch、保留守护配置等待下轮重连），`run`/`browser` 立即 fail-closed。`egress verify` 也改为失败即自动停机。`egress set --auto-reconnect --up` 或在节点配置窗口勾选「断线自动重连」可同步开启守护。
  - **节点体检（第二轮）**：`egress doctor [--offline] [--json]` 在线校验出口 IP/国家/城市/机构/延迟，并按防护等级给出 A（系统级隧道 + Kill-Switch 已激活）/ B+（系统级隧道无 Kill-Switch）/ B（按应用代理）/ D（未通过校验）与警告、改进建议；只读，不停隧道。
  - **启动前在线校验与自动回滚**：`egress up` 启动前清理旧运行态，拉起代理/隧道后经该出口请求公网 IP/归属国校验接口（默认 `ipinfo.io` / `ifconfig.co` / `ipapi.co` / `ipwho.is`，可用 `AUGUS_REGION_EGRESS_CHECK_URL` 覆盖），要求返回**公网 IP** 且国家代码/英文国名匹配目标国；任一失败立即停止进程/隧道（以及 `wg-quick down`）并清除运行态，不会留下“看似生效”的状态；若连清理也失败，保留标记为未通过校验的运行态并提示手动 `egress down`。模拟切换（`use`）时若已配置并启用真实出口，会自动先启动并校验，目标国别不一致则失败关闭且不写模拟状态。
  - **失败关闭（不静默回退直连）**：`augus-region run -- <命令>` 与 `augus-region browser` 在已配置并启用真实出口时，会先检查出口进程健康、最近校验通过且国别与当前模拟地区一致，否则拒绝启动（`run` 退出码 2），不会偷偷走直连；运行中 `egress verify` 不通过会写入运行态，后续 `run`/`browser` 同样拒绝。启用期间 `env.sh`（600）导出 `ALL_PROXY/HTTP_PROXY/HTTPS_PROXY/NO_PROXY`（含小写）与 `AUGUS_REGION_EGRESS*` 标记（SOCKS5 用 `socks5h://` 远程 DNS）；模拟 Firefox 自动写入对应代理设置、`network.proxy.failover_direct=false`、关闭 WebRTC、DNS 预取/预测，停止时重置 `network.proxy.type=0`；`augus-region env` / `run` 同步注入；`status` / `verify` 展示真实出口状态与最近校验结果。非 root 用户使用 WireGuard/OpenVPN 会明确报错，不会篡改系统网络（测试钩子 `AUGUS_REGION_TEST_ALLOW_NONROOT=1` 仅用于隔离测试）。
  - **GUI**：右侧“真实出口模式”区显示配置/运行/校验状态、目标国家/城市、出口 IP/城市/机构、Kill-Switch 与断线守护状态，提供「▶ 启动真实出口」「■ 停止」「校验出口」「⚙ 配置节点」「🩺 节点体检」「🛡 断线守护」按钮与「节点档案」下拉载入；「⚙ 配置节点」打开 `NodeConfigWindow`（五类节点、端点、国家、城市、代理用户名/密码、SSH 端口/私钥/本地端口、Kill-Switch、自动重连、保存为档案），保存后可仅保存或保存并启动校验。校验失败自动停止并写入日志。
- **CLI 总览**：`augus-region status | regions | cities <地区> | origin [地区|auto] | use <地区> [城市] [--system] [--no-server] | off [--stop-server] | whereami | env [--json] | geo | verify [--online] [--json] | run -- <命令> | serve [--port] | browser [--url] | egress <status|set|up|down|verify|doctor|profile|watchdog|clear> | gui`；命令中心入口 `augus region ...`。未启用真实出口时，`run` 只给单个子进程注入 `TZ` / locale / `AUGUS_*` 环境变量；`verify --online` 在无真实出口配置时对比真实公网出口 IP 并提示“与模拟文档地址不同是预期结果”，配置真实出口后改为经真实出口重新校验目标国别/城市。
- **系统时区安全回滚**：`--system` 以 root 尝试 `timedatectl set-timezone`（失败时回退 `/etc/localtime` 软链），在 `state.json` 记录 `original_timezone`；切换目标若继续 `--system` 不覆盖原始时区，不带 `--system` 切换或 `off`/停止模拟时自动恢复原时区；非 root 或失败时明确标注未修改系统时区。`off` 会同时停止真实出口并撤销代理环境文件与 Firefox 代理设置。
- **图形应用**：顶部基础地区选择（改回中国大陆会自动禁用并停止模拟），目标地区/城市联动并支持恢复时同步当前生效档案，实时画像预览（时区、语言、坐标、货币、模拟 IP），开始/停止（运行中切换城市会同步更新本机定位服务返回的经纬度）、启动模拟 Firefox、运行本机验证、真实出口启停/校验、运行日志与接口说明。
- **集成**：Augus Hub 新增「Augus 区域模拟 / 快捷指令 / 快速使用 / Spotlight」快速入口；Spotlight 系统动作可搜索并打开区域模拟、快捷指令、快速使用；欢迎中心新增对应卡片；`augus` 命令中心 `region` 子命令接入 `run` / `verify`。
- **诚实边界（必须保留）**：
  1. **没有外部节点就不可能改变公网出口 IP**：默认本机模拟只改变时区/语言/坐标/定位 API，`simulated_ip` 是 RFC 5737 文档地址（不可路由）；远端按真实 TCP 源地址判断时仍看到你的真实运营商 IP。真实出口模式必须由你提供合法可用的代理/SSH/WireGuard/OpenVPN 节点；本系统不内置任何免费节点/Tor/第三方代理服务。
  2. **SOCKS5 / HTTP / SSH 是按应用代理，不是全局 VPN**：只对 `augus-region run` 启动的程序、模拟 Firefox（以及主动读取代理环境变量的程序）生效；没走 `run`、未配代理的终端/其他浏览器/系统服务仍会直连。需要全系统流量走节点时使用 WireGuard/OpenVPN（需 root）。
  3. **Kill-Switch 仅覆盖 WireGuard/OpenVPN 系统级隧道，且真实 nftables 未实测**：`--killswitch` 使用 nftables 表 `inet augus_egress`（默认拒绝非隧道出站，仅放行 lo、已建立连接、DHCP、隧道接口与节点端点）；但本轮只在隔离测试中用 fake `nft` 验证规则生成/安装/移除/失败回滚，**未在真机 root + 真实 nftables + 真实美国节点上验证路由、DNS 与 IPv6 泄漏**。SOCKS5/HTTP/SSH 是按应用代理，仍无系统级防火墙隔离，其他程序可直连原 IP；系统级隧道仍应配合节点侧 DNS 与 IPv6 策略。
  4. 浏览器指纹、Cookie、登录账号地区、支付方式、时区/语言与节点信誉仍可能被网站用于地区判定；真实出口不保证绕过流媒体/账号风控，也不保证访问任何受限内容；请遵守当地法律法规与网站服务条款，风险与账号责任由使用者承担。
  5. **未接入真实美国节点实测**：两轮共 20 项测试（10 项基础 + 10 项进阶）均基于本机 mock HTTP/HTTPS Geo 服务、mock SOCKS5/HTTP 代理、fake `ssh`/`wg-quick`/`openvpn`/`nft` 命令，验证了完整链路、城市校验、档案、Kill-Switch 规则、自动停机、体检、断线守护与 GUI/Lingo；真实公网节点、真实 `ipinfo/ifconfig` 接口、真实 root WireGuard/OpenVPN 路由与真实 nftables/DNS/IPv6 泄漏、真实 Xfce/X11 渲染与最终 ISO 均未实测。Firefox 代理认证不自动注入凭据（遇认证代理会弹框）；`egress.json` 与节点档案中凭据为本地 600 文件明文保存，请保护账户权限。
- **验证**：旧本机模拟实测通过：中国大陆基础地区拒绝模拟（退出码 2）、中国香港基础地区模拟美国洛杉矶/日本东京成功、**运行中直接切换日本→美国后 `/v1/geolocate` 返回新城市坐标**、`env.sh`/`geo.json`/`user.js` 正确生成、`verify` 全项通过、`verify --online` 正确显示真实出口 IP 与模拟地址不同、`run --no-server -- python3 -c ...` 正确注入 `TZ`/`AUGUS_REGION_CITY`/`AUGUS_SIMULATED_IP`、`off` 后 HTTPS/geo 端点返回 404、Firefox user.js 关闭地理定位、`--stop-server` 后端口关闭；时区应用/切换/停止/失败路径用 mock 验证通过；GTK3 界面在无头 stub 下验证门禁切换、城市联动、预览更新、运行中改城市同步服务端点、新窗口恢复生效档案、验证按钮与停止清理全部通过。**真实出口 10 项基础隔离测试通过**（`tests/region/test_egress.py`）：无出口配置的旧行为、SOCKS5 认证全链路+env/Firefox/verify/stop 回滚、错误国家失败关闭、HTTP 代理认证、fake SSH 隧道、WireGuard root 门禁+fake 上下线+system-tunnel scope、fake OpenVPN daemon、CLI 全流程与失败关闭 `run`、本地 TLS HTTPS Geo 经 SOCKS5 与 HTTP CONNECT 校验、GTK stub 界面初始化。**第二轮 10 项进阶测试通过**（`tests/region/test_egress_advanced.py`，可用 `tests/region/run_all.sh` 汇总运行）：WireGuard Kill-Switch 规则安装/停用移除/删除失败可重试、Kill-Switch 应用失败回滚、城市校验不匹配/缺城市/匹配与档案城市门禁、节点档案私有权限/脱敏/切换/删除、运行中复验失败自动停机、节点体检分级与告警、断线守护周期复验/断线重连/复验失败停机/守护脚本启停、CLI `--city/--up/--auto-reconnect/doctor/profile/watchdog` 全流程、GUI 新控件与节点配置窗口保存、Lingo 真实出口语令解析。Breathe 36 项基线回归仍全部通过。真实 Xfce/X11 渲染、真实节点与 Firefox 实机访问仍待 ISO 实机验证。

### 1.5.6 V1.0.0 全应用质量修复

- **修复致命启动崩溃**：`augus-island` 与 `augus-spotlight` 的 CSS 加载把 `b"""..."""`（bytes）再次 `.encode()`，在 Python 3 必然抛 `AttributeError: 'bytes' object has no attribute 'encode'`；已去掉多余的 `.encode()`，并用无头 GTK stub 实测两个主窗口可初始化（灵动岛、Spotlight 搜索与计算器/新增系统动作正常）。
- **Spotlight 桌面入口补全**：`augusos-spotlight.desktop` 原先缺少 `Icon`、中文名、`Comment[zh_CN]`、`Keywords`、`StartupNotify`、`StartupWMClass`；已补齐并设置窗口 WMClass，系统动作新增区域模拟/快捷指令/快速使用。
- **Hub / 欢迎中心入口补齐**：Hub 增加应用快捷入口行与版本脚注；欢迎中心增加区域模拟、快捷指令、快速使用三张卡片并扩大默认窗口避免 3 行卡片拥挤。
- **状态信息补全**：`augus status` 增加版本行 `Augus OS 27 January · V1.0.0`；`augus-region` 帮助与 `augus help` 同步列出 `verify` / `run` / 44 个可选地区 121 城市。
- **无头验证**：`augus-hub`、`augusos-welcome`、`augus-shortcuts-gui`、`augus-quickuse-gui`、`augus-region-gui`、`augus-spotlight`、`augus-island` 均在 GTK stub 下完成导入/实例化或核心逻辑测试；仍需真实 Xfce/X11 实机点验。

### 1.5.7 V1.0.0 首次启动设置向导与 AI 助手配置

- **六步设置向导 `augus-setup`**（GTK3，WMClass `AugusOS-Setup`，1040×740）：首次登录约 3 秒后自动弹出（`augusos-session-init` 检测无 `first-run-done`/`setup-complete` 时启动 `augus-setup --first-run`），左侧 6 步进度 + 右侧 Stack 页面：
  1. **语言**：简体中文 `zh_CN` / English `en_US`，写入 `~/.config/augusos/locale.conf`；root 下调用 `update-locale`，普通用户完成页提示 `sudo update-locale LANG=…`。
  2. **国家与地区**：列出 `region_engine` 的 44 个可选地区（代表城市/时区/locale/货币/城市数），调用 `region_engine.set_origin()`；中国大陆不启用区域模拟，非大陆可后续在「Augus 区域模拟」里选目标城市；界面明确“默认仅本机环境模拟，不改变公网出口 IP；真实出口需在区域模拟中配置外部节点”。
  3. **AI 智能助手（可选）**：开关默认关闭；打开后填 API Key（隐藏输入）、Base URL（默认 `https://api.openai.com/v1`）、模型（默认 `gpt-4o-mini`）；启用时无 Key 阻止下一步并提示；已启用后重跑向导可留空 Key 沿用旧密钥；关闭开关会恢复启用前 OpenCode 配置。
  4. **默认模式**：Work / Game / Studio / Root / Server 五项及说明，调用 `augus-mode default <模式>`（失败尝试 `pkexec`，仍失败给出 sudo 命令）。
  5. **用户许可**：滚动展示《Augus OS 27 January 用户许可协议（V1.0.0）》全文，必须打开同意开关才能继续；写入 `license-accepted.json`（含 `accepted_at`/`license_sha256`）与 `setup.json`。
  6. **完成页**：设置摘要、应用结果、开源地址、9 类内置软件清单与教程路径；点击完成写 `first-run-done`/`setup-complete` 并打开欢迎中心。开源地址从 `/etc/augusos/about.json` 的 `open_source_url` 读取，指向公开仓库 **<https://github.com/2cn79nfpnb-png/augusos>**（GPL-2.0）。
- **AI 配置助手 `augus-ai`**：`status [--json]` / `enable [--api-key|AUGUS_AI_API_KEY] [--base-url] [--model] [--keep-existing-key]` / `disable` / `test [--online]`。首次启用前把 `~/.config/opencode/opencode.json` 备份为 `opencode.json.pre-augus-ai.bak`，在配置中增加 provider `augus`（`@ai-sdk/openai-compatible`）并把 `model` 改为 `augus/<模型>`；配置与 `ai.json` 均 600，`ai.json` 不保存明文 Key，状态与测试输出不回显完整 Key；停用恢复备份并删除备份。
- **入口**：`augusos-setup.desktop`（设置菜单「Augus 初始设置」）、`augus setup ...`、`augus ai ...`；`augusos-session-init` 首启优先向导（向导缺失时回退欢迎中心）。
- **教程**：`AugusOS_安装后设置教程.txt`（并安装到 `/usr/share/doc/augusos/`），含六步逐步说明、实际写入文件、AI API 示例、模式表、许可全文、开源地址如实说明、内置软件完整清单、常见问题与诚实边界。
- **验证**：GTK stub 逻辑测试覆盖 7 个 Stack 页面、AI 无 Key 阻止、启用后保留旧 Key、停用恢复原配置、44 地区选择、默认模式写入、许可记录、完成页内容与完成标记；`augus-ai` 隔离实测启用/保留密钥/状态/测试/停用恢复均通过；真实 Xfce 会话与最终 ISO 尚未人工点验。

### 1.5.8 V1.0.0 新主轴：Augus Frost · Augus Shift · Augus 语令 · 统一设置 · Emoji 标志

- **❄️ Augus Frost 冰封窗口**（`frost_engine.py` + `augus-frost` + `augus-frost-gui`，WMClass `AugusOS-Frost`）：把目标进程及其整棵子进程树放进 cgroup v2 `augus-freeze/<id>`，写 `cgroup.freeze=1`，再尝试通过 `memory.reclaim` 把匿名内存换出到 swap；状态文件记录 `memory.current` / `memory.swap.current` 前后差值与真实 `freed_bytes`。**没有可写 cgroup/swap 时自动回退为 SIGSTOP/SIGCONT**，并在界面与 `notes` 中明确标注“仅暂停，未释放 RAM”，绝不把暂停宣传成释放内存。X11 下通过 `xdotool` 查找窗口、取消映射原窗口并弹出灰色占位 `GhostWindow`（点击「🔥 解冻并恢复窗口」调用 `thaw`）；`augus-frost freeze --pid/--title --json`、`list`、`thaw`、`status`、`gui --ghost <id>`。保护 PID≤1、自身/祖先进程、其他用户进程（非 root）与 systemd/Xorg/WM/桌面等关键进程。**边界**：共享库、GPU 显存、共享内存不会随进程匿名页一起释放；无 swap 时无法释放 RAM；网络/音频/文件锁在冻结期间可能超时或断开；不使用 CRIU 等对任意图形程序不可靠的硬序列化。
- **⚡ Augus Shift 异构任务调度**（`shift_engine.py` + `augus-shift` + `augus-shift-gui`，WMClass `AugusOS-Shift`）：先对任务做画像（数据规模、并行度、分支规则度、算术强度、传输代价），再决定 CPU/GPU 后端。内置 3 个**真实执行**的负载：`hash`（SHA-256 批处理，仅 CPU 后端 → 长而规则任务留在 CPU）、`matmul`（规则并行矩阵，仅在检测到 PyTorch + CUDA 时尝试 GPU；小矩阵或无 GPU 回退 CPU）、`textindex`（分支/随机访问文本索引 → CPU 更合适）。支持 `augus-shift analyze|run|bench|status|list|gui`，每次运行记录真实耗时、决策理由与 GPU 可用性（`~/.config/augusos/shift/state.json`）。**不做**“GPU 模拟 CPU”的通用指令翻译：SIMT 线程模型、分支发散、PCIe 搬运与解释器开销会让它极慢且不通用；本模块只对具备双后端的负载做 CPU↔GPU 调度，GPU 不可用时如实回退并写明原因。
- **🗣️ Augus 语令**（`lingo_engine.py` + `augus-lingo` + `augus-lingo-gui`，WMClass `AugusOS-Lingo`）：本地规则解析中文系统指令（不联网、不调用 API），**先生成预览动作卡，确认后才执行**，并保存执行前快照形成**撤销栈**。支持单动作与多动作（“打开深色模式，然后开启帧生成”）：🎨 主题（浅/深/夜间/自动）、⚙️ 五模式（work/game/studio/root/server 及退出回 work）、🎞️ 帧生成（on/off/toggle）、🌍 区域模拟（地区别名 + 城市匹配，如“模拟日本东京”）、❄️ Frost 冻结/解冻、⚡ Shift 负载与基准、🚀 打开应用。`augus-lingo "指令"` 预览并保存 pending 计划；`confirm [计划ID]` 执行；`cancel` 取消；`run "指令"` 一步预览并执行；`undo [计划ID]` 按相反顺序撤回可撤销动作；`undo-list` / `history` / `status` / `gui`。可撤销：主题、模式、帧生成、区域模拟、冰封（解冻即撤销）；不可撤销：应用启动、Shift 负载、解冻（如实提示）。执行中途失败会停止后续动作，并保留前面已生效动作的撤销记录；重复执行已执行计划会被拒绝。**边界**：它是内置动作的规则解析器，不是任意自然语言理解；模式切换需要管理员权限；区域模拟默认只改本机画像，只有另行配置并启动真实出口节点后才会改变出口 IP。
- **⚙️ Augus 设置中心**（`augus-settings`，WMClass `AugusOS-Settings`）：统一 9 个分区——🎨 外观（浅/深/自动/夜间）、🚀 性能（五模式按钮与当前状态、Shift 基准、Shift 面板、Frost 管理器）、🎞️ 帧生成与 🏝️ 灵动岛开关、🤖 AI 智能助手状态（只显示是否启用/模型/接口，不读取或回显 API Key）、🌍 区域模拟状态与入口、🗣️ 语令/撤销/快捷指令/快速使用/Spotlight、🧩 应用库与设置向导、ℹ️ 关于/开源地址/教程、🛠️ 系统体检。模式切换在图形会话优先走 `pkexec augus-mode set <mode>`（无 polkit/无 DISPLAY 时回退 `augus mode <mode>`）；其余按钮调用对应组件真实命令。`augus settings` 可打开。
- **Emoji 简化标志**：所有桌面入口、Plank Dock、Hub 应用库、欢迎中心、设置向导、Spotlight、灵动岛、AUGUS 快速使用均使用简单表情作标志：🚀 应用库/控制中心 · ⚙️ 设置 · ❄️ Frost · ⚡ Shift · 🗣️ 语令 · 🌍 区域模拟 · 🎞️ 帧生成 · 🏝️ 灵动岛 · 🧩 快捷指令 · ⌨️ 快速使用 · 🎨 外观 · 🤖 AI · 🧭 设置向导 · 🩺 体检 · 🛡️ 防火墙 · 🔄 更新 · 👋 欢迎中心。`fonts-noto-color-emoji` 已在包列表中。
- **集成**：`augus` 命令中心新增 `frost` / `shift` / `lingo` / `settings` 子命令与帮助；新增桌面入口 `augusos-frost.desktop`、`augusos-shift.desktop`、`augusos-lingo.desktop`、`augusos-settings.desktop`；Dock 新增 16–19 项；Spotlight 新增语令/Frost/Shift/设置/应用库动作；灵动岛快捷按钮与右键菜单、欢迎中心 12 张卡片、Hub 第二排应用入口、AUGUS 快速使用（`Super+Shift+Y` 打开语令）与设置向导内置清单同步更新。
- **验证（诚实）**：全量 `py_compile` / `bash -n` 通过；Frost 在当前云主机以 `signal` 后端实际冻结/解冻 `sleep` 子进程（`/proc/<pid>/stat` 状态 `T` → `S`），并用假的 cgroup 目录验证 `cgroup.freeze` 写入与解冻清理；真实 root 可写 cgroup v2 + swap 换出在当前无 root/只读 cgroup 的云主机**未能实测**；Lingo 用假系统命令端到端验证预览/确认/取消/执行/撤销/多动作/部分失败保留撤销/重复执行拒绝与 CLI；Shift 在本机无 CUDA/PyTorch（GPU 不可用）验证 CPU 路径、决策器与 3 个真实负载基准（hash 约 9 ms、textindex 约 0.8 ms、matmul（numpy）约 0.04 ms），GPU 路径未实测；四个新 GTK 界面在无头 GTK stub 下完成初始化与核心回调测试，**真实 Xfce/X11 渲染、真实 Freeze 窗口灰卡、pkexec 授权框与最终 ISO 尚未人工点验**。

### 1.5.9 V1.0.0 Augus Breathe · 呼吸引擎（白盒、可编辑、Root 模式才执行修改）

- **定位**：用户用中文告诉系统哪里不好用（如“优化性能”“开机太慢”“这个主题不好看”“清理磁盘”），系统先只读体检并生成可编辑的修改提案；**只有处于 🔓 Root 模式时才允许执行系统修改**，执行前自动快照、执行后验证，失败自动回滚，用户也可随时手动回滚。版本号仍固定 `V1.0.0`。
- **可编辑文件（用户最终决定权）**：全部保存在 `~/.config/augusos/breathe/`，首次使用从 `/etc/augusos/breathe/` 模板复制，**绝不覆盖用户已有编辑**：
  - `config.json`：`enabled` / `planner`（auto/ai/heuristic）/ `auto_verify` / `keep_snapshots` / `keep_proposals` / `ai_timeout` / `locked_fields`；`require_root_mode` 为硬规则，不能改。
  - `autonomy.json`：自主等级说明（外观/用户配置为 auto，其余系统调优/服务/软件包/破坏性动作均需确认，且都受 Root 门禁约束）。
  - `profile.json`：用户画像（昵称、`preferences`、`dislikes`、`locked_fields`）；AI 规划器会读取并尽量尊重。
  - `prompts/system.md`：AI 规划器系统提示词，可自行修改风格与约束。
  - `rules.d/*.json`：用户规则（关键词命中即把 `then` 动作追加到提案；附带禁用示例，改 `enabled: true` 即生效），格式见 `rules.d/README.txt`。
  - `proposals/<ID>.json`：提案本体（可直接编辑 JSON 增删动作/改参数，再 `apply` 会重新校验）。
- **完整闭环**：`读上下文/体检 → 诊断规划 → 可编辑提案 → 确认/编辑 → （Root 模式）快照 → 执行 → 验证 → 失败自动回滚 / 手动回滚 → 历史与读数记录`。状态与快照在 `~/.local/state/augusos/breathe/`（`snapshots/`、`readings.jsonl`）。
- **双重门禁**：`current_mode()=="root"` **并且** 进程 `euid==0` 才允许 `apply`；普通 Work/Game/Studio/Server 模式下 `request` 仍可生成提案、`apply` 返回 blocked 且保留 `pending` 提案不动系统。门禁不能通过用户配置关闭；`AUGUS_BREATHE_TEST_ALLOW_NONROOT=1` 仅用于隔离测试，不写入任何系统脚本或默认配置。
- **动作白名单**：`theme.set`（写 `~/.config/augusos/theme-mode` 并尽力调用 `augus-theme-engine --set`，验证兼容 day/night 阶段名）、`sysctl.set`（写 `/etc/sysctl.d/99-augus-breathe.conf` 并逐项 `sysctl -w`）、`file.write`（仅允许 `~/.config/augusos/`、`/etc/augusos/`、`/etc/sysctl.d/`、`/etc/systemd/system/`，拒绝 `..`/符号链接/路径逃逸，内容 ≤200KB）、`service.set`（`systemctl enable/disable --now xxx.service`）、`package.set`（`apt-get install/remove -y` 或 `apt-get clean`）、`mode.power`（`augus-mode power powersave|performance`）、`memory.drop_caches`（`sync` + `sysctl -w vm.drop_caches=3`，不结束应用）、`command.run`（argv 数组、不使用 shell，必须 `risk=destructive` 且执行时显式 `--allow-destructive`，可带 `undo_argv`）。每个动作最多标记 `low/medium/high/destructive`。
- **规划器**：`planner=auto` 时优先尝试 AI（读取 `~/.config/augusos/ai.json` 与 OpenCode 配置中的 provider `augus`，调用 OpenAI 兼容 `/chat/completions`，密钥只从既有配置文件读取、不写入提案/日志/输出）；AI 未启用、超时、报错或返回非法 JSON 时回退**本地规则启发式**，并在诊断中写明原因；`--planner heuristic` 强制离线，`--planner ai` 失败时如实报错。本地启发式覆盖：主题/深色/夜间/刺眼、性能/卡顿/掉帧/游戏、耗电/发热、内存、磁盘、网络、开机慢（仅当 `bluetooth.service` 已启用且用户未提蓝牙时提议禁用，可编辑删除）。
- **验证与回滚**：支持 `theme_mode`（兼容 light↔day/dawn、dark↔night/dusk）、`file_contains`、`command_exit_zero`。应用前为每个受影响文件保存备份与权限，服务/软件包/性能档记录原状态，命令记录 `undo_argv`；任何动作失败或验证失败都会按相反顺序自动回滚并置 `failed`/`rolled_back`。手动 `rollback <ID>` 同样恢复；`keep_snapshots` 已写入默认配置，但原型尚未实现旧快照自动清理（见下）；`keep_proposals` 会淘汰旧的已拒绝/已回滚提案。
- **CLI**：`augus-breathe status [--json]`、`init`、`config show|path|get|set [--file profile|config|autonomy]|lock|unlock|edit`、`request "中文" [--apply] [--planner auto|heuristic|ai] [--allow-destructive] [--json]`、`list`、`show <ID>`、`edit <ID>`、`apply <ID> [--allow-destructive]`、`rollback <ID>`、`reject <ID>`、`history`、`report`、`gui`；同时挂到 `augus breathe|呼吸|自适应`。锁定字段（`profile.json` 的 `locked_fields` / `config.json` 的 `locked_fields`）可通过 `config lock <key>` 设置，之后 `config set` 拒绝修改。
- **GUI**（`augus-breathe-gui`，WMClass `AugusOS-Breathe`，GTK3 液态玻璃暗色卡片）：顶部实时显示门禁横幅与系统读数（模式/主题/可用内存/负载/根分区/规划器）；中文输入框 +「🔍 诊断并生成提案」「⚡ 生成并立即执行（仅 Root）」「📂 打开可编辑配置」「🔄 刷新」；提案卡片显示状态/摘要/每个动作及原因/可编辑文件路径，按钮含「📝 编辑」「⚡ 应用（仅 Root）」「🗑️ 拒绝」「↩️ 回滚」；普通模式点击应用会被引擎拒绝并保留 pending。`needs_info` 提案编辑补上动作后也可 apply。
- **集成**：`augus` 命令中心新增 `breathe`；`augus-settings` 从 9 个分区扩为 **10 个分区**（新增「🧬 Augus Breathe · 呼吸引擎」状态/应用/配置目录按钮）；`augus-hub` 新增「🧬 自适应」按钮；`augusos-welcome` 从 12 张卡片扩为 **13 张**（默认窗口 1100×980）；`augus-spotlight` 新增 Breathe 动作；`augus-setup` 内置软件清单新增呼吸引擎分组；新桌面入口 `augusos-breathe.desktop`（共 16 个 `augusos-*.desktop`）与 Dock `20-breathe.dockitem`（共 21 项）；`lingo_engine` 新增 `breathe.request` 意图（“让系统呼吸：优化性能”只生成提案、不直接改系统）与“打开呼吸引擎”应用别名。
- **真实边界（不吹牛）**：
  - 这是**有约束的白盒自适应闭环**，不是让 AI 无约束实时改写内核或自己的代码；AI 不能通过提案修改 Root 门禁、快照与审计护栏，也不能直接执行任意 shell（`command.run` 需显式 `--allow-destructive` 且无 shell）。
  - 未实现“GPU 模拟 CPU / CPU 模拟 GPU”的通用指令翻译（与 Shift 相同原因：不通用且极慢）；Breathe 只做真实读数的保守调优。
  - `memory.drop_caches` 只释放页面缓存，不结束应用、不等于增加内存；无 swap 时无法靠它缓解内存不足。
  - 主题切换在无显示会话下只写模式文件/尽力调用主题引擎；真实 Xfce 外观变化需图形会话。
  - 原型未实现 AI 改自身代码的副本测试/原子替换管线、未实现快照自动清理与多用户隔离；这些在文档中明确列为后续工作。
- **验证（诚实）**：隔离环境用假 `sysctl/systemctl/apt-get/dpkg/augus-mode/augus-theme-engine` 与临时 HOME/配置目录完成 17 项引擎/CLI 测试（默认配置不覆盖用户编辑、普通模式生成提案且 apply 被拦截、Root 门禁 apply 成功写 sysctl+即时应用+快照、手动回滚、主题切换/回滚、用户规则命中、验证失败自动回滚、file.write 白名单/路径逃逸拒绝、command.run 破坏性确认与 undo、配置锁定与 Root 门禁不可关闭、reject/list/show/history/report/edit、耗电/内存/网络/开机启发式、AI 未启用回退、无匹配 needs_info、service/package/mode.power 执行与回滚）；无头 GTK stub 下 Breathe GUI 6 项冒烟通过；Settings 10 分区 / Hub / Welcome 13 卡片 / Spotlight / Lingo / desktop 16 / dock 21 集成测试 8 项通过；本地 mock OpenAI 兼容服务器验证 AI 规划器真实 HTTP 调用、Bearer 鉴权、模型请求、profile 注入、verify 归一化、Root 执行、500/非 JSON 回退与显式 AI 报错 5 项通过。**真实 root 会话、真实 `sysctl`/`systemctl`/`apt-get` 变更、真实 Xvfb/Xfce 渲染、最终 ISO 尚未实测**；云主机非 root、cgroup 只读，不能替代真机验证。

### 1.5.10 V1.0.0 真实出口产品化（第二轮：Kill-Switch / 城市校验 / 节点档案 / 断线守护 / 节点体检）

- **目标**：把第一轮“能配真实节点”升级为可日常使用的“真实出口中心”：支持多节点档案、目标城市级校验、nftables Kill-Switch、断线守护与失败自动停机、节点体检分级、GUI 节点配置窗口，以及 Augus 语令/设置/向导集成；版本号仍固定 `V1.0.0`。
- **新增/变更文件**：`region_engine.py`（大幅扩展）、`augus-region`（新子命令与参数）、新增 `augus-region-egressd`（断线守护进程）、`augus-region-gui`（节点配置窗口 + 新按钮/档案/守护/体检）、`lingo_engine.py`（真实出口语令）、`augus-settings` / `augus-lingo-gui` / `augus-setup` / `augus`（文案与帮助）；新增 `tests/region/test_egress_advanced.py` 与 `tests/region/run_all.sh`。
- **命令速查**：
  - `augus-region egress set <kind> <endpoint> --country <CC> [--city <城市>] [--killswitch] [--auto-reconnect] [--up]`
  - `augus-region egress profile save <名称> | list | use <名称> [--up] | delete <名称>`
  - `augus-region egress doctor [--offline] [--json]`、`watchdog on [--interval 20] | off | status`
  - 语令示例：「启动真实出口」「断开真实出口」「真实出口状态」「校验真实出口」「节点体检」「开启断线守护」「关闭断线守护」。
- **验证（诚实）**：`tests/region/run_all.sh` 共 20 项（10 基础 + 10 进阶）全部 PASS；Breathe 36 项回归全部 PASS；所有改动文件 `py_compile` / `bash -n` 通过。**未实测**：真实美国节点、真实 root WireGuard/OpenVPN 路由、真实 nftables 规则生效、DNS/IPv6 泄漏、真实 Xfce 节点配置窗口渲染、最终 ISO 重打。Kill-Switch 在测试中使用 fake `nft`，不能替代真机防火墙验证；使用前请先在真机确认 `nft list table inet augus_egress` 与出口 IP。

### 1.5.11 V1.0.0 深度整合 Augus RemoteDesk（远程桌面，内置 RemoteDesk for Linux v2.1.0）

- **定位**：把用户仓库 **<https://github.com/2cn79nfpnb-png/RemoteDesk-Linux> v2.1.0** 从“单独的一个服务端仓库”升级为 Augus OS 27 January 的系统级内置远程桌面。版本号仍固定 `V1.0.0`，不升级系统版本号。
- **不是简单塞一个图标，而是全链路整合**：
  - **内置运行时**：`/usr/local/lib/augusos/remotedesk/` 完整内置 `remotedesk_server.py`、`remotedesk` CLI、`web/index.html`、`LICENSE`、`config.example.json`；`/usr/local/bin/remotedesk` 为兼容入口（源码包里的 `remotedesk` 命令照常可用）。
  - **系统命令**：`/usr/local/bin/augus-remote`（`augus remote ...` 同义入口）：`status [--json]`、`start [--no-qr] [--no-pair] [--no-tls] [--no-firewall]`、`stop`、`restart`、`url`、`password [新密码]`、`control on|off|status`、`tls enable|disable|status`、`autostart on|off|status`、`firewall allow|remove|status`、`doctor [--json]`、`logs [-f]`、`gui`。
  - **图形控制中心**：`augus-remote-gui`（GTK3 液态玻璃，WMClass `AugusOS-RemoteDesk`，桌面入口 `augusos-remotedesk.desktop`、Dock 第 22 项 `21-remotedesk.dockitem`、全局快捷键 `Super+Shift+R`）：运行状态与访问地址、密码显隐/重置、启动/停止、复制扫码链接、显示二维码窗口、允许操作 ↔ 只读查看、HTTPS 开关、ufw 端口放行/移除、登录自启、环境自检、当前系统模式提示。
  - **用户可编辑集成策略** `/etc/augusos/remote.conf`：`auto_tls=true`（首次启动自动生成自签 HTTPS/WSS 证书，避免公网 IPv6 明文传密码与画面）、`auto_firewall=true`（启动时若 ufw 已启用，只放行 RemoteDesk 自己的单个 TCP 端口）、`port=8765`（仅首次生成配置时使用）。改策略后重新启动生效；`--no-tls` / `--no-firewall` 可临时跳过。
  - **一键启动的完整准备链**：读取状态 → 拒绝在 Server 纯命令行模式启动（无图形会话可抓屏）→ 首次自动 `remotedesk tls enable`（openssl 自签证书，SAN 含 localhost / 主机名 / 127.0.0.1 / ::1 / 当前全局地址，私钥 0600）→ `ufw allow <port>/tcp comment 'Augus RemoteDesk'`（只放行单端口，幂等；ufw 未安装或未启用则跳过并说明）→ 调用真实 `remotedesk start` 启动抓屏与 Web 服务。TLS 生成失败会失败关闭并提示 `--no-tls` 或装 openssl，不静默降级为明文。
  - **防火墙只读不弹授权框**：Settings / Hub / `status` 查询 ufw 状态时只用 `sudo -n` 或直接读取，不触发 `pkexec` 弹窗；只有用户明确点击启动/放行/移除时才提权（root → `sudo -n` → `pkexec`），避免日常刷新反复弹框。`firewall_status` 解析 `Status: active` 与 `8765/tcp` / `(v6)` ALLOW 行。
  - **登录自启**：`augus-remote autostart on` 写入 `~/.config/autostart/augusos-remotedesk.desktop`（`OnlyShowIn=XFCE;`，`Exec=/usr/local/bin/augus-remote autostart-run`）；登录图形桌面后静默启动，Server 模式/无 DISPLAY 自动跳过；日志写入 `~/.local/state/augusos/remotedesk/autostart.log`，**不记录密码、配对凭证与完整链接中的 `#pair=`**；自启路径不触发防火墙授权弹窗（此前已放行的 ufw 规则持久生效）。
  - **二维码直达**：`status` / 控制中心 / 终端二维码使用 `https://…/#pair=<32位临时配对凭证>`；凭证按 300 秒时间桶 HMAC 生成，服务端接受当前与上一时间桶（约 5–10 分钟），fragment 不随 HTTP 请求发送；控制中心用 `qrencode` 或 Python `qrcode` 生成真实 PNG（600 权限）弹窗显示；`--no-pair` 可关闭配对。
  - **安全边界继承 RemoteDesk 2.1.0**：改密码（≥8 位）使所有旧设备 Cookie 失效；只读查看由服务端丢弃所有输入指令并广播 `locked`；`Origin` 校验、CSP / `X-Frame-Options: DENY` / `nosniff` / `Referrer-Policy` / `no-store`、登录与配对限流、可选 TLS `Secure` Cookie、剪贴板读取（`xclip`/`xsel`/`wl-paste`）等全部保留。
  - **系统入口集成**：
    - `augus` 命令中心：`augus remote|remotedesk|remote-desk|远程桌面 ...`；
    - `augus-settings`：从 10 个分区扩为 **11 个分区**，新增「📱 远程桌面 · Augus RemoteDesk」实时状态 + 打开/启动/只读切换/HTTPS 切换按钮；
    - `augus-hub`：副标题与第二排新增「📱 远程桌面」按钮，快捷摘要追加“远程桌面 运行中/未运行”；
    - `augus-spotlight`：新增打开 RemoteDesk 的系统动作；
    - `augus-island`：底部快捷按钮新增「📱 远程」，右键菜单新增「📱 远程桌面（RemoteDesk）」；
    - `augusos-welcome`：从 13 张卡片扩为 **14 张**（新增📱 Augus RemoteDesk 卡片）；
    - `augus-setup`：完成页内置软件清单从 10 组扩为 **11 组**（新增远程桌面分组，说明 HTTPS/ufw/扫码/只读/配置路径）；
    - `lingo_engine`：新增「打开远程桌面」应用别名（打开控制中心）与四类可预览/确认/撤销的语令意图——「启动远程桌面 / 开启远程控制」「停止远程桌面 / 关闭远程控制」「把远程控制设为只读（只读查看/只读模式）」「把远程控制设为允许操作（恢复操作）」，执行真实调用 `augus-remote`，撤销恢复前状态；预览会明确提示 Server 模式、ufw 提权、自签证书/明文风险；
    - `AUGUS 快速使用`：动作助手与 `keymap_engine` 新增 `remote` 动作（共 23 个快速动作），Xfce 默认键位新增 `Super+Shift+R` 打开控制中心；
    - `packages.jammy` 新增依赖：`python3-xlib`、`xclip`、`openssl`、`qrencode`、`iproute2`（共 373 个唯一包 / 374 条清单）。
- **配置与数据路径**：RemoteDesk 本体配置 `~/.config/remotedesk/config.json`（0600，含密码/secret/TLS 路径/allow_input）、TLS 证书在同目录 `tls/cert.pem` 与 `tls/key.pem`（私钥 0600）、服务状态 `~/.local/state/remotedesk/server.log`、Augus 集成状态 `~/.local/state/augusos/remotedesk/`（`autostart.log`、`qr.png`）、集成策略 `/etc/augusos/remote.conf`（用户可编辑）。
- **验证（诚实）**：新增 `tests/remote/run_all.sh` 共 **14 项全部 PASS**：静态整合（文件/可执行位/策略/依赖包/桌面入口/Dock/快捷键/QuickUse/Lingo）、`status --json` 隔离、可编辑策略（auto_tls/auto_firewall/首次端口）、Server 纯命令行模式拒绝启动、fake ufw 防火墙全流程（未启用跳过/放行/幂等/移除）、GTK stub 控制中心（状态/密码显隐/只读/HTTPS/自启/自检/二维码/复制/模式提示）、Lingo 远程桌面语令（预览→确认→撤销，调用 fake `augus-remote` 接口）、Xvfb + ffmpeg 真实一键启动（自动自签 HTTPS + 自动放行 fake ufw 单端口 + 运行状态 + 自检全通过）、真实 PNG 二维码、真实 HTTPS 自签服务（首页 200、密码登录 Cookie、`/api/info`、`#pair` 配对自动登录、错误凭证 401）、只读即时切换 + HTTPS 运行中切换自动重启、重置密码（≥8 位/运行中重启/旧会话失效提示）、登录自启开关、停止/移除防火墙/登录自启静默启动并写脱敏日志。既有 `tests/breathe/run_all.sh`（36 项）与 `tests/region/run_all.sh`（20 项）回归全部通过；所有改动 Python 文件 `py_compile` 与 shell `bash -n` 通过。
- **真实边界（不吹牛）**：
  - **未在真实 Xfce/Xfce 会话、真实手机浏览器、真实 iOS/Safari 信任自签证书、真实公网 IPv6 入口、真实 ufw/polkit 交互上实测**；当前容器无 PyGObject/GTK，GUI 只在 GTK stub 下验证逻辑，真实渲染需在 Augus OS 实机点验。
  - ufw 与私钥/证书路径在隔离测试中使用 fake `ufw` 与临时 HOME；真实 ufw 规则需在真机用 `sudo ufw status` 确认；`auto_tls` 生成的自签证书浏览器会提示不安全，需手动「高级 → 继续访问」或自行安装/信任证书（未加 HSTS，避免意外锁死）。
  - 二维码配对凭证在同一 300 秒时间桶内可重复使用（上游 2.1.0 设计），不是一次性；请勿截图分享；登出只清当前浏览器 Cookie，彻底失效请重置密码。
  - RemoteDesk 只支持图形 X11 会话（Xorg / XWayland），Server 纯命令行模式无法抓屏；纯 Wayland 后端需 `grim` 且输入注入不支持（推荐 Xorg 会话）；Root 无护栏模式下运行远程桌面会在界面与自检中明确警告。
  - **尚未重打 ISO**；GitHub Actions / 仓库发布状态不在本次本地验证范围；最终 ISO 内的 `packages.jammy` 安装、`customize_airootfs.sh` 后文件权限与真实桌面启动链仍待在真机/构建环境验证。

### 1.6 安全基线（默认加固）

- `ufw` 默认 **拒绝全部入站**，仅放行必要出站
- **AppArmor** 启用，对浏览器、LibreOffice 等强制访问控制
- **unattended-upgrades** 自动打安全补丁（Live 环境会后台静默禁用，安装到硬盘后生效）
- polkit 规则让 `augus` 用户组可以免密执行安装器/修复工具（Live 体验优先），服务器场景建议移除 `50-augusos-admin.pkla`
- `root` 与 `augus` 均设置密码，LightDM 自动登录仅作用于 Live 镜像

---

## 2. 内置应用一览（发行版该有的，一个不少）

- **Augus 自研应用（V1.0.0 全量）**：❄️ Augus Frost 冰封窗口 · ⚡ Augus Shift 异构任务调度 · 🗣️ Augus 语令 · 🧬 Augus Breathe 呼吸引擎 · 📱 Augus RemoteDesk 远程桌面 · ⚙️ Augus 设置 · 🚀 Augus Hub 应用库与控制中心 · 👋 欢迎中心 · 🏝️ 灵动岛 · 🧩 快捷指令 · ⌨️ AUGUS 快速使用 · 🌍 区域模拟 · 🎨 主题引擎 · 🧭 首次设置向导 · 🤖 OpenCode AI 编程助手。

| 类别 | 应用 |
|---|---|
| 浏览器 | Firefox（Mozilla 官方 zh-CN 版，安装到 `/opt/firefox`，非 snap） |
| 办公 | LibreOffice Writer / Calc / Impress / Draw / Math / Base（中文界面、Colibre 图标） |
| 文本 | 文本编辑器（GNOME Text Editor）、Mousepad、Vim、Nano |
| 文件 | Thunar（归档插件、卷管理、Tumbler 缩略图）、Engrampa、Xarchiver |
| 终端 | Xfce Terminal（半透明玻璃皮肤）、xterm、Tmux |
| 图形 | GIMP（含插件）、Inkscape、Drawing、ImageMagick、Shotwell、eog / Ristretto、Cheese |
| 影音 | VLC、mpv、SMPlayer、Rhythmbox、Parole、Audacious、QuodLibet、ffmpeg + GStreamer 全编解码 |
| 通讯/传输 | FileZilla、Remmina（RDP/VNC）、Transmission、Deluge、yt-dlp |
| 系统工具 | Synaptic、GDebi、Timeshift、GParted、GNOME Disks、Baobab、GNOME Usage、Deja Dup、Seahorse、btop、htop、neofetch、nmtui、gnome-system-monitor |
| 日历/工具 | GNOME Calendar、Clocks、Weather、Calculator、Characters、Font Viewer、Logs、Maps |
| 输入法 | fcitx5 + 拼音 + 中文云拼音候选，`Ctrl+Space` 切换 |
| 自动化 | Augus 快捷指令（`augus-shortcuts-gui` / `augus-shortcuts`）：类 macOS 快捷指令，19 种动作块、变量、嵌套、全局快捷键、导入导出 |
| AI 自适应 | Augus Breathe 呼吸引擎（`augus-breathe` / `augus-breathe-gui`）：用户可编辑白盒 AI 自适应；普通模式只诊断/提案，🔓 Root 模式才允许执行修改；快照+验证+自动/手动回滚；配置/提示词/规则/画像/提案均为真实文件 |
| 快捷键 | AUGUS 快速使用（`augus-quickuse-gui` / `augus-quickuse`）：Windows / macOS / Augus 三套系统级键位方案 + 23 个带 emoji 的快速动作（含 📱 远程桌面） |
| 区域模拟 | Augus 区域模拟（`augus-region-gui` / `augus-region`）：非中国大陆基础地区下模拟海外地区与城市（时区/语言/定位 API/模拟 IP 画像）；可选真实出口模式（SOCKS5/HTTP/SSH/WireGuard/OpenVPN 外部节点），启动前在线校验国别、失败自动回滚、应用级失败关闭 |
| 远程桌面 | Augus RemoteDesk（`augus-remote-gui` / `augus-remote` / 内置 RemoteDesk 2.1.0）：手机/平板浏览器控制电脑；默认自动自签 HTTPS/WSS、ufw 单端口放行、二维码临时配对自动登录、只读查看锁定、剪贴板读取、登录自启 |
| 初始设置 | Augus 初始设置（`augus-setup`）：语言 → 国家与地区 → AI 智能助手（API 可选）→ 默认模式 → 用户许可 → 完成页（开源地址 + 内置软件清单） |
| 安装 | Calamares 图形安装器（中文向导，支持 alongside / erase / manual 分区） |
| AI 编程 | OpenCode 1.19.6（预配置 NVIDIA Nemotron 3.5 Lightning 30B A3B，Dock「OpenCode AI 编程助手」，命令 `opencode` / `oc` / `augus-code`）；`augus-ai` 可写入自己的 OpenAI 兼容 API，或停用恢复预置配置 |

启动器（Plank Dock）默认 22 项：控制中心、欢迎中心、Thunar、Firefox、终端、文本编辑器、计算器、VLC、GIMP、LibreOffice Writer、软件商店、安装 Augus OS、OpenCode AI 编程助手、Augus 快捷指令、AUGUS 快速使用、Augus 区域模拟、Augus 语令、Augus Frost、Augus Shift、Augus 设置、Augus Breathe、📱 Augus RemoteDesk 远程桌面。

---

## 3. 首次开机你会看到什么

1. **GRUB 菜单**：Augus OS Liquid Glass 主题字样与 6.8 内核；5 秒后自动进入。
2. **Plymouth 启动动画**：深蓝底 + 玻璃质感 Augus OS 徽标 + 旋转加载环。
3. **LightDM 登录**：自动以 `augus` 登录；锁屏/换用户时是 Liquid Glass 背景 + 新徽标头像。
4. **桌面**：四个时段壁纸之一铺满，无桌面图标；顶部一条 34px 半透明“悬浮玻璃”面板（左：Augus OS 徽标菜单、时钟；右：音量、托盘、显示桌面、会话）；底部 Plank 居中 Dock（放大动画 + 玻璃底）。
5. **窗口**：标题栏为 Breeze 玻璃风，右上角关闭/最小化/最大化；所有 GTK 应用共用 Liquid Glass 主题；终端 78% 透明。
6. **约 3 秒后**弹出 **Augus OS 初始设置**向导（6 步：选择语言 → 选择国家与地区 → 启用 AI 智能助手（可填 API 或选择不使用）→ 选择默认模式 → 同意用户许可 → 完成页查看开源地址与内置软件清单）。
7. 点击“完成”后自动打开 **Augus OS 欢迎中心**（14 张卡片：安装到硬盘 / 应用库与控制中心 / 切换外观 / Augus 设置 / Augus Frost / Augus Shift / Augus 语令 / 区域模拟 / Augus RemoteDesk / 快捷指令 / 快速使用 / 系统更新 / Augus Breathe / OpenCode）；之后登录不再自动弹向导。完整操作见 `../AugusOS_安装后设置教程.txt`。

---

## 4. 从源码构建

### 4.1 环境

- Ubuntu 22.04 或更新版本的 x86_64 机器，root/sudo，≥ 12 GB 空闲磁盘，可访问 Ubuntu 软件源与 `download.mozilla.org`
- `scripts/host-setup-ubuntu.sh` 会幂等安装宿主机依赖（debootstrap、squashfs-tools、xorriso、grub-efi-amd64-bin、qemu-system-x86、ovmf 等），并把 `/etc/apt/sources.list` 切换到阿里云镜像（若原源不可达），同时生成 `grub-pc` 二进制以支持 BIOS 启动

```bash
cd augusos
sudo bash scripts/host-setup-ubuntu.sh        # 宿主依赖
sudo bash scripts/build-ubuntu.sh             # 9 阶段完整构建
```

### 4.2 流水线 9 个阶段

| # | 阶段 | 说明 |
|---|---|---|
| 0 | `check_env` | 检查工具、磁盘、内存 |
| 1 | `debootstrap` | `debootstrap jammy minbase`，先 `--rbind /dev`，容器里用 `container=lxc` 跳过 mknod |
| 2 | `packages` | chroot 安装 373 个包（6.8 HWE 内核 + casper + Xfce + 全部应用）；中断后可自动续跑 |
| 3 | `overlay` | rsync `profile/airootfs/` → 执行 `customize_airootfs.sh`、`02-user-home.sh` |
| 4 | `firefox` | 从 Mozilla 下载 Firefox zh-CN tar 包到 `/opt/firefox` |
| 5 | `cleanup_rootfs` | 清缓存、apt lists、machine-id 等 |
| 6 | `squashfs` | `mksquashfs -comp zstd -Xcompression-level 15` 生成 `live/filesystem.squashfs` |
| 7 | `bootloaders` | isolinux（BIOS）+ grub-mkstandalone 的 `BOOTX64.EFI`（UEFI 16 MB efi.img），写 `grub.cfg` / `isolinux.cfg`，卷标 `AUGUSOS_271` |
| 8 | `iso` | `xorriso` 生成混合 ISO（可 dd / Ventoy / 虚拟机直挂） |
| 9 | `verify` | 校验文件、体积、引导项 |

常用参数：

```bash
sudo bash scripts/build-ubuntu.sh --stage=packages   # 只跑到指定阶段（断点调试）
sudo bash scripts/build-ubuntu.sh --clean            # 清掉 work-ubuntu 重来
sudo bash scripts/build-ubuntu.sh --with-macos-de    # 额外把 macos-de 源码放进 /usr/share/macos-de-src
```

每个成功阶段都会写 `work-ubuntu/.stage-<name>` 标记，重复运行自动跳过。

### 4.3 源码目录

```
augusos/
├── scripts/
│   ├── build-ubuntu.sh            # 现行 9 阶段构建流水线（jammy + 6.8 HWE）
│   ├── host-setup-ubuntu.sh       # 幂等宿主机依赖恢复
│   └── build-ubuntu-livebuild.legacy.sh  # 旧 live-build 路线（已弃用）
├── profile/
│   ├── packages.jammy             # 373 个包清单
│   ├── airootfs/                  # 覆盖进 rootfs 的全部文件
│   │   ├── etc/                   # os-release、lightdm、xfconf、picom、polkit、fcitx5…
│   │   ├── usr/local/bin/         # augus、augus-hub、augus-theme-engine、augusos-welcome、augus-region、augus-* 应用
│   │   ├── usr/local/lib/augusos/ # 快捷指令/快速使用/区域模拟 Python 引擎
│   │   ├── usr/share/themes/      # AugusOS-LiquidGlass（暗）/ -Light（亮）
│   │   ├── usr/share/backgrounds/augusos/   # 四时段壁纸
│   │   ├── usr/share/icons/hicolor/…/apps/augusos.png|svg   # 新徽标
│   │   └── root/{customize_airootfs.sh,02-user-home.sh}
│   └── efiboot / syslinux         # 引导配置
├── out/                           # 构建产物 ISO
└── work-ubuntu/                   # 构建工作区（rootfs、ISO 树）
```

---

## 5. 运行与安装

```bash
# QEMU 冒烟（无 KVM 用 TCG，2 GB 内存起）
qemu-system-x86_64 -m 2048 -smp 2 -cpu max -vga std \
  -cdrom out/augusos-V1.0.0-amd64.iso

# 真机：dd 到 U 盘，或直接丢进 Ventoy
sudo dd if=out/augusos-V1.0.0-amd64.iso of=/dev/sdX bs=4M status=progress conv=fsync
```

- 桌面双击 **“安装 Augus OS”** 或欢迎中心第一张卡片启动 Calamares。
- 要保留设置与文件？给 U 盘/磁盘加一个卷标为 `casper-rw` 的 ext4 分区即可获得持久化 Live。
- Live 中内存 ≥ 4 GB 时 casper 会把 squashfs 复制到内存运行（拔盘也能用）。

---

## 6. 徽标

用户手绘草图（A 顶、B 左底、C 右底、D 底中、E 右上；蓝线 AB、AC、DC，橙线 DE）→ 多轮迭代 → 最终选定 **AI 玻璃质感版**：摆正的瘦长三角形，两条斜竖严格平行，橙线贴近底横，右下收尾延长。已生成 16–1024 px 全尺寸 PNG 与内嵌 SVG，替换了系统徽标、应用库图标、LightDM 头像、Calamares 品牌图与 Plymouth 主题标识。

---

## 7. 现状与诚实说明

- ✅ 可构建：`build-ubuntu.sh` 全流程在本仓库完成（jammy rootfs → squashfs → BIOS/UEFI 双引导 ISO）。
- ✅ 已落地：6.8 HWE 内核、Liquid Glass 暗/亮主题、四时段壁纸与主题引擎、欢迎中心、Augus Hub、`augus` CLI、Plank Dock、picom 毛玻璃、fcitx5 中文输入法、Calamares 中文安装器、373 包应用集。
- ✅ V1.0.0 版本号冻结：系统版本统一为 **V1.0.0**（`augus` / `augus-island` / `augus-mode` / `augus-shortcuts` / `augus-quickuse` / `augusos-welcome` / `os-release` / `lsb-release` / Calamares 品牌 / ISO 文件名 `augusos-V1.0.0-amd64.iso` / 文档），后续只做功能完善，不再升级版本号。
- ✅ V1.0.0 核心功能（源码已入 airootfs，待重打 ISO 实机验证）：五模式引擎 `augus-mode` + `augus-mode-guard`（Work / Game / Studio / Root / Server，Root 可切省电/性能档）、灵动岛 `augus-island`（含帧生成开关与 Root 性能档）、多 Wi-Fi 聚合 `augus-netd`/`augus-net`、系统级帧生成 `augus-framegen` + 守护进程；**Augus 快捷指令**（`augus-shortcuts` + GUI）与 **AUGUS 快速使用**（`augus-quickuse` + GUI + helper，Windows / macOS 系统级快捷键兼容）；**Augus 区域模拟**（`augus-region` + GUI + 本机模拟定位服务 + 可选真实出口模式）；开发目标书已更新到 V1.0.0（`../AugusOS_开发目标_四模式与灵动岛.txt`）。
- ✅ V1.0.0 新应用验证状态：快捷指令 19 种动作块 + 嵌套/变量/全局快捷键；快速使用三套方案（16 / 13 / 7 项，Augus 原生新增语令快捷键）与 22 个快速动作；区域模拟 44 个地区 121 个城市、门禁/城市联动/环境文件/本机定位服务 HTTP 实测通过；真实出口模式（SOCKS5/HTTP/SSH/WireGuard/OpenVPN）10 项基础 + 10 项进阶（城市校验/Kill-Switch/档案/体检/断线守护/自动停机/GUI/Lingo）本地 mock 隔离测试通过（尚未接入真实美国节点与真实 nftables 实测）；三者均通过引擎真实执行与 GTK stub 无头界面逻辑测试；尚未在真实 Xfce 会话中人工点验，也未进入现有 ISO。
- ✅ V1.0.0 首次设置向导：`augus-setup`（6 步向导 + 许可 + 完成页）、`augus-ai`（OpenAI 兼容 API 启用/停用恢复/状态/测试，密钥 600 且不回显）、`augus setup` / `augus ai` 子命令、`augusos-setup.desktop`、session-init 首启接入、`/etc/augusos/about.json` 与完整教程 `../AugusOS_安装后设置教程.txt`；GTK stub 逻辑测试与 augus-ai 隔离测试通过，真实 Xfce 会话与 ISO 待验证；开源仓库已发布：**<https://github.com/2cn79nfpnb-png/augusos>**（GPL-2.0）。
- ✅ V1.0.0 新主轴源码已并入 airootfs 但**尚未重打 ISO**：`frost_engine.py`/`augus-frost`/`augus-frost-gui`、`shift_engine.py`/`augus-shift`/`augus-shift-gui`、`lingo_engine.py`/`augus-lingo`/`augus-lingo-gui`、`augus-settings`、4 个新桌面入口与 4 个 Dock 项、全应用 Emoji 标志。隔离测试通过；真实 root cgroup+swap、真实 Xfce 窗口灰卡、CUDA GPU 与 ISO 实机未验证（详见 1.5.8）。
- ✅ V1.0.0 Augus RemoteDesk 深度整合源码已并入 airootfs（内置 RemoteDesk for Linux v2.1.0 / `remote_engine.py` / `augus-remote` / `augus-remote-gui`、`etc/augusos/remote.conf`、第 17 个桌面入口与第 22 个 Dock 项、Settings 第 11 分区、Welcome 第 14 张卡片、Hub/Spotlight/Island/Setup/QuickUse/Lingo 集成），**尚未重打 ISO**。`tests/remote/run_all.sh` 14 项、Breathe 36 项、Region 20 项回归全通过；真实手机/公网 IPv6/真实 ufw/Xfce 渲染与最终 ISO 待真机验证（详见 1.5.11）。
- ✅ V1.0.0 Augus Breathe 呼吸引擎源码已并入 airootfs（`breathe_engine.py` / `augus-breathe` / `augus-breathe-gui`、`etc/augusos/breathe/` 默认可编辑配置、第 16 个桌面入口与第 21 个 Dock 项、Settings 第 10 分区、Welcome 第 13 张卡片、Hub/Spotlight/Setup/Lingo 集成），**尚未重打 ISO**。隔离引擎/CLI 17 项、GUI stub 6 项、集成 8 项、mock AI 5 项均通过；真实 root/系统服务/图形会话与最终 ISO 待真机验证（详见 1.5.9）。
- ⚠️ **macos-de（独立 Rust/Smithay Wayland 合成器，约 5.6 万行，原仓库另一子项目）未作为主桌面交付**：其 `compositor` crate 仍有 125 个编译错误（wgpu 38、drm 25、gles 20、winit 18 等），`shell`/`theme`/`installer` 可通过 `cargo check`，`installer` 中的 waydroid 兼容模块已重写。它保留在源码中作为实验性路线，不打包进 ISO（除非 `--with-macos-de`）。
- ⚠️ QEMU TCG（无 KVM）下流畅度较低属正常现象，真机/有 KVM 的机器上 picom 走 GLX 硬件加速。

---

## 8. 开源与许可证

- 源码仓库：<https://github.com/2cn79nfpnb-png/augusos>
- 项目自有脚本、主题与配置：GNU General Public License v2.0（见仓库根目录 `LICENSE`）。
- 第三方软件（Ubuntu 组件、Firefox、LibreOffice、OpenCode 等）遵循各自原许可证；预置的 `etc/skel/.config/opencode/opencode.json` 含 API Key，不进入公开仓库，镜像外传前必须删除。
