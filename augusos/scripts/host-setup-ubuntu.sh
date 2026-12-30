#!/usr/bin/env bash
# Augus OS 27 —— 云电脑/构筑机 host 依赖安装（可重复执行，防环境回滚）
#
# 用法:
#   sudo ./host-setup-ubuntu.sh            # 仅装 ISO 构建工具
#   sudo ./host-setup-ubuntu.sh --preview  # 额外装本机 Xfce 预览环境（Xvfb 截图用）
#
# 说明: 云电脑的根文件系统可能在沙箱重启后回到初始快照，本脚本幂等，
#       回滚后重新执行即可在 ~1 分钟内恢复构建能力。

set -euo pipefail

PREVIEW=0
[[ "${1:-}" == "--preview" ]] && PREVIEW=1

MIRROR="${AUGUS_APT_MIRROR:-http://mirrors.aliyun.com/ubuntu/}"
CODENAME="${AUGUS_HOST_CODENAME:-jammy}"
WORK_ASSETS="${AUGUS_HOST_ASSETS:-${TMPDIR:-/tmp}/augus-host-assets}"

echo "[host-setup] 写入 $MIRROR 软件源 ($CODENAME)..."
cat > /etc/apt/sources.list <<EOF
deb $MIRROR $CODENAME main restricted universe multiverse
deb $MIRROR $CODENAME-updates main restricted universe multiverse
deb $MIRROR $CODENAME-backports main restricted universe multiverse
deb $MIRROR $CODENAME-security main restricted universe multiverse
EOF

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq

# ISO 构建工具链
apt-get install -y -qq --no-install-recommends \
    debootstrap xorriso squashfs-tools mtools dosfstools \
    syslinux-common isolinux grub-efi-amd64-bin grub-pc-bin grub-common \
    rsync kmod file librsvg2-bin imagemagick xz-utils zstd cpio \
    ca-certificates curl wget gnupg \
    qemu-system-x86 ovmf qemu-utils

if [[ "${2:-}" == "--rust" || "${1:-}" == "--rust" ]]; then
    echo "[host-setup] 安装 macos-de 编译依赖..."
    apt-get install -y -qq --no-install-recommends \
        build-essential pkg-config meson ninja-build hwdata \
        libwayland-dev libinput-dev libdrm-dev libgbm-dev libudev-dev \
        libegl1-mesa-dev libgles2-mesa-dev libfontconfig1-dev libxkbcommon-dev \
        libssl-dev clang llvm libclang-dev libxkbcommon-x11-dev libpixman-1-dev \
        libseat-dev libdbus-1-dev
    if ! pkg-config --exists libdisplay-info; then
        mkdir -p "$WORK_ASSETS/deps"
        cd "$WORK_ASSETS/deps"
        curl -sL -m 120 -o libdisplay-info-0.2.0.tar.gz \
            https://gitlab.freedesktop.org/emersion/libdisplay-info/-/archive/0.2.0/libdisplay-info-0.2.0.tar.gz
        rm -rf libdisplay-info-0.2.0 && tar xzf libdisplay-info-0.2.0.tar.gz
        cd libdisplay-info-0.2.0
        meson setup build --prefix=/usr/local >/dev/null
        ninja -C build >/dev/null
        ninja -C build install >/dev/null
        ldconfig
    fi
    pkg-config --modversion libdisplay-info
fi

if [[ "$PREVIEW" == "1" ]]; then
    echo "[host-setup] 安装本机 Xfce 预览环境..."
    apt-get install -y -qq --no-install-recommends \
        xfce4-session xfwm4 xfdesktop4 xfce4-panel xfce4-settings xfce4-terminal \
        thunar xfce4-appfinder picom plank xfwm4-theme-breeze papirus-icon-theme \
        fonts-noto-cjk fonts-noto-color-emoji lightdm slick-greeter dbus-x11 xfconf \
        xfce4-notifyd xfce4-screenshooter xfce4-whiskermenu-plugin \
        xfce4-pulseaudio-plugin xfce4-taskmanager mousepad ristretto \
        gnome-calculator atril engrampa pavucontrol network-manager-gnome \
        xvfb x11-utils x11-xserver-utils xdotool scrot
fi

echo "[host-setup] 完成: $(xorriso -version 2>/dev/null | head -1)"