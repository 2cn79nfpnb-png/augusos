# 🛠 Augus OS 27 January · 开发者与贡献者指南

这份文档写给三类人：想把这个仓库跑起来的开发者、准备提 Issue / PR 的贡献者、以及需要维护这套系统的“动机人 / 维护人”。如果你只是想知道这个系统是什么、好不好用，请看 [README.md](./README.md)。

- **系统名称**：`Augus OS 27 January`（大小写固定）
- **版本号**：`V1.0.0`（永久固定，只加功能和修 Bug，不升版本号）
- **许可证**：项目自有代码 GPL-2.0；内置 RemoteDesk v2.1.0 保留上游 `LICENSE`

---

## 1. 10 秒总览

| 项目 | 说明 |
|---|---|
| 基础系统 | 默认 Ubuntu 26.04 LTS（resolute）用户态 + Linux 6.14/6.17+ HWE 内核元包 `linux-image-generic-hwe-26.04`；构建链路已参数化，可选 noble（24.04）/ jammy（22.04） |
| Live / 安装 | Debian live-boot / casper 风格 + Calamares 图形安装器 |
| 桌面 | Xfce 4.16 + picom（dual_kawase 毛玻璃）+ Plank + LightDM + 自研液态玻璃主题层 |
| 预装包 | `profile/packages.{jammy,noble,resolute}`：379 / 376 / 374 个唯一包（均经 Ubuntu 官方索引实测存在，`scripts/verify-packages.py` 校验） |
| 构建 | `scripts/build-ubuntu.sh [--release=resolute|noble|jammy]`：debootstrap → chroot → airootfs → squashfs → BIOS/UEFI ISO（默认 resolute，宿主 debootstrap 过旧时自动改用 `/opt/augusos-debootstrap` 新版） |
| 测试 | `tests/base` 60 项、`tests/wayland` 58 项、`tests/gesture` 45 项、`tests/breathe` 42 项、`tests/region` 20 项、`tests/remote` 14 项、`tests/frost` 14 项、`tests/shift` 15 项、`tests/autoupdate` 11 组 |
| 源码形态 | 系统文件全部通过 `profile/airootfs/` 覆盖进 rootfs；二进制大文件不跟踪 |
| 文档 | 用户 README、本开发文档、设置教程、V1.0.0 验证说明、设计目标书 |

> GitHub Actions CI 已配置（`.github/workflows/tests.yml`）：每次 push / PR 在 ubuntu-22.04 上跑 9 套隔离测试与语法检查；本地仍可按第 6 节手动运行。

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
│       ├── etc/augusos/                # 模式/主题/Breathe/Region/RemoteDesk/AutoUpdate 策略
│       ├── etc/systemd/system/         # augus-autoupdate.service / .timer 等系统单元
│       ├── etc/skel/                   # 默认用户配置、Dock、Xfce 快捷键
│       ├── root/                       # customize_airootfs.sh、02-user-home.sh
│       ├── usr/local/bin/              # 全部 augus-*、remotedesk、OpenCode 包装入口
│       ├── usr/local/lib/augusos/      # 各大引擎（Python）
│       └── usr/share/                  # 主题、壁纸、图标、.desktop、文档副本
└── tests/
    ├── gtk_stub/                       # 无头 GTK 验证桩
    ├── breathe/                        # 呼吸引擎 + GUI + AI + 集成回归
    ├── region/                         # 区域模拟 + 真实出口基础/进阶
    ├── remote/                         # RemoteDesk 系统级集成
    └── autoupdate/                     # 开机自动更新（驱动/内核/用户态）引擎、CLI、systemd、GTK stub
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
| **命令中心** | `bin/augus` | — | 汇总 `status/doctor/theme/mode/apps/region/remote/autoupdate/frost/shift/lingo/breathe/shortcuts/quickuse/settings` 等子命令。 |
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
| **AutoUpdate** | `lib/augusos/autoupdate_engine.py`、`bin/augus-autoupdate`、`-gui`、`etc/augusos/autoupdate.conf`、`etc/systemd/system/augus-autoupdate.{service,timer}` | `/etc/augusos/autoupdate.conf`、`/var/lib/augusos/autoupdate/state.json`、`/var/log/augusos/autoupdate.log`、`/run/augusos/autoupdate.{lock,pid}` | 开机约 2 分钟后自动更新 CPU 微码、GPU 驱动（NVIDIA 走 `ubuntu-drivers autoinstall`；AMD/Intel 走 Mesa/Vulkan）、`linux-firmware`、内核与用户态；默认全开、可分别关闭；不自动重启；Live 默认跳过。 |
| **OpenCode 集成** | `/usr/local/bin/opencode`（**不跟踪**）、`augus-code`、`augus-nim-relay` | `/etc/skel/.config/opencode/opencode.json`（600，**不跟踪**） | 206 MB 单文件 ELF 与预置配置被 `.gitignore`（`opencode` / `opencode.json`）排除；新克隆仓库需要自行放入二进制与配置，否则构建出的 ISO 不带预置 OpenCode。 |

### AutoUpdate 集成要点

- **入口**：`augus autoupdate ...`（命令中心）→ `augus-autoupdate`（CLI）→ `autoupdate_engine.py`（引擎）；GTK3 控制中心 `augus-autoupdate-gui`（WMClass `AugusOS-AutoUpdate`），同时注册在 Settings 第 12 分区、Hub、Welcome 第 12 张卡片、Spotlight、Island 右键菜单、Lingo「打开自动更新」与 Setup 内置清单第 12 组；**不额外占用桌面入口与 Dock**（保持 17 desktop / 22 dock）。
- **开机执行链路**：`augus-autoupdate.timer`（`OnBootSec=2min`, `AccuracySec=30s`, `WantedBy=timers.target`）→ `augus-autoupdate.service`（`Type=oneshot`, `ExecStart=/usr/local/bin/augus-autoupdate boot-run`, `After/Wants=network-online.target`, `Nice=10`, `IOSchedulingClass=idle`）。`customize_airootfs.sh` 调用 `enable_timer augus-autoupdate.timer`，systemd 不可用时回退创建 `/etc/systemd/system/timers.target.wants/augus-autoupdate.timer` 软链。
- **默认策略**（`/etc/augusos/autoupdate.conf`，用户可编辑，键见 `CONFIG_SPEC`）：`enabled=true`、`drivers=true`、`kernel=true`、`userspace=true`、`phased_updates=true`、`check_network=true`、`skip_live=true`、`kernel_package=linux-generic-hwe-22.04`。
- **一次开机只执行一次**：`boot-run` 先检查 `skip_live` → `enabled` → 同 `boot_id` 已执行则 `skipped_already_ran` → 全类关闭 `nothing_to_do` → 只读 dry-run → root 检查 → `flock`（并发运行返回 `skipped_locked`）→ 网络检查（`check_network`，离线记 `skipped_offline` 并跳过）→ `apt-get update` → 用户态 `full-upgrade -y` → 驱动计划包安装 + NVIDIA `ubuntu-drivers autoinstall` → 内核包安装 → 重启检测 → 写状态/历史/日志。
- **硬件识别**：CPU 读取 `/proc/cpuinfo` 的 `vendor_id/model name`，Intel→`intel-microcode`、AMD→`amd64-microcode`、未知→跳过微码并记录 note；GPU 读取 `/sys/class/drm/card*/device/vendor`（`0x10de` NVIDIA / `0x1002` AMD / `0x8086` Intel），无 DRM 时尝试 `lspci -nn`。AMD/Intel GPU 追加 `mesa-vulkan-drivers`、`libgl1-mesa-dri`、`libegl-mesa0`、`libglx-mesa0`；NVIDIA 追加 `ubuntu-drivers-common` 并执行 `ubuntu-drivers autoinstall`；总是包含 `linux-firmware`。
- **apt 参数**：全部使用 `DEBIAN_FRONTEND=noninteractive`、`APT_LISTCHANGES_FRONTEND=none`、`NEEDRESTART_MODE=l`，`Dpkg::Options=--force-confdef/--force-confold`、`DPkg::Lock::Timeout=120`；`phased_updates=true` 时加 `APT::Get::Always-Include-Phased-Updates=true`（只用于 install/full-upgrade，`apt-get update` 不带分阶段选项）。
- **重启检测**：`/var/run/reboot-required` 存在，或 `/boot/vmlinuz-*` 中版本号最新的内核不等于当前 `uname -r` 时标记 `reboot_required`，记录原因；引擎绝不自动重启。
- **状态/日志/锁**：状态 `/var/lib/augusos/autoupdate/state.json`（`last_run` + 最近 20 条 `history`），日志 `/var/log/augusos/autoupdate.log`（超过 2 MiB 自动截到约 1 MiB 保留尾部，权限 0644），运行锁与 PID `/run/augusos/autoupdate.{lock,pid}`；`status --json` / `check` 只读，不弹 pkexec；`set` / `run` 在非 root 下通过 `pkexec`（有 `DISPLAY`）或提示 `sudo`。
- **配置写入**：`write_config` 保留注释和未知行，仅替换已知键并补齐缺失键，临时文件原子替换为 0644；非法布尔值或包名（不符合 `^[A-Za-z0-9][A-Za-z0-9+._-]*$`）拒绝。
- **测试钩子**：`AUGUS_AUTOUPDATE_CONFIG`、`_STATE_DIR`、`_LOG`、`_RUN_DIR`、`_APT_BIN`、`_UBUNTU_DRIVERS_BIN`、`_SYSTEMCTL_BIN`、`_DRM_DIR`、`_CPUINFO`、`_OS_RELEASE`、`_BOOT_DIR`、`_UNAME`、`_BOOT_ID`、`_CMDLINE`、`_REBOOT_REQUIRED`、`_ALLOW_NONROOT=1`、`_SKIP_NETWORK_CHECK=1`、`_FORCE_OFFLINE=1`、`_NETWORK_HOST`；CLI 提权禁用 `AUGUS_AUTOUPDATE_NO_PKEXEC`，Settings 沿用 `AUGUS_SETTINGS_NO_PKEXEC`。
- **Live 判定边界**：仅当 `/proc/cmdline` 含 `boot=casper`/`casper`，或存在 `/run/live/medium`、`/run/casper`、`/cdrom/.disk/info`、`/cdrom/casper` 才视为 Live；**不能仅凭空的 `/cdrom` 挂载点目录判定**（普通安装版 Ubuntu 也可能有该目录）。
- **诚实边界**：只使用系统已配置的 Ubuntu 官方源，不替换 `/etc/apt/sources.list`、不做 `do-release-upgrade`、不跨发行版、不安装仓库外第三方闭源驱动；只支持 Ubuntu 22.04（jammy）体系；NVIDIA autoinstall 失败会记为 `partial` 并保留 `driver_errors`，不会假装成功。Secure Boot/MOK 环境、真实 NVIDIA/AMD 驱动升级、真实 systemd 开机计时、apt 锁竞争与重启生效均待在真机/最终 ISO 验证。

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
| `1/9` | `debootstrap resolute minbase` |
| `2/9` | chroot 安装 `packages.resolute`（中断后可跳过已完成阶段） |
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
sudo bash scripts/build-ubuntu.sh --release=jammy    # 目标发行版：resolute（默认）/ noble / jammy
bash scripts/build-ubuntu.sh --print-config          # 非 root 干跑：打印解析后的目标配置并退出
bash scripts/build-ubuntu.sh --release=resolute --print-config
```

### 5.3 构建目标参数化（P1-1）

- 目标优先级：`--release=` 参数 > `AUGUS_RELEASE` 环境变量 > 既有 `UBUNTU_CODENAME` 环境变量 > 默认 `resolute`；白名单外的 codename 直接报错退出。
- 每个发行版对应：`profile/packages.<codename>` 清单、HWE 内核镜像包与 AutoUpdate 内核元包（22.04 → `hwe-22.04`，24.04 → `hwe-24.04`，26.04 → `hwe-26.04`，均经索引实测存在）。
- 构建时 `customize_airootfs.sh` 把目标写入 rootfs 的 `/etc/augusos/build-target`（`codename=` / `release=` / `kernel_package=`），并按目标改写 `/etc/os-release` 的 `UBUNTU_CODENAME`。
- 运行时 `usr/local/lib/augusos/release_info.py` 读取 `build-target`（可用 `AUGUS_BUILD_TARGET` 覆盖路径做测试）；文件缺失回退 jammy / 22.04 / `linux-generic-hwe-22.04`，保证既有行为不变；白名单外的 codename 抛 `UnknownCodenameError`。
- 消费方：`autoupdate_engine.DEFAULT_KERNEL_PACKAGE`、`augus-setup`（`_UBUNTU_LABEL` / `_KERNEL_PACKAGE`）、`augus-settings`（`_KERNEL_PACKAGE`）均跟随构建目标。
- 包清单校验：`python3 scripts/verify-packages.py --index-dir <dir>`。索引目录放 `<codename>-{main,restricted,universe,multiverse}.gz`（Ubuntu `Packages.gz`，可从任意镜像 `dists/<codename>/<component>/binary-amd64/Packages.gz` 下载）；不带 `--index-dir` 时只做格式 / 重复 / 三版差异校验；索引缺失时默认提示跳过（`--strict` 视为失败），损坏 gzip 报中文错误并退出码 2。`tests/base/run_all.sh` 默认读 `AUGUS_INDEX_DIR`（缺省 `<仓库上级>/ubuntu-idx`）。
- 版本号、系统名、GPL-2.0、17 个桌面入口与 22 个 Dock 图标均保持不变。

阶段标记写在 `work-ubuntu/.stage-<name>`；`--stage=` 可用的名字为 `debootstrap`、`packages`、`overlay`、`firefox`、`squashfs`、`bootloaders`、`iso`、`verify`。环境变量：`AUGUS_WORK_DIR`（工作区目录）、`AUGUS_APT_MIRROR`（Ubuntu 镜像）、`AUGUS_HOST_ASSETS`（host-setup 的临时依赖目录）。

> **构建前检查**：新克隆的仓库不包含 `opencode` 二进制（206 MB）与 `/etc/skel/.config/opencode/opencode.json`（二者被 `.gitignore` 排除）。如果要让 ISO 带上预置 OpenCode，请把可执行文件放到
> `augusos/profile/airootfs/usr/local/bin/opencode`（`chmod +x`），并按需自备 `augusos/profile/airootfs/etc/skel/.config/opencode/opencode.json`（权限 600）。`macos-de` 源码位于平级的 `../macos-de`，当前编译不过，默认不打包。

---

## 6. 测试与验证

在 `augusos/` 目录下运行：

```bash
cd augusos
timeout 300 bash tests/base/run_all.sh       # 59 项（--release 参数 / 包清单 / 索引校验 / customize 注入 / release_info / 运行时消费）
timeout 300 bash tests/wayland/run_all.sh    # 58 项（会话判定 / portal 探测 / 14 项能力矩阵 / RemoteDesk 后端 / portal 解析 / audit CLI / 静态审计 / 5 个应用真实降级）
timeout 300 bash tests/frost/run_all.sh      # 14 项（CRIU fake 后端 / cgroup / signal 回退 / CLI / GUI stub / Wayland 审计）
timeout 300 bash tests/shift/run_all.sh      # 15 项（插件发现与清单校验 / 示例插件 / CLI / GUI stub）
timeout 300 bash tests/gesture/run_all.sh    # 45 项（手势分类 / 状态机 / 急停 / 假 uinput / CLI / dry-run）
timeout 300 bash tests/remote/run_all.sh     # 14 项
timeout 300 bash tests/breathe/run_all.sh    # 42 项（engine/gui/ai/integrations + 差异与沙箱试跑 6 项）
timeout 300 sh tests/region/run_all.sh       # 20 项（基础 10 + 进阶 10）
timeout 300 bash tests/autoupdate/run_all.sh # 11 组（配置/检测/计划/执行/重启/开机语义/CLI/systemd/GUI/入口注册）
```

语法检查：

```bash
bash -n scripts/*.sh profile/airootfs/usr/local/bin/remotedesk
python3 -m py_compile $(git ls-files 'augusos/**/*.py')
```

测试依赖（当前云主机已具备大部分）：Python 3、`python3-xlib`、`python3-qrcode` / `Pillow`（或 `qrencode`）、`ffmpeg`、`Xvfb`、`xdotool`、`xclip`、`openssl`。`tests/base` 的索引校验使用 `AUGUS_INDEX_DIR` 下的 `jammy/noble/resolute-*.gz`（缺失则跳过并提示，`AUGUS_STRICT_INDEX=1` 强制要求）。`tests/gtk_stub/` 额外提供 `cairo.py` 占位，供 `augus-island` 在无显示环境做降级断言。`ufw`、GTK 窗口、`systemctl`、`sysctl`、`nft`、`wg-quick`、`openvpn`、`ssh` 等在测试中使用 fake 命令或 GTK stub，不需要真实权限。

### 测试覆盖与边界

| 功能 | 已验证 | 尚未真机验证 |
|---|---|---|
| RemoteDesk | 静态集成、status、策略、Server 模式拒绝、fake ufw、GTK stub 控制中心、Lingo、Xvfb+ffmpeg 真实启动、真实自签 HTTPS 服务、配对登录、只读切换、重置密码、自启与脱敏日志 | 真实手机浏览器、真实公网 IPv6、Safari 自签证书信任、真实 ufw/polkit、真实 Xfce 渲染、最终 ISO |
| Breathe | 隔离引擎/CLI 17 项、GUI stub 6 项、mock AI 5 项、集成 8 项；Root 门禁、快照/回滚、白名单/路径逃逸拒绝、规则与提示词可编辑 | 真实 root 会话 + 真实 `sysctl/systemctl/apt-get` 系统变更、真实 Xfce 渲染 |
| 区域模拟 | 本机模拟真实 HTTP 定位服务、切换城市、时区回滚；真实出口 20 项（mock HTTP/HTTPS Geo、mock SOCKS5/HTTP 代理、fake ssh/wg-quick/openvpn/nft） | 真实美国节点、真实 nftables 规则、DNS/IPv6 泄漏、真实 Xfce 节点配置窗口 |
| AutoUpdate | 11 组：配置默认值与注释保留/非法值拒绝、日志轮转、Intel/AMD/未知 CPU 与 NVIDIA/AMD/Intel GPU 识别、驱动计划、dry-run/`--only` 分类、完整顺序与 apt 参数/环境变量、phased 开关、重启检测、boot 语义（禁用/Live/已跑/离线/锁/全关）、CLI 全部子命令与提权提示、systemd 单元静态断言、GTK stub 控制中心刷新/开关/检查/更新/日志、7 个系统入口注册（fake apt/ubuntu-drivers/systemctl） | 真实开机 systemd timer 触发、真实 apt 升级 NVIDIA/AMD 驱动与内核、Secure Boot/MOK、apt 锁竞争、真实重启生效、真实 Xfce 渲染、最终 ISO |
| Frost / Shift | Frost：signal 回退 / fake cgroup / fake CRIU（`criu check`、`criu dump`、`criu restore` 参数与检查点目录、失败回退）、Wayland 隐藏降级、CLI、GUI stub。Shift：插件发现/优先级覆盖/非法 manifest 拒绝/路径越界拒绝、2 个示例插件真实计算、CLI、GUI stub | 真实 root cgroup+swap 释放内存、真实窗口灰卡；真实 CRIU 恢复（PID 变化）；CUDA+PyTorch GPU 路径 |
| 构建参数化（P1-1） | `--print-config` 三档目标与优先级/非法值拒绝；三份包清单格式与真实 USTC 索引 379/376/374 包全部存在；verify-packages 合成索引/缺包/`--strict`/损坏 gzip；customize 注入静态断言；`release_info` 默认/覆盖/白名单；autoupdate/setup/settings 跟随目标 | 用 `--release=noble` / `resolute` 真正跑完 chroot 安装与 ISO 启动（当前只在 jammy 目标重建 ISO） |
| Wayland 兼容（P1-2） | 会话判定（XWayland）；portal 探测（无 D-Bus → 不可用；fake gdbus → ScreenCast+RemoteDesktop 可用；无 PipeWire 消费端 → 抓屏不可用）；14 项能力矩阵 X11 全可用、纯 Wayland 全诚实 False；RemoteDesk 后端选择；GVariant 解析；`augus-wayland-audit` CLI；静态审计；Island 不建窗、Framegen-daemon 不调 xprop、QuickUse 拦截、Spotlight/ThemeEngine 降级与 X11 对照 | 真实 GNOME/KDE/Xfce Wayland 合成器下的 portal 授权弹窗、真实 PipeWire 出帧与输入注入 |
| 构建 / 安装 | `build-ubuntu.sh` 历史记录称完整跑通过；本轮只做静态整合断言 | 本次最新源码重新打包 ISO、Live / 安装器 / 启动链实机点验 |

**测试隔离约定**

- 测试必须使用临时 `HOME`、`XDG_CONFIG_HOME`、`XDG_STATE_HOME`、`XDG_RUNTIME_DIR`，不能写宿主真实配置。
- RemoteDesk/Breathe/Region 测试通过环境变量重定向配置与状态路径；禁止在默认路径留下密钥、证书或提案。
- GUI 测试用 `tests/gtk_stub` 的无头 GTK 桩，不是真实 GTK 渲染。
- 任何新测试都要能在普通非 root 用户下运行；需要 root 的门禁只测试拒绝路径或显式允许测试钩子（不得写入产品脚本）。

---

### 6.1 P1 工作包模块速查（2026-12-31）

| 工作包 | 新增 / 修改 | 关键接口与用法 |
|---|---|---|
| 构建参数化 | `scripts/build-ubuntu.sh`、`scripts/verify-packages.py`、`profile/packages.{jammy,noble,resolute}`、`lib/augusos/release_info.py`、`root/customize_airootfs.sh`、`autoupdate_engine.py`、`augus-setup`、`augus-settings` | 见 5.3；`release_info.codename() / release() / kernel_package() / ubuntu_label() / target()` |
| Wayland 兼容 | `lib/augusos/wayland_compat.py`、`lib/augusos/remotedesk/portal_backend.py`、`remote_engine.py`、`remotedesk_server.py`、`augus-wayland-audit`，以及 `augus-quickuse*` / `augus-framegen*` / `augus-island` / `augus-spotlight` / `augus-theme-engine` 的降级接入；`packages.*` 新增 `xdg-desktop-portal`、`xdg-desktop-portal-gtk`、`gstreamer1.0-pipewire`、`gstreamer1.0-tools`、`wl-clipboard`、`grim` | `wayland_compat.session_type(env) / capabilities(env) / support(app, feature, env) / app_support / remote_desk_plan(env) / feature_ok / degrade_notice / matrix_rows / static_audit / audit`；CLI：`augus-wayland-audit [audit|caps|support --app APP] [--json] [--app APP]`；测试钩子：`AUGUS_WAYLAND_TOOL_PATH`、`AUGUS_WAYLAND_NO_CACHE`、`AUGUS_PORTAL_GDBUS` / `AUGUS_PORTAL_BUSCTL`。`portal_backend.PortalSession.open(mode)` 走真实 `gdbus` / `busctl` 调用 `org.freedesktop.portal.ScreenCast` / `RemoteDesktop`（CreateSession → SelectSources → Start → OpenPipeWireRemote / Notify*），`parse_objectpath / parse_dict / parse_streams` 解析 GVariant 文本 |
| Frost CRIU | `lib/augusos/frost_engine.py`、`augus-frost`、`augus-frost-gui` | 后端 `auto / cgroup / criu / signal`；`augus-frost doctor [--json]` 探测 CRIU/cgroup/Wayland；`freeze --pid|--title [--backend criu]` 用 `criu dump` 写检查点目录，`thaw` 用 `criu restore` 恢复（PID 可能变化，状态里记录 `backend` / `checkpoint_dir` / `criu_error` / `fallback_from`）；CRIU 失败如实回退 signal 并写明原因；Wayland 下窗口隐藏由 `wayland_compat` 判定后跳过（冻结进程仍可用） |
| Shift 插件 | `lib/augusos/shift_engine.py`、`augus-shift`、`augus-shift-gui`、`etc/augusos/shift/plugins/{hash-throughput,prime-count,README.txt}` | 插件目录优先级：`~/.config/augusos/shift/plugins`（`AUGUS_SHIFT_USER_PLUGINS`）> `AUGUS_SHIFT_PLUGINS` > `/etc/augusos/shift/plugins`（`AUGUS_SHIFT_SYSTEM_PLUGINS`）；`manifest.json` 必填 `name/version/entry/function`，入口 `run(size, backend) -> dict`；`augus-shift plugin list|info|run|dirs|doctor [--json]`；非法 id/越界 entry/非法许可证被跳过并进入错误清单（详见插件目录 `README.txt`） |
| Augus Gesture（手势鼠标） | `lib/augusos/gesture_engine.py`、`augus-gesture`、`etc/augusos/gesture.conf` | 默认关闭。链路：本地 tracker 进程（JSON 行 `{"landmarks": [[x,y,z]×21]}`）→ 几何手势分类（open/point/pinch/peace/fist）→ 状态机（点指移动、捏合按住/松开左键、剪刀手右键单击、握拳按住）→ uinput 虚拟鼠标（EV_REL + BTN_LEFT/BTN_RIGHT + SYN）。CLI：`augus-gesture status|doctor|enable|disable|stop|clear-stop|dry-run|preview|run|set`。测试钩子：`AUGUS_GESTURE_CONF`、`AUGUS_GESTURE_STATE`、`AUGUS_GESTURE_UINPUT`（假 uinput，事件写 JSONL 不碰 /dev/uinput）。**仓库不含关键点模型/摄像头采集**：`tracker_cmd` 未配置时 doctor/enable/run 如实报不可用；`dry-run` 用合成关键点验证分类与状态机 |
| Breathe 差异与沙箱 | `lib/augusos/breathe_engine.py`、`augus-breathe`、`augus-breathe-gui` | 新子命令 `augus-breathe diff <id>`（可审阅的统一 diff：文件 / 主题 / sysctl / 命令）、`augus-breathe sandbox <id> [--keep]`（在隔离根内真实执行文件、主题、sysctl 写入，命令类只记录不执行；默认结束即清理，真实系统字节级不变，越界/符号链接/白名单外路径被拒绝）；GUI 增加“查看差异 / 沙箱试跑”按钮与结果区。沙箱不是安全容器，只用于预览将要发生的变化 |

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

- **语言**：系统 UI 与 CLIs 用中文；命令、选项和路径用英文；桌面图标统一用简单 emoji 标志（已有约定：⚙️ 设置、❄️ Frost、⚡ Shift、🗣️ 语令、🌍 区域、🧬 Breathe、📱 RemoteDesk、🔄 自动更新、🧩 快捷指令、⌨️ 快速使用）。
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
- [ ] **AutoUpdate 真机验收**：真实 systemd timer 开机触发、真实 `apt-get` 驱动/内核/用户态升级、NVIDIA `ubuntu-drivers autoinstall` 在 Secure Boot/MOK 机器上的结果、重启生效与 apt 锁竞争。
- [ ] **Breathe 后续**：AI 修改自身源码的副本测试/原子替换管线、旧快照自动清理、多用户隔离。
- [ ] **macos-de**：Rust/Smithay 合成器仍有大量编译错误，仅作实验源码保留，不进默认 ISO。
- [x] **OpenCode 二进制分发**：新增 `scripts/fetch-opencode.sh`（从 GitHub Releases 拉取 linux-x64 资产，或 `AUGUS_OPENCODE_URL` 指定直链；`--dry-run` 只打印动作），下载后放置到 `profile/airootfs/usr/local/bin/opencode`；不纳入仓库。
- [x] **CI**：`.github/workflows/tests.yml` 已接 9 套隔离测试（base / frost / shift / wayland / gesture / autoupdate / breathe / remote / region）与 bash/python 语法检查。
- [x] **Wayland 兼容层**：`wayland_compat` + `augus-wayland-audit` + RemoteDesk portal 后端 + 5 个应用诚实降级（详见 6.1）。
- [x] **构建参数化 / Frost CRIU / Shift 插件 / Breathe 差异与沙箱**（详见 5.3、6.1）。
- [x] **Augus Gesture（摄像头手势鼠标）**：引擎 + CLI + 配置 + 45 项测试已实现（默认关闭；不含手部关键点模型与摄像头采集，需本机 `tracker_cmd` 接入；真实 /dev/uinput 与摄像头未实机验收）。

---

## 9. 快速命令备忘

```bash
# 用户入口
augus status
augus doctor
augus mode work|game|studio|root|server
augus remote status
augus autoupdate status
augus autoupdate check
augus autoupdate disable   # 关闭开机自动更新（改 /etc/augusos/autoupdate.conf）
augus autoupdate gui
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
bash tests/autoupdate/run_all.sh
```

有问题先看 [V1.0.0_新增与验证说明.txt](./V1.0.0_新增与验证说明.txt) 里的验证边界，再提 Issue；带上你的系统环境、命令输出和复现步骤，会比一句“用不了”更容易被修好。
