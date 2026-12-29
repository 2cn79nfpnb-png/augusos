#!/usr/bin/env bash
# Augus OS 27 —— Ubuntu/Debian 构建脚本
#
# 用法:
#   sudo ./build-ubuntu.sh                # 标准构建
#   sudo ./build-ubuntu.sh --clean        # 清理后重建
#   sudo ./build-ubuntu.sh --no-macos-de  # 不打包 macos-de 源码
#
# 要求: 在 Ubuntu 22.04+ 或 Debian 12+ 上运行
#   sudo apt install live-build xorriso squashfs-tools

set -euo pipefail

# 颜色
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log()  { echo -e "${BLUE}[build-ubuntu]${NC} $*"; }
ok()   { echo -e "${GREEN}[✓]${NC} $*"; }
warn() { echo -e "${YELLOW}[!]${NC} $*"; }
err()  { echo -e "${RED}[✗]${NC} $*"; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROFILE_DIR="$PROJECT_ROOT/profile"
WORK_DIR="$PROJECT_ROOT/work-ubuntu"
OUT_DIR="$PROJECT_ROOT/out"
LB_DIR="$WORK_DIR/augusos-lb"
MACOS_DE_SRC="$PROJECT_ROOT/../macos-de"

# Ubuntu 基础版本
UBUNTU_CODENAME="${UBUNTU_CODENAME:-noble}"

# 解析参数
CLEAN=0
INCLUDE_MACOS_DE=1
for arg in "$@"; do
    case "$arg" in
        --clean)        CLEAN=1 ;;
        --no-macos-de)  INCLUDE_MACOS_DE=0 ;;
        *) err "未知参数: $arg"; exit 1 ;;
    esac
done

# ===== 1. 环境检查 =====
check_env() {
    log "检查 Ubuntu/Debian 构建环境..."

    # 检查 live-build
    if ! command -v lb >/dev/null 2>&1; then
        err "未找到 live-build (lb)。请安装: sudo apt install live-build"
        exit 1
    fi

    # 检查必要工具
    for cmd in xorriso squashfs-tools rsync; do
        if ! command -v "$cmd" >/dev/null 2>&1; then
            err "缺少工具: $cmd，请安装: sudo apt install $cmd"
            exit 1
        fi
    done

    # 必须是 root
    if [[ $EUID -ne 0 ]]; then
        err "必须以 root 运行！请使用: sudo ./build-ubuntu.sh"
        exit 1
    fi

    ok "环境检查通过 (Ubuntu codename: $UBUNTU_CODENAME)"
}

# ===== 2. 清理 =====
do_clean() {
    if [[ $CLEAN -eq 1 ]]; then
        log "清理旧的构建产物..."
        rm -rf "$WORK_DIR"
        ok "清理完成"
    fi
    mkdir -p "$WORK_DIR" "$OUT_DIR"
}

# ===== 3. 初始化 live-build =====
init_lb() {
    log "初始化 live-build 工作目录..."
    mkdir -p "$LB_DIR"
    cd "$LB_DIR"

    # 初始化 live-build 配置
    lb config \
        --distribution "$UBUNTU_CODENAME" \
        --architecture amd64 \
        --archive-areas "main restricted universe multiverse" \
        --bootstrap-fallback \
        --iso-volume "AUGUSOS_27" \
        --iso-application "Augus OS 27 Live/Install ISO" \
        --iso-publisher "Augus OS Project" \
        --linux-flavours generic \
        --debian-installer none \
        --security true \
        --updates true \
        --backports false \
        --source false

    ok "live-build 配置完成"
}

# ===== 4. 配置包列表 =====
configure_packages() {
    log "配置软件包列表..."

    local pkg_list="$LB_DIR/config/package-lists/augusos.list.chroot"
    mkdir -p "$(dirname "$pkg_list")"

    # 从 packages.ubuntu 读取包列表（去掉注释和空行）
    local ubuntu_pkgs="$PROFILE_DIR/packages.ubuntu"
    if [[ -f "$ubuntu_pkgs" ]]; then
        grep -v '^\s*#' "$ubuntu_pkgs" | grep -v '^\s*$' > "$pkg_list"
        ok "已写入 $(wc -l < "$pkg_list") 个包"
    else
        err "未找到 $ubuntu_pkgs"
        exit 1
    fi
}

# ===== 5. 集成 airootfs 定制 =====
integrate_customization() {
    log "集成 Augus OS 定制..."

    local chroot_dir="$LB_DIR/config/includes.chroot"
    local installer_dir="$LB_DIR/config/includes.installer"

    # ===== chroot 内文件 =====
    # Plymouth 主题
    mkdir -p "$chroot_dir/usr/share/plymouth/themes/augusos"
    cp "$PROFILE_DIR/airootfs/usr/share/plymouth/themes/augusos/"* \
       "$chroot_dir/usr/share/plymouth/themes/augusos/" 2>/dev/null || true

    # 壁纸
    mkdir -p "$chroot_dir/usr/share/backgrounds/augusos"
    cp "$PROFILE_DIR/airootfs/usr/share/backgrounds/augusos/"* \
       "$chroot_dir/usr/share/backgrounds/augusos/" 2>/dev/null || true

    # 图标（SVG + PNG）
    mkdir -p "$chroot_dir/usr/share/icons/hicolor/scalable/apps"
    cp "$PROFILE_DIR/airootfs/usr/share/icons/hicolor/scalable/apps/"*.svg \
       "$chroot_dir/usr/share/icons/hicolor/scalable/apps/" 2>/dev/null || true
    mkdir -p "$chroot_dir/usr/share/icons/hicolor/64x64/apps"
    cp "$PROFILE_DIR/airootfs/usr/share/icons/hicolor/scalable/apps/"*.svg \
       "$chroot_dir/usr/share/icons/hicolor/64x64/apps/" 2>/dev/null || true

    # Calamares 品牌资源（SVG + QML + branding.desc）
    mkdir -p "$chroot_dir/usr/share/calamares/branding/augusos"
    cp "$PROFILE_DIR/airootfs/usr/share/calamares/branding/augusos/"*.svg \
       "$chroot_dir/usr/share/calamares/branding/augusos/" 2>/dev/null || true
    cp "$PROFILE_DIR/airootfs/usr/share/calamares/branding/augusos/branding.desc" \
       "$chroot_dir/usr/share/calamares/branding/augusos/" 2>/dev/null || true
    cp "$PROFILE_DIR/airootfs/usr/share/calamares/branding/augusos/show.qml" \
       "$chroot_dir/usr/share/calamares/branding/augusos/" 2>/dev/null || true

    # Calamares 模块配置
    mkdir -p "$chroot_dir/etc/calamares/modules"
    cp "$PROFILE_DIR/airootfs/etc/calamares/modules/"*.conf \
       "$chroot_dir/etc/calamares/modules/" 2>/dev/null || true
    cp "$PROFILE_DIR/airootfs/etc/calamares/settings.conf" \
       "$chroot_dir/etc/calamares/" 2>/dev/null || true

    # Ubuntu 专用：将 packages.conf 的 backend 从 pacman 改为 apt
    local pkg_conf="$chroot_dir/etc/calamares/modules/packages.conf"
    if [[ -f "$pkg_conf" ]]; then
        sed -i 's/^backend: pacman/backend: apt/' "$pkg_conf"
        sed -i 's/^pacmanConf:/# pacmanConf:/' "$pkg_conf"
        sed -i 's/^# aptBackend: apt-get/aptBackend: apt-get/' "$pkg_conf"
        sed -i 's/^# aptConf: \/etc\/apt\/apt.conf/aptConf: \/etc\/apt\/apt.conf/' "$pkg_conf"
        ok "packages.conf 已切换为 apt 后端"
    fi

    # Ubuntu 专用：将 displaymanager.conf 的 sddm 改为 lightdm
    local dm_conf="$chroot_dir/etc/calamares/modules/displaymanager.conf"
    if [[ -f "$dm_conf" ]]; then
        sed -i 's/^displaymanager: sddm/displaymanager: lightdm/' "$dm_conf"
        ok "displaymanager.conf 已切换为 lightdm"
    fi

    # 自动安装脚本
    mkdir -p "$chroot_dir/usr/local/bin"
    cp "$PROFILE_DIR/airootfs/usr/local/bin/augus-auto-install" \
       "$chroot_dir/usr/local/bin/" 2>/dev/null || true
    cp "$PROFILE_DIR/airootfs/usr/local/bin/augus-auto-install-trigger" \
       "$chroot_dir/usr/local/bin/" 2>/dev/null || true
    chmod 755 "$chroot_dir/usr/local/bin/augus-auto-install" 2>/dev/null || true
    chmod 755 "$chroot_dir/usr/local/bin/augus-auto-install-trigger" 2>/dev/null || true

    # ===== macOS-DE 源码 =====
    if [[ $INCLUDE_MACOS_DE -eq 1 ]] && [[ -d "$MACOS_DE_SRC" ]]; then
        mkdir -p "$chroot_dir/usr/share/macos-de-src"
        rsync -a --exclude="target" --exclude=".git" \
            "$MACOS_DE_SRC/" "$chroot_dir/usr/share/macos-de-src/"
        ok "macOS-DE 源码已集成"
    fi

    # ===== chroot 后期脚本 =====
    local hooks_dir="$LB_DIR/config/hooks/normal"
    mkdir -p "$hooks_dir"

    cat > "$hooks_dir/01-augusos-setup.hook.chroot" << 'HOOKEOF'
#!/bin/sh
set -e

# 设置 Plymouth 主题
if command -v plymouth-set-default-theme >/dev/null 2>&1; then
    plymouth-set-default-theme augusos 2>/dev/null || true
else
    # Ubuntu 使用 update-alternatives
    update-alternatives --set default.plymouth /usr/share/plymouth/themes/augusos/augusos.plymouth 2>/dev/null || true
fi

# 创建 augus 用户
if ! id augus >/dev/null 2>&1; then
    useradd -m -s /bin/bash augus
    echo "augus:augus" | chpasswd
    usermod -aG sudo,audio,video,netdev augus
fi

# 设置 hostname
echo "augusos" > /etc/hostname

# os-release
cat > /etc/os-release << 'OSRELEASE'
NAME="Augus OS"
VERSION="V1.0.0"
ID=augusos
ID_LIKE=ubuntu
PRETTY_NAME="Augus OS 27 January"
VERSION_ID="V1.0.0"
HOME_URL=""
SUPPORT_URL=""
BUG_REPORT_URL=""
OSRELEASE

# 启用服务
systemctl enable NetworkManager 2>/dev/null || true
if systemctl is-enabled lightdm 2>/dev/null; then
    systemctl enable lightdm 2>/dev/null || true
    # 配置 lightdm 自动登录
    mkdir -p /etc/lightdm/lightdm.conf.d
    cat > /etc/lightdm/lightdm.conf.d/50-augusos-autologin.conf << 'LIGHTDMEOF'
[Seat:*]
autologin-user=augus
autologin-session=macos-de
pam-service=lightdm-autologin
LIGHTDMEOF
elif systemctl is-enabled gdm 2>/dev/null; then
    systemctl enable gdm 2>/dev/null || true
else
    systemctl enable lightdm 2>/dev/null || true
fi
systemctl enable plymouth 2>/dev/null || true
systemctl enable augos-auto-install 2>/dev/null || true

# 创建 lightdm-autologin PAM 服务
if [[ ! -f /etc/pam.d/lightdm-autologin ]]; then
    cat > /etc/pam.d/lightdm-autologin << 'PAMEOF'
auth    sufficient pam_permit.so
account include lightdm
password include lightdm
session include lightdm
PAMEOF
fi

# 32 位架构（Wine 需要）
dpkg --add-architecture i386 2>/dev/null || true

# 添加 plymouth 到 initramfs
echo 'plymouth' >> /etc/initramfs-tools/modules 2>/dev/null || true

# GRUB 默认参数添加 quiet splash
if [[ -f /etc/default/grub ]]; then
    sed -i 's/GRUB_CMDLINE_LINUX_DEFAULT=""/GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"/' /etc/default/grub 2>/dev/null || true
    sed -i 's/GRUB_CMDLINE_LINUX_DEFAULT="quiet"/GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"/' /etc/default/grub 2>/dev/null || true
fi

# 自动安装服务（systemd unit）
cat > /etc/systemd/system/augos-auto-install.service << 'SVCEOF'
[Unit]
Description=Augus OS Auto Install
After=network-online.target
Wants=network-online.target
ConditionKernelCommandLine=augos.auto=1

[Service]
Type=oneshot
ExecStart=/usr/local/bin/augus-auto-install-trigger
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
SVCEOF

echo "Augus OS chroot 定制完成"
HOOKEOF
    chmod 755 "$hooks_dir/01-augos-setup.hook.chroot"

    # ===== GRUB 配置 =====
    local grub_dir="$LB_DIR/config/includes.binary/boot/grub"
    mkdir -p "$grub_dir"

    cat > "$grub_dir/grub.cfg" << 'GRUBEOF'
set default=0
set timeout=10

menuentry "Augus OS 27 · Live 模式" {
    linux /casper/vmlinuz boot=casper quiet splash ---
    initrd /casper/initrd
}

menuentry "Augus OS 27 · 自动安装" {
    linux /casper/vmlinuz boot=casper augos.auto=1 quiet splash ---
    initrd /casper/initrd
}

menuentry "Augus OS 27 · 安全图形模式" {
    linux /casper/vmlinuz boot=casper nomodeset quiet splash ---
    initrd /casper/initrd
}
GRUBEOF

    # ===== ISO 引导配置（syslinux for BIOS）=====
    local isolinux_dir="$LB_DIR/config/includes.binary/isolinux"
    mkdir -p "$isolinux_dir"

    cat > "$isolinux_dir/isolinux.cfg" << 'ISEOF'
DEFAULT vesamenu.c32
TIMEOUT 100
PROMPT 0

LABEL live
    MENU LABEL Augus OS 27 ^Live 模式
    KERNEL /casper/vmlinuz
    APPEND boot=casper quiet splash ---

LABEL auto
    MENU LABEL Augus OS 27 ^自动安装
    KERNEL /casper/vmlinuz
    APPEND boot=casper augos.auto=1 quiet splash ---

LABEL safe
    MENU LABEL Augus OS 27 ^安全图形模式
    KERNEL /casper/vmlinuz
    APPEND boot=casper nomodeset quiet splash ---
ISEOF

    ok "定制文件集成完成"
}

# ===== 6. 构建 ISO =====
build_iso() {
    log "开始构建 ISO (这可能需要 1~2 小时)..."

    cd "$LB_DIR"

    # live-build 构建
    if ! lb build 2>&1; then
        err "lb build 执行失败！"
        err "请检查网络连接和镜像源配置"
        exit 1
    fi

    # 查找生成的 ISO
    local iso_file
    iso_file=$(ls -1 "$LB_DIR"/*.iso 2>/dev/null | head -1)

    if [[ -z "$iso_file" ]]; then
        err "未找到生成的 ISO 文件！"
        err "请检查 $LB_DIR 目录"
        exit 1
    fi

    # 复制到输出目录
    local out_iso="$OUT_DIR/augusos-27.0-ubuntu-x86_64.iso"
    cp "$iso_file" "$out_iso"

    ok "ISO 构建完成: $out_iso"
}

# ===== 7. 验证产物 =====
verify_iso() {
    log "验证 ISO 产物..."

    local iso_file="$OUT_DIR/augusos-27.0-ubuntu-x86_64.iso"

    if [[ ! -f "$iso_file" ]]; then
        err "ISO 文件不存在: $iso_file"
        exit 1
    fi

    local size
    size=$(du -h "$iso_file" | cut -f1)

    if [[ $(stat -c %s "$iso_file") -lt 200000000 ]]; then
        warn "ISO 文件异常小（<200MB），可能不完整: $size"
    fi

    ok "ISO 文件验证通过: $iso_file ($size)"

    log "================================================"
    ok "Augus OS 27 (Ubuntu) ISO 构建成功！"
    log "================================================"
    log "ISO 文件: $iso_file"
    log "大小: $size"
    log ""
    log "在 VMware 中测试:"
    log "  直接挂载 ISO 启动虚拟机"
    log ""
    log "写入 U 盘:"
    log "  sudo dd if=$iso_file of=/dev/sdX bs=4M status=progress"
    log "  sync"
    log "================================================"
}

# ===== 主流程 =====
cd "$PROJECT_ROOT"
check_env "$@"
do_clean
init_lb
configure_packages
integrate_customization
build_iso
verify_iso
