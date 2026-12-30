# 🛠 Augus OS 27 January · 开发者与贡献者指南

这份文档写给三类人：想把这个仓库跑起来的开发者、准备提 Issue / PR 的贡献者、以及需要维护这套系统的“动机人 / 维护人”。如果你只是想知道这个系统是什么、好不好用，请看 [README.md](./README.md)。

- **系统名称**：`Augus OS 27 January`（大小写固定）
- **版本号**：`V1.0.0`（永久固定，只加功能和修 Bug，不升版本号）
- **许可证**：项目自有代码 GPL-2.0；内置 RemoteDesk v2.1.0 保留上游 `LICENSE`

---

## 1. 10 秒总览

| 项目 | 说明 |
|---|---|
| 基础系统 | Ubuntu 22.04 LTS（jammy）用户态 + Linux 6.8 HWE |
| Live / 安装 | Debian live-boot / casper 风格 + Calamares 图形安装器 |
| 桌面 | Xfce 4.16 + picom（dual_kawase 毛玻璃）+ Plank + LightDM + 自研液态玻璃主题层 |
| 预装包 | `profile/packages.jammy` 共 373 个唯一包（374 行清单） |
| 构建 | `scripts/build-ubuntu.sh`：debootstrap → chroot → airootfs → squashfs → BIOS/UEFI ISO |
| 测试 | `tests/breathe` 36 项、`tests/region` 20 项、`tests/remote` 14 项 |
| 源码形态 | 系统文件全部通过 `profile/airootfs/` 覆盖进 rootfs；二进制大文件不跟踪 |
| 文档 | 用户 README、本开发文档、设置教程、V1.0.0 验证说明、设计目标书 |

> 仓库目前没有配置 GitHub Actions CI；所有测试需要本地手动运行。

---

## 2. 启动链路与架构

```text
ISO (BIOS isolinux / UEFI GRUB)
  └─ casper + overlay
      └─ LightDM（Live 自动登录 augus）
          └─ Xfce 会话
              ├─ augusos-session-init ── 首次开 augus-setup → augusos-welcome
              ├─ augus-theme-engine ─── 四时段壁纸 / 主题 / 终端配色
              ├─ augus-mode-guard ───── 模式护栏（拔电降级 Work）
              ├─ augus-framegen-daemon ─ 帧生成状态守护
              ├─ augus-netd ─────────── 多网卡链路采集
              ├─ picom / plank / 面板 / augus-island / Spotlight
              └─ 用户应用：Hub、Settings、Lingo、Frost、Shift、Region、Breathe、RemoteDesk…
```

**设计原则**

1. **源码即系统**：所有改动都落在 `profile/airootfs/`，不依赖构建机临时手改 rootfs。
2. **用户可编辑**：用户偏好、策略、提示词、规则尽量放在 `~/.config/augusos/` 或 `/etc/augusos/`，模板不覆盖用户已改文件。
3. **失败关闭，不装成功**：TLS、出口校验、权限门禁失败就明确报错，不静默降级、不伪造结果。
4. **危险动作有门禁**：Breathe 修改系统必须同时在 Root 模式且 `euid=0`；Frost 拒绝冻结关键进程；Region Kill-Switch 只用于系统级隧道。
5. **只读刷新不弹窗**：状态查询（如 ufw 状态）不触发 `pkexec`；只有明确操作才提权。

---

## 3. 仓库结构

```text
augusos/
├── scripts/
│   ├── build-ubuntu.sh                 # 现行构建流水线
│   ├── host-setup-ubuntu.sh            # 构建机依赖（幂等，可重跑）
│   └── build-ubuntu-livebuild.legacy.sh# 旧 live-build 路线（已弃用）
├── profile/
│   ├── packages.jammy                  # 包清单
│   └── airootfs/                       # 覆盖进 rootfs 的全部文件
│       ├── etc/augusos/                # 模式/主题/Breathe/Region/RemoteDesk 策略
│       ├── etc/skel/                   # 默认用户配置、Dock、Xfce 快捷键
│       ├── root/                       # customize_airootfs.sh、02-user-home.sh
│       ├── usr/local/bin/              # 全部 augus-*、remotedesk、OpenCode 包装入口
│       ├── usr/local/lib/augusos/      # 各大引擎（Python）
│       └── usr/share/                  # 主题、壁纸、图标、.desktop、文档副本
└── tests/
    ├── gtk_stub/                       # 无头 GTK 验证桩
    ├── breathe/                        # 呼吸引擎 + GUI + AI + 集成回归
    ├── region/                         # 区域模拟 + 真实出口基础/进阶
    └── remote/                         # RemoteDesk 系统级集成
```

**顶层仓库文档**

- `README.md`：面向用户的简洁首页，**不要塞长篇变更日志**。
- `DEVELOPERS.md`：本文件，面向开发者与贡献者。
- `AugusOS_安装后设置教程.txt`：用户设置与各应用操作教程；修改后要同步到
  `augusos/profile/airootfs/usr/share/doc/augusos/AugusOS_安装后设置教程.txt`。
- `V1.0.0_新增与验证说明.txt`：版本变更、测试记录与诚实边界。
- `AugusOS_开发目标_四模式与灵动岛.txt`：总体设计目标。

---

## 4. 核心模块地图

`bin/`、`lib/` 相对 `augusos/profile/airootfs/usr/local/`；`etc/` 相对 `augusos/profile/airootfs/`。

| 模块 | 主要文件 / 命令 | 配置与状态 | 说明与边界 |
|---|---|---|---|
| **命令中心** | `bin/augus` | — | 汇总 `status/doctor/theme/mode/apps/region/remote/frost/shift/lingo/breathe/shortcuts/quickuse/settings` 等子命令。 |
| **主题引擎** | `bin/augus-theme-engine` | `~/.config/augusos/theme-mode` | 按 05–08 / 08–17 / 17–20 / 20–05 切换 dawn/day/dusk/night；后台守护每 5 分钟检查。 |
| **模式引擎** | `bin/augus-mode`、`augus-mode-guard`、`etc/augusos/modes/*.conf` | `/run/augusos/mode/`、`/etc/augusos/root-power.conf` | 五模式 Work/Game/Studio/Root/Server；Root 支持 powersave/performance；Server 锁定显示管理器并切 `multi-user.target`。 |
| **前端壳层** | `bin/augus-hub`、`augus-settings`、`augusos-welcome`、`augus-island`、`augus-spotlight`、`augus-setup` | 各用户配置 | 统一液态玻璃视觉；新应用或功能要在这些入口登记（见第 7 节清单）。 |
| **快捷指令** | `lib/augusos/shortcuts_engine.py`、`bin/augus-shortcuts`、`augus-shortcuts-gui` | `~/.config/augusos/shortcuts/shortcuts.json` | 19 种动作块、变量模板、嵌套（最多 5 层）、导入导出、全局快捷键绑定。 |
| **快速使用** | `lib/augusos/keymap_engine.py`、`bin/augus-quickuse`、`-gui`、`-helper` | `~/.config/augusos/quickuse/state.json` | Windows（17 项）/ macOS（14 项）/ Augus（7 项）三套键位；helper 共 23 个动作；Win/Cmd 映射为 Super。 |
| **Augus 语令** | `lib/augusos/lingo_engine.py`、`bin/augus-lingo`、`-gui` | 语令历史/撤销栈 | 本地规则解析中文指令，不联网；**预览 → confirm → 执行 → undo**；支持多动作，失败保留已生效动作的撤销记录。 |
| **Frost** | `lib/augusos/frost_engine.py`、`bin/augus-frost`、`-gui` | cgroup v2 `augus-freeze/<id>`、状态 json | 冻结进程树并尝试 `memory.reclaim`；无 cgroup/swap 时回退 SIGSTOP/SIGCONT 且明确标注“未释放 RAM”；不做 CRIU。 |
| **Shift** | `lib/augusos/shift_engine.py`、`bin/augus-shift`、`-gui` | `~/.config/augusos/shift/state.json` | 3 个真实负载 `hash` / `matmul` / `textindex`；有 CUDA+PyTorch 才对 matmul 尝试 GPU，否则 CPU；不做 CPU↔GPU 通用指令翻译。 |
| **区域模拟** | `lib/augusos/region_engine.py`、`bin/augus-region`、`-gui`、`augus-region-egressd` | `etc/augusos/region/regions.json`、`~/.config/augusos/region/` | 两层能力：本机环境模拟（时区/语言/坐标/定位 API，**不改公网 IP**）；可选真实出口（SOCKS5/HTTP/SSH/WireGuard/OpenVPN），含城市校验、节点档案、Kill-Switch、断线守护、体检。 |
| **Breathe** | `lib/augusos/breathe_engine.py`、`bin/augus-breathe`、`-gui` | `~/.config/augusos/breathe/`、`~/.local/state/augusos/breathe/` | 白盒可编辑提案：配置/提示词/规则/画像/提案均为真实文件；Root+euid0 双门禁、白名单动作、快照/验证/自动回滚。 |
| **RemoteDesk** | `lib/augusos/remotedesk/`（上游 v2.1.0）、`lib/augusos/remote_engine.py`、`bin/augus-remote`、`-gui`、`etc/augusos/remote.conf` | `~/.config/remotedesk/config.json`（600）、TLS 证书、`~/.local/state/augusos/remotedesk/` | 手机浏览器远程桌面；自动自签 HTTPS、ufw 单端口、`#pair=` 临时扫码、只读/允许操作、登录自启；Server 模式拒绝启动。 |
| **初始设置 + AI** | `bin/augus-setup`、`augus-ai`、`etc/augusos/about.json` | `~/.config/opencode/opencode.json`、`~/.config/augusos/ai.json` | 六步向导；AI Key 600 存储、不回显，可停用恢复 OpenCode 原配置。 |
| **OpenCode 集成** | `/usr/local/bin/opencode`（**不跟踪**）、`augus-code`、`augus-nim-relay` | `/etc/skel/.config/opencode/opencode.json`（600，**不跟踪**） | 206 MB 单文件 ELF 与预置配置被 `.gitignore`（`opencode` / `opencode.json`）排除；新克隆仓库需要自行放入二进制与配置，否则构建出的 ISO 不带预置 OpenCode。 |

### RemoteDesk 集成要点

- 上游运行时放在 `usr/local/lib/augusos/remotedesk/`，`/usr/local/bin/remotedesk` 只是兼容包装入口。
- `remote_engine.py` 动态加载内置 `remotedesk_server`，统一管理系统策略与状态。
- `augus remote start` 顺序：检查 Server 模式 → 必要时生成自签 TLS（失败关闭）→ ufw 放行单 TCP 端口（未启用跳过）→ 启动服务。
- 自启入口 `augus-remote autostart-run` 不弹防火墙授权、日志脱敏（不写密码与 `#pair=`）。
- 测试钩子：`AUGUS_REMOTEDESK_LIB`、`AUGUS_REMOTE_POLICY`、`AUGUS_REMOTE_STATE`、`AUGUS_REMOTE_AUTOSTART`、`AUGUS_REMOTE_UFW_BIN`、`AUGUS_REMOTE_NO_SUDO`、`AUGUS_REMOTE_NO_PKEXEC`、`AUGUS_MODE_STATE`、`AUGUS_LINGO_REMOTE`。

---

## 5. 构建 ISO

### 5.1 构建机要求

- Ubuntu 22.04 或更新版本，x86_64，root / sudo，能访问 Ubuntu 软件源与 `download.mozilla.org`
- 至少 12 GB 空闲磁盘（rootfs + squashfs + ISO）
- 首次执行构建机准备（**会覆盖 `/etc/apt/sources.list` 为阿里云镜像**，建议用独立构建虚拟机）：

```bash
cd augusos
sudo bash scripts/host-setup-ubuntu.sh
```

安装内容包括 `debootstrap`、`xorriso`、`squashfs-tools`、`syslinux-common`、`isolinux`、`grub-efi-amd64-bin`、`grub-pc-bin`、`dosfstools`、`mtools`、`rsync`、`zstd`、`qemu-system-x86`、`ovmf` 等。

### 5.2 完整流水线

```bash
sudo bash scripts/build-ubuntu.sh
```

| 步骤 | 内容 |
|---|---|
| `0/9` | 环境检查（工具、root、包清单） |
| `1/9` | `debootstrap jammy minbase` |
| `2/9` | chroot 安装 `packages.jammy`（中断后可跳过已完成阶段） |
| `3/9` | 覆盖 `profile/airootfs/` → 执行 `customize_airootfs.sh`、`02-user-home.sh` |
| `4/9` | 下载 Mozilla 官方 Firefox zh-CN tar 包到 `/opt/firefox` |
| `5/9` | 清理 rootfs（apt 缓存、machine-id 等） |
| `6/9` | 生成 casper 文件 + zstd squashfs |
| `7/9` | 生成 BIOS isolinux + UEFI GRUB（`BOOTX64.EFI`） |
| `8/9` | xorriso 生成混合 ISO |
| `9/9` | 校验文件、体积与引导项 |

产物：`augusos/out/augusos-V1.0.0-amd64.iso`。

常用参数：

```bash
sudo bash scripts/build-ubuntu.sh --stage=packages   # 只跑到指定阶段
sudo bash scripts/build-ubuntu.sh --clean            # 清理 work-ubuntu 重来
sudo bash scripts/build-ubuntu.sh --with-macos-de    # 可选：把 macos-de 源码放进 ISO
```

阶段标记写在 `work-ubuntu/.stage-<name>`；`--stage=` 可用的名字为 `debootstrap`、`packages`、`overlay`、`firefox`、`squashfs`、`bootloaders`、`iso`、`verify`。环境变量：`AUGUS_WORK_DIR`（工作区目录）、`AUGUS_APT_MIRROR`（Ubuntu 镜像）、`AUGUS_HOST_ASSETS`（host-setup 的临时依赖目录）。

> **构建前检查**：新克隆的仓库不包含 `opencode` 二进制（206 MB）与 `/etc/skel/.config/opencode/opencode.json`（二者被 `.gitignore` 排除）。如果要让 ISO 带上预置 OpenCode，请把可执行文件放到
> `augusos/profile/airootfs/usr/local/bin/opencode`（`chmod +x`），并按需自备 `augusos/profile/airootfs/etc/skel/.config/opencode/opencode.json`（权限 600）。`macos-de` 源码位于平级的 `../macos-de`，当前编译不过，默认不打包。

---

## 6. 测试与验证

在 `augusos/` 目录下运行：

```bash
cd augusos
timeout 300 bash tests/remote/run_all.sh    # 14 项
timeout 300 bash tests/breathe/run_all.sh   # 36 项（engine 17 + gui 6 + ai 5 + integrations 8）
timeout 300 bash tests/region/run_all.sh    # 20 项（基础 10 + 进阶 10）
```

语法检查：

```bash
bash -n scripts/*.sh profile/airootfs/usr/local/bin/remotedesk
python3 -m py_compile $(git ls-files 'augusos/**/*.py')
```

测试依赖（当前云主机已具备大部分）：Python 3、`python3-xlib`、`python3-qrcode` / `Pillow`（或 `qrencode`）、`ffmpeg`、`Xvfb`、`xdotool`、`xclip`、`openssl`。`ufw`、GTK 窗口、`systemctl`、`sysctl`、`nft`、`wg-quick`、`openvpn`、`ssh` 等在测试中使用 fake 命令或 GTK stub，不需要真实权限。

### 测试覆盖与边界

| 功能 | 已验证 | 尚未真机验证 |
|---|---|---|
| RemoteDesk | 静态集成、status、策略、Server 模式拒绝、fake ufw、GTK stub 控制中心、Lingo、Xvfb+ffmpeg 真实启动、真实自签 HTTPS 服务、配对登录、只读切换、重置密码、自启与脱敏日志 | 真实手机浏览器、真实公网 IPv6、Safari 自签证书信任、真实 ufw/polkit、真实 Xfce 渲染、最终 ISO |
| Breathe | 隔离引擎/CLI 17 项、GUI stub 6 项、mock AI 5 项、集成 8 项；Root 门禁、快照/回滚、白名单/路径逃逸拒绝、规则与提示词可编辑 | 真实 root 会话 + 真实 `sysctl/systemctl/apt-get` 系统变更、真实 Xfce 渲染 |
| 区域模拟 | 本机模拟真实 HTTP 定位服务、切换城市、时区回滚；真实出口 20 项（mock HTTP/HTTPS Geo、mock SOCKS5/HTTP 代理、fake ssh/wg-quick/openvpn/nft） | 真实美国节点、真实 nftables 规则、DNS/IPv6 泄漏、真实 Xfce 节点配置窗口 |
| Frost / Shift | Frost 以 signal 后端冻结 `sleep`、fake cgroup 验证；Shift CPU 路径与 3 个负载基准 | 真实 root cgroup+swap 释放内存、真实窗口灰卡；CUDA+PyTorch GPU 路径 |
| 构建 / 安装 | `build-ubuntu.sh` 历史记录称完整跑通过；本轮只做静态整合断言 | 本次最新源码重新打包 ISO、Live / 安装器 / 启动链实机点验 |

**测试隔离约定**

- 测试必须使用临时 `HOME`、`XDG_CONFIG_HOME`、`XDG_STATE_HOME`、`XDG_RUNTIME_DIR`，不能写宿主真实配置。
- RemoteDesk/Breathe/Region 测试通过环境变量重定向配置与状态路径；禁止在默认路径留下密钥、证书或提案。
- GUI 测试用 `tests/gtk_stub` 的无头 GTK 桩，不是真实 GTK 渲染。
- 任何新测试都要能在普通非 root 用户下运行；需要 root 的门禁只测试拒绝路径或显式允许测试钩子（不得写入产品脚本）。

---

## 7. 贡献指南

### 7.1 硬性约定

1. **版本号不升**：所有新功能都算 `V1.0.0` 的完善，不要改 `os-release`、ISO 文件名或 `AUGUS_VERSION`。
2. **系统名大小写固定**：`Augus OS 27 January`。
3. **许可证**：项目自有代码保持 GPL-2.0；引入第三方代码要保留其 LICENSE 并确认兼容。
4. **不伪造结果**：没有真实数据/未验证的能力必须标为“未实测 / 仅 mock / 仅 stub”；状态输出不编造。
5. **安全默认**：TLS、出口校验、权限检查失败要失败关闭；不静默降级；不把密钥、密码、配对 token 写进日志或文档。
6. **用户文件优先**：默认配置只在首次复制，绝不覆盖用户已编辑的 `~/.config/augusos/...` 文件。
7. **Root 门禁不可关**：Breathe 修改系统必须同时满足 Root 模式和 `euid=0`，用户配置不能关闭该规则。
8. **只读查询不弹授权**：Settings/Hub/status 刷新不能触发 `pkexec`；只在明确操作时提权。
9. **测试不污染宿主**：所有测试隔离 `HOME`/XDG 环境；运行完清理临时目录与子进程。

### 7.2 新应用 / 新功能接入清单

以下入口按需补齐，保持“系统级整合”而不是“放一个孤立脚本”：

- [ ] 运行时：`profile/airootfs/usr/local/lib/augusos/`（引擎）与 `usr/local/bin/`（CLI / GUI，记得 `chmod +x`）
- [ ] 配置/状态路径：`~/.config/augusos/<app>/`、`~/.local/state/augusos/<app>/`，必要时 `/etc/augusos/`
- [ ] 桌面入口：`usr/share/applications/augusos-<app>.desktop`（`Icon=augusos` 或 emoji，`StartupWMClass`）
- [ ] Plank Dock：`etc/skel/.config/plank/dock1/launchers/NN-<app>.dockitem`（当前第 22 项）
- [ ] 系统入口：`augus` 子命令与帮助、`augus-settings` 分区/按钮、`augus-hub` 按钮与摘要、`augusos-welcome` 卡片、`augus-spotlight` 系统动作、`augus-island` 快捷按钮/右键菜单、`augus-setup` 内置软件清单
- [ ] 语令/快捷键：`lingo_engine.py` 应用别名与动作意图（含预览提示/撤销）、`keymap_engine.py` 与 `augus-quickuse-helper`（如适用）
- [ ] 依赖：在 `profile/packages.jammy` 增加必需包，并确认不会导致 loop 安装失败
- [ ] 测试：新增独立测试目录或加入 `tests/<suite>/run_all.sh`；更新 `tests/breathe/test_integrations.py` 的计数断言
- [ ] 文档：更新用户 README（保持简洁）、本开发文档、`AugusOS_安装后设置教程.txt` 及其在 `airootfs/usr/share/doc/augusos/` 的副本、`V1.0.0_新增与验证说明.txt`
- [ ] 如实写明边界：哪些是真实执行、哪些是 GTK stub / fake 命令 / mock 网络

### 7.3 代码与界面风格

- **语言**：系统 UI 与 CLIs 用中文；命令、选项和路径用英文；桌面图标统一用简单 emoji 标志（已有约定：⚙️ 设置、❄️ Frost、⚡ Shift、🗣️ 语令、🌍 区域、🧬 Breathe、📱 RemoteDesk、🧩 快捷指令、⌨️ 快速使用）。
- **GUI**：GTK3 + CSS，沿用液态玻璃面板/圆角/半透明风格；窗口设置 `WMClass` 为 `AugusOS-<Name>`，保证单实例与图标匹配。
- **Python**：优先标准库；导入 PyGObject 的入口要允许在无 GTK 环境下被测试（或提供 stub 测试）；不要依赖第三方库除非 `packages.jammy` 已包含或自带回退。
- **Shell**：`#!/usr/bin/env bash` + `set -euo pipefail`；路径引用加引号；不得硬编码 `/home/user` 等个人目录。
- **可测试性**：外部命令、系统路径、配置目录尽量通过环境变量覆盖（参考 `remote_engine.py` / `region_engine.py` 的做法）。

### 7.4 提交与 PR

- 提交前至少运行与改动相关的全部测试，并在 PR 描述里粘贴通过数量与未验证项。
- 一个 PR 尽量只做一件事；功能、文档、测试一起提交，不要只改代码不改文档。
- 不要提交构建产物、`work-ubuntu/`、`out/`、`__pycache__/`、密钥、证书、真实节点配置、个人 API Key。
- 发现旧文档与实现不一致时，以代码为准修正文档，并在 `V1.0.0_新增与验证说明.txt` 里说明。

---

## 8. 当前已知缺口（Roadmap）

- [ ] **重打 ISO 并实机验收**：当前所有 V1.0.0 新功能都在源码与测试里，最新 ISO 尚未重建。
- [ ] **真实桌面测试**：Xfce/X11 下的界面渲染、窗口灰卡、灵动岛、Spotlight、GTK 回调与 `pkexec` 授权流程。
- [ ] **RemoteDesk 真机验收**：真实手机浏览器、公网 IPv6 入口、iOS/Safari 自签证书信任、真实 ufw 规则。
- [ ] **真实出口真机验收**：真实节点、真实 nftables Kill-Switch、DNS/IPv6 泄漏检查、断线守护长期稳定性。
- [ ] **Frost 真实释放内存**：root 可写 cgroup v2 + swap 环境下的 `memory.reclaim` 与真实窗口占位。
- [ ] **Shift GPU 路径**：CUDA + PyTorch 环境中的 matmul 调度与基准。
- [ ] **Breathe 后续**：AI 修改自身源码的副本测试/原子替换管线、旧快照自动清理、多用户隔离。
- [ ] **macos-de**：Rust/Smithay 合成器仍有大量编译错误，仅作实验源码保留，不进默认 ISO。
- [ ] **OpenCode 二进制分发**：206 MB ELF 目前未纳入仓库，需单独提供获取/放置方式。
- [ ] **CI**：当前无 GitHub Actions；可优先把三套隔离测试接到 CI。

---

## 9. 快速命令备忘

```bash
# 用户入口
augus status
augus doctor
augus mode work|game|studio|root|server
augus remote status
augus region status
augus breathe status
augus lingo "打开深色模式，然后开启帧生成"
augus settings

# 构建与测试（在 augusos/ 下）
sudo bash scripts/host-setup-ubuntu.sh
sudo bash scripts/build-ubuntu.sh
bash tests/remote/run_all.sh
bash tests/breathe/run_all.sh
bash tests/region/run_all.sh
```

有问题先看 [V1.0.0_新增与验证说明.txt](./V1.0.0_新增与验证说明.txt) 里的验证边界，再提 Issue；带上你的系统环境、命令输出和复现步骤，会比一句“用不了”更容易被修好。
