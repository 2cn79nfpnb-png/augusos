# ✨ Augus OS 27 January

### 会呼吸的液态玻璃 Linux 桌面

**V1.0.0（版本号永久固定） · 基于 Ubuntu 26.04 LTS（resolute）· GPL-2.0 开源**

Augus OS 27 January 是一套中文桌面 Linux：底子是大家熟悉的 Ubuntu，外面套着一层自己做的液态玻璃界面，还带了一组别处不一定有的小工具——会随时间变色的桌面、能听懂中文指令的系统、用手机浏览器控制电脑的远程桌面，以及一个能和你一起把系统改得更顺手的“呼吸引擎”。

> **一句话：好看、好用、能自己改。**
>
> 开源仓库：<https://github.com/2cn79nfpnb-png/augusos>

---

## 🌟 一眼看懂它

| 亮点 | 你能得到什么 |
|---|---|
| 🪟 **液态玻璃桌面** | 壁纸、主题、终端配色随清晨 / 白天 / 黄昏 / 深夜自动变化，半透明毛玻璃界面，底部 Plank Dock + 顶部灵动岛。 |
| 🧭 **五种模式** | `Work` 省电日常、`Game` 游戏、`Studio` 工作站、`Root` 开发者模式、`Server` 纯命令行服务器模式。Root 里还能一键切“省电 / 性能”两档。 |
| 🧩 **快捷指令** | 像 macOS 快捷指令一样，把“切主题 + 开模式 + 执行命令”串成一条自动化流程，可绑定全局快捷键。 |
| ⌨️ **AUGUS 快速使用** | 内置 Windows、macOS、Augus 三套快捷键方案，换一套键位就能顺手用；带 23 个快捷动作和键帽速查界面。 |
| 🧬 **Augus Breathe 呼吸引擎** | 告诉它“性能不好用”“磁盘该清了”，它会先体检、生成可编辑提案；只有进入 Root 模式才允许执行，执行前有快照，失败自动回滚。 |
| 🌍 **Augus 区域模拟** | 把本机的时区、语言、坐标和定位接口模拟成另一个国家或城市；也支持接入自己的 SOCKS5 / HTTP / SSH / WireGuard / OpenVPN 节点来真正改变出口。 |
| 📱 **Augus RemoteDesk** | 用手机或平板浏览器远程控制电脑桌面；支持自签 HTTPS、二维码配对、只读查看、登录自启，以及 ufw 单端口放行。 |
| 🔄 **Augus 自动更新** | 开机约 2 分钟后自动更新 CPU/GPU 驱动、固件、内核与用户态软件包；默认全开、可随时关闭，更新后不擅自重启；Live ISO 默认跳过。 |
| 🗣️ **Augus 语令** | 用中文直接说“打开深色模式，然后开启帧生成”“把远程控制设为只读”，先预览动作卡，确认后才执行，还能撤销。 |
| ❄️⚡ **Frost + Shift** | Frost 用 CRIU 检查点 / cgroup 冻结 / SIGSTOP 三级后端冻结程序并尽量释放内存（不支持时如实回退并说明）；Shift 会在 CPU / GPU 都能跑的负载之间做真实调度，还支持自己写插件。 |
| 🧬 **Breathe 先看后改** | 每条提案都能先看统一 diff，再在隔离沙箱里试跑（真实文件/主题/sysctl 写入到临时根，命令只记录不执行），确认无害后再决定是否应用。 |
| 🖐 **Augus Gesture 手势鼠标** | 默认关闭的摄像头手势控制：点指移动光标、捏合按住/松开左键、剪刀手右键、握拳按住；`augus-gesture stop` 一键急停。仓库不含手部关键点模型，需把本机 tracker 命令填进 `tracker_cmd`；先 `augus-gesture dry-run` 可看合成关键点会触发的事件。 |
| 🪟 **Wayland 诚实兼容** | 内置兼容判定层：X11 能力照常；Wayland 下如实告诉你哪些能力可用（portal / grim / wl-clipboard）、哪些停用，并给出 `augus-wayland-audit` 审计命令。 |

---

## 🎁 里面有哪些东西

- **日常软件**：Firefox、LibreOffice、GIMP、Inkscape、VLC、mpv、Thunar、终端、截图、Timeshift、GParted、btop、htop 等。
- **中文体验**：简体中文界面、fcitx5 拼音输入法，安装后按 `Ctrl+Space` 切换中英文。
- **Augus 自研应用**：Augus Hub 控制中心、Augus 设置、欢迎中心、灵动岛、Spotlight、初始设置向导、Augus 语令、快捷指令、AUGUS 快速使用、区域模拟、Augus Frost、Augus Shift、Augus Breathe、Augus RemoteDesk、Augus 自动更新和主题引擎。
- **AI 助手**：设置向导里可以填自己的 OpenAI 兼容 API；也集成了 OpenCode 编程助手（公开源码仓库不跟踪 206 MB 的可执行文件，自行构建时需要单独放置）。
- **桌面入口**：17 个 Augus 桌面入口、22 个 Dock 图标、14 张欢迎中心卡片、12 个设置分区、12 组内置软件清单，常用功能都能点得到。

### 🔄 自动更新怎么用

- 默认开启：开机约 2 分钟后由 `augus-autoupdate.timer` 自动检查并安装 CPU 微码、GPU 驱动/固件、内核 `linux-generic-hwe-26.04` 和 Ubuntu 用户态更新。
- 想关掉：⚙️ Augus 设置 → 🔄 自动更新 → 「⏸ 关闭开机更新」，或运行 `augus autoupdate disable`；也可以单独关闭驱动 / 内核 / 用户态三类更新。
- 不擅自重启：装完内核或微码后会在状态和下次开机提示需要重启；Live ISO 默认不执行自动更新。
- 诚实边界：只使用系统已配置的 Ubuntu 官方软件源，不换源、不跨发行版升级，也不安装第三方闭源源中没有的驱动。

---

## 🚀 第一次打开会看到什么

1. 选择界面语言（简体中文 / English）。
2. 选择国家与地区。
3. 选择是否启用 AI 智能助手（可以填 API，也可以跳过）。
4. 选择默认模式（推荐先用 `Work`）。
5. 阅读并同意用户许可。
6. 看到开源地址和内置软件清单，进入 Augus OS 桌面。

之后会自动打开欢迎中心，里面可以直接打开设置、安装系统、启动各个 Augus 应用。详细步骤见 [安装后设置教程](./AugusOS_安装后设置教程.txt)。

---

## 💻 怎么用上它

**当前状态：这是源码项目**；云主机已构建过基于 Ubuntu 26.04 LTS（resolute）的 V1.0.0 ISO，GitHub 仓库本身不托管大文件。想自己出包需要一台 Ubuntu 22.04+ x86_64 主机（需要 root、联网和至少 12 GB 空闲磁盘）：

```bash
cd augusos
sudo bash scripts/host-setup-ubuntu.sh    # 安装构建依赖，会切换 apt 到阿里云镜像
sudo bash scripts/build-ubuntu.sh         # 构建完整 ISO 流水线（默认 Ubuntu 26.04 LTS / resolute）
sudo bash scripts/build-ubuntu.sh --release=jammy   # 可选：Ubuntu 22.04 / noble=24.04（清单已校验）
python3 scripts/verify-packages.py --index-dir <Packages.gz 目录>   # 校验三份包清单
bash scripts/fetch-opencode.sh            # 可选：获取 OpenCode 二进制放进 ISO（不入库）
```

构建完成后生成：

```text
augusos/out/augusos-V1.0.0-amd64.iso
```

- **虚拟机体验**：用 QEMU 直接挂载 ISO。
- **真机体验**：写入 U 盘，或直接交给 Ventoy 启动。
- **Live 默认账户**：用户名 `augus`，密码 `augus`；安装到硬盘后请立即修改密码。
- 更完整的构建参数、目录结构和测试命令见 [开发者与贡献者指南](./DEVELOPERS.md)。

---

## ✅ 现在是什么状态

别把它想成“下载即用的正式发行版”，更准确的说法是：**一个完成度很高的源码项目，正在等待真实硬件和最终 ISO 验收。**

已经做到的：

- 最新 V1.0.0 功能（包括 RemoteDesk、Breathe、自动更新、区域模拟、快捷指令、快速使用、Frost、Shift、语令）都已经并入 `profile/airootfs` 源码。
- 默认基础系统已切换到 Ubuntu 26.04 LTS（codename `resolute`，内核 `linux-image-generic-hwe-26.04`）；`--release=jammy` / `--release=noble` 仍可选。
- P1 工作包已落地：构建链路参数化（`--release=resolute|noble|jammy` + 三份包清单 + 索引校验）、Wayland 兼容层与 RemoteDesk portal 后端、Frost CRIU 后端、Shift 插件系统、Breathe 可审阅 diff 与沙箱试跑；GitHub Actions CI 与 OpenCode 获取脚本也已就位。
- 自动测试全部通过（9 套）：构建链路 **60 项**、Wayland **58 项**、手势鼠标 **45 项**、Breathe **42 项**、区域模拟 **20 项**、Shift **15 项**、Frost **14 项**、RemoteDesk **14 项**、自动更新 **11 组**；Python / Shell 语法检查通过。

还没做到的：

- 最终 ISO 已在云主机上空跑打包成功：默认 Ubuntu 26.04 LTS / resolute 版 2.75 GiB 双引导（内核 vmlinuz-7.0.0-56-generic，sha256 `f88b8ed88374e61b0774d483b6ffb2ad99e8d12875854a8375b8fe3b3156b971`），旧 jammy 版 2.27 GiB 也打包过；但都没有在虚拟机/真机里启动实测，也没有经过真实 Xfce 桌面逐项点验。
- GTK 界面目前主要用无头 GTK stub 验证逻辑；ufw、Kill-Switch 用模拟命令验证规则。
- 真实手机浏览器、公网 IPv6 入口、Safari 信任自签证书、真实外部节点和真实 nftables 防火墙仍待真机验收。
- 自动更新的真实开机 systemd 定时执行、真实 apt 升级 NVIDIA/AMD 驱动与内核重启仍待在实机/最终 ISO 验收（当前用 fake apt/ubuntu-drivers/systemctl 与 GTK stub 验证）。
- Wayland 兼容层目前用伪造 `gdbus` / 假工具目录验证探测与降级逻辑；真实 GNOME/KDE/Xfce Wayland 合成器下的 portal 授权弹窗、PipeWire 出帧与输入注入尚未实机验收。
- Frost 的 CRIU 后端用 fake `criu` 验证参数、检查点目录与失败回退，真实 CRIU dump/restore 尚未在 root 实机验收。
- Ubuntu 26.04 LTS（resolute，当前默认）已在云主机上完成 debootstrap + chroot 装包 + airootfs 定制 + squashfs + 双引导 ISO 打包（build-target 写入 resolute / 26.04 / linux-generic-hwe-26.04），未做虚拟机/真机启动；`--release=noble` 只验证了包清单在对应 Ubuntu 索引中全部存在以及构建配置解析，未做 ISO 构建与启动。
- 摄像头手势鼠标（Augus Gesture）已实现引擎、CLI 与 45 项自动化测试（默认关闭），但仓库不包含关键点模型与摄像头采集，真实摄像头 + `/dev/uinput` 实机验收尚未进行。
- `macos-de` 合成器仍是实验路线，暂不进入默认 ISO。

---

## 📚 文档

| 想了解 | 看这里 |
|---|---|
| 安装后怎么设置、每个应用怎么用 | [AugusOS_安装后设置教程.txt](./AugusOS_安装后设置教程.txt) |
| 架构、构建、测试、贡献流程 | [DEVELOPERS.md](./DEVELOPERS.md) |
| 每个版本具体改了什么、怎么验证 | [V1.0.0_新增与验证说明.txt](./V1.0.0_新增与验证说明.txt) |
| 四模式、灵动岛与整体设计目标 | [AugusOS_开发目标_四模式与灵动岛.txt](./AugusOS_开发目标_四模式与灵动岛.txt) |

---

## 🤝 参与和许可

- 欢迎提交 Issue 或 Pull Request；提交前请先读一遍 [DEVELOPERS.md](./DEVELOPERS.md) 的测试与安全约定。
- 项目自有脚本、主题与配置使用 **GNU General Public License v2.0（GPL-2.0）**。
- 内置的 RemoteDesk for Linux v2.1.0 保留其原始 `LICENSE`，位于 `augusos/profile/airootfs/usr/local/lib/augusos/remotedesk/LICENSE`。

**Augus OS 27 January · V1.0.0**

*Keep the version. Keep breathing.*
