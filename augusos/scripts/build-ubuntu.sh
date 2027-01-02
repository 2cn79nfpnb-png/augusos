#!/usr/bin/env bash
# Augus OS 27 January —— Ubuntu Live/Install ISO 构建脚本（默认 resolute 26.04 LTS）
# =============================================================================
# 不依赖 live-build：自建 debootstrap → chroot → squashfs(casper) → xorriso 混合 ISO 流水线。
#
# 用法:
#   sudo ./build-ubuntu.sh [--release=<jammy|noble|resolute>] [--clean]
#                          [--no-macos-de|--with-macos-de] [--stage=packages]
#   ./build-ubuntu.sh --print-config      # 非 root：只打印解析后的目标配置并退出
#
#   --release=<codename>  目标 Ubuntu 发行版（默认 resolute；也可用环境变量
#                          AUGUS_RELEASE / 既有 UBUNTU_CODENAME 覆盖）：
#                           resolute→ 26.04 LTS（默认），linux-image-generic-hwe-26.04
#                           noble   → 24.04，linux-image-generic-hwe-24.04
#                           jammy   → 22.04，linux-image-generic-hwe-22.04
#                         内核元包名均经 Ubuntu 官方 Packages 索引实测存在。
#
# 产物（版本号/卷标固定 V1.0.0，与目标发行版无关）:
#   out/augusos-V1.0.0-amd64.iso    BIOS + UEFI 双启动混合 ISO
#
# 要求: Ubuntu host，先执行 scripts/host-setup-ubuntu.sh
#   apt: debootstrap xorriso squashfs-tools syslinux-common isolinux grub-efi-amd64-bin
#        grub-common dosfstools mtools rsync zstd

set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; CYAN='\033[0;36m'; NC='\033[0m'
log()  { echo -e "${BLUE}[build-ubuntu]${NC} $*"; }
ok()   { echo -e "${GREEN}[✓]${NC} $*"; }
warn() { echo -e "${YELLOW}[!]${NC} $*"; }
err()  { echo -e "${RED}[✗]${NC} $*" >&2; }
step() { echo -e "\n${CYAN}════════ $* ════════${NC}"; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROFILE_DIR="$PROJECT_ROOT/profile"
WORK_DIR="${AUGUS_WORK_DIR:-$PROJECT_ROOT/work-ubuntu}"
ROOTFS="$WORK_DIR/rootfs"
ISO_STAGE="$WORK_DIR/iso"
OUT_DIR="$PROJECT_ROOT/out"
MACOS_DE_SRC="$PROJECT_ROOT/../macos-de"

MIRROR="${AUGUS_APT_MIRROR:-http://mirrors.aliyun.com/ubuntu/}"
SEC_MIRROR="${AUGUS_APT_SEC_MIRROR:-$MIRROR}"
ISO_VOLID="AUGUS_OS_27JAN"
ISO_VERSION="V1.0.0"
ISO_FILE="augusos-V1.0.0-amd64.iso"
HOSTNAME_AUGUS="augusos"
LIVE_USER="augus"

CLEAN=0
INCLUDE_MACOS_DE=0
STOP_STAGE=""
PRINT_CONFIG=0
RELEASE_ARG=""
for arg in "$@"; do
    case "$arg" in
        --clean)       CLEAN=1 ;;
        --no-macos-de) INCLUDE_MACOS_DE=0 ;;
        --with-macos-de) INCLUDE_MACOS_DE=1 ;;
        --stage=*)     STOP_STAGE="${arg#--stage=}" ;;
        --release=*)   RELEASE_ARG="${arg#--release=}" ;;
        --print-config) PRINT_CONFIG=1 ;;
        -h|--help)     sed -n '2,24p' "$0"; exit 0 ;;
        *) err "未知参数: $arg"; exit 1 ;;
    esac
done

# ---- 构建目标（Ubuntu 发行版）参数化 ----
# 优先级: --release= 参数 > AUGUS_RELEASE 环境变量 > 既有 UBUNTU_CODENAME 环境变量 > 默认 resolute（26.04 LTS）
UBUNTU_CODENAME="${RELEASE_ARG:-${AUGUS_RELEASE:-${UBUNTU_CODENAME:-resolute}}}"
case "$UBUNTU_CODENAME" in
    jammy)
        UBUNTU_RELEASE="22.04"
        KERNEL_IMAGE_PACKAGE="linux-image-generic-hwe-22.04"
        AUTOUPDATE_KERNEL_PACKAGE="linux-generic-hwe-22.04"
        ;;
    noble)
        UBUNTU_RELEASE="24.04"
        KERNEL_IMAGE_PACKAGE="linux-image-generic-hwe-24.04"
        AUTOUPDATE_KERNEL_PACKAGE="linux-generic-hwe-24.04"
        ;;
    resolute)
        UBUNTU_RELEASE="26.04"
        KERNEL_IMAGE_PACKAGE="linux-image-generic-hwe-26.04"
        AUTOUPDATE_KERNEL_PACKAGE="linux-generic-hwe-26.04"
        ;;
    *) err "未知 --release=$UBUNTU_CODENAME（可选: jammy / noble / resolute）"; exit 1 ;;
esac
PACKAGE_LIST="$PROFILE_DIR/packages.$UBUNTU_CODENAME"
# 宿主 debootstrap 较旧（如 Ubuntu 22.04 自带的 1.0.126）时没有 noble/resolute 脚本：
# 若 /opt/augusos-debootstrap 下放了新版 debootstrap（debootstrap_1.0.14x_all.deb 解包），自动改用之。
DEBOOTSTRAP_BIN="debootstrap"
DEBOOTSTRAP_DATA_DIR=""
if [[ ! -f "/usr/share/debootstrap/scripts/$UBUNTU_CODENAME" && -x /opt/augusos-debootstrap/usr/sbin/debootstrap ]]; then
    DEBOOTSTRAP_BIN="/opt/augusos-debootstrap/usr/sbin/debootstrap"
    DEBOOTSTRAP_DATA_DIR="/opt/augusos-debootstrap/usr/share/debootstrap"
fi
[[ "$INCLUDE_MACOS_DE" == "1" ]] && warn "macos-de 源码尚未编译通过，默认不放进 ISO"

# 非 root 干跑：只输出解析后的目标配置，不触碰系统（便于测试 / 调试）
if [[ "$PRINT_CONFIG" == "1" ]]; then
    echo "codename=$UBUNTU_CODENAME"
    echo "release=$UBUNTU_RELEASE"
    echo "kernel_image_package=$KERNEL_IMAGE_PACKAGE"
    echo "kernel_package=$AUTOUPDATE_KERNEL_PACKAGE"
    echo "package_list=$PACKAGE_LIST"
    exit 0
fi

# ---------------------------------------------------------------------------
# 基础工具函数
# ---------------------------------------------------------------------------
CHROOT_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

in_chroot() {
    chroot "$ROOTFS" /usr/bin/env -i \
        HOME=/root TERM=xterm PATH="$CHROOT_PATH" LANG=C.UTF-8 LC_ALL=C.UTF-8 \
        DEBIAN_FRONTEND=noninteractive \
        AUGUS_UBUNTU_CODENAME="$UBUNTU_CODENAME" \
        AUGUS_UBUNTU_RELEASE="$UBUNTU_RELEASE" \
        AUGUS_KERNEL_PACKAGE="$AUTOUPDATE_KERNEL_PACKAGE" \
        "$@"
}

MOUNTS_DONE=0
mount_pseudo_fs() {
    [[ "$MOUNTS_DONE" == "1" ]] && return 0
    mkdir -p "$ROOTFS/dev" "$ROOTFS/run" "$ROOTFS/sys" "$ROOTFS/tmp"
    # 本环境禁止 mount -t proc，但 rbind /dev 可用；没有 /proc 也能跑 apt/dpkg
    mount --rbind /dev "$ROOTFS/dev" 2>/dev/null || warn "/dev rbind 失败（继续）"
    mount -t tmpfs tmpfs "$ROOTFS/run" 2>/dev/null || true
    mount --rbind /sys "$ROOTFS/sys" 2>/dev/null || true
    mount -t tmpfs tmpfs "$ROOTFS/tmp" 2>/dev/null || true
    MOUNTS_DONE=1
}

force_unmount_dir() {
    local d="$1" i
    umount -R -l "$d" 2>/dev/null || true
    for i in 1 2 3 4; do
        [[ -d "$d" ]] || break
        grep -q " $d " /proc/self/mountinfo 2>/dev/null || break
        umount -l "$d" 2>/dev/null || true
    done
}
unmount_pseudo_fs() {
    [[ "$MOUNTS_DONE" == "1" ]] || return 0
    # 逐个挂载点懒卸载（嵌套 rbind 时 umount -R 可能报 not mounted 而残留）
    for d in dev sys run tmp; do
        force_unmount_dir "$ROOTFS/$d"
    done
    MOUNTS_DONE=0
}
cleanup() { unmount_pseudo_fs; }
trap cleanup EXIT

stage_done() { [[ -f "$WORK_DIR/.stage-$1" ]]; }
mark_stage() { touch "$WORK_DIR/.stage-$1"; }

# ---------------------------------------------------------------------------
# 0. 环境检查
# ---------------------------------------------------------------------------
check_env() {
    step "0/9 环境检查"
    if [[ "$(id -u)" != "0" ]]; then err "请用 sudo 运行"; exit 1; fi
    local missing=0
    for c in debootstrap mksquashfs xorriso rsync zstd grub-mkstandalone mkfs.fat mcopy; do
        if ! command -v "$c" >/dev/null 2>&1; then err "缺少命令: $c（请先运行 scripts/host-setup-ubuntu.sh）"; missing=1; fi
    done
    [[ "$missing" == "1" ]] && exit 1
    [[ -f "$PACKAGE_LIST" ]] || { err "缺少包清单 $PACKAGE_LIST"; exit 1; }
    # 包清单与 Ubuntu 索引一致性校验：提供 AUGUS_INDEX_DIR 时执行；无索引目录则跳过并警告，不阻塞构建
    if [[ -n "${AUGUS_INDEX_DIR:-}" && -d "$AUGUS_INDEX_DIR" ]]; then
        if command -v python3 >/dev/null 2>&1; then
            python3 "$SCRIPT_DIR/verify-packages.py" --index-dir "$AUGUS_INDEX_DIR" \
                --profile-dir "$PROFILE_DIR" --codename "$UBUNTU_CODENAME" \
                || { err "包清单校验未通过（见上方报告）"; exit 1; }
        else
            warn "未找到 python3，跳过包清单校验"
        fi
    else
        warn "未提供 Ubuntu 包索引目录（AUGUS_INDEX_DIR），跳过清单存在性校验（不阻塞构建）"
    fi
    if [[ "$DEBOOTSTRAP_BIN" != "debootstrap" ]]; then
        log "宿主 debootstrap 无 $UBUNTU_CODENAME 脚本，改用 $DEBOOTSTRAP_BIN（DEBOOTSTRAP_DIR=$DEBOOTSTRAP_DATA_DIR）"
    fi
    ok "工具齐全：$(xorriso -version 2>/dev/null | awk '/xorriso version/{print $0; exit}')"
}

# ---------------------------------------------------------------------------
# 1. debootstrap 基础系统
# ---------------------------------------------------------------------------
stage_debootstrap() {
    step "1/9 debootstrap $UBUNTU_CODENAME minbase"
    mkdir -p "$WORK_DIR" "$OUT_DIR"
    if stage_done debootstrap && [[ -x "$ROOTFS/bin/bash" ]]; then
        ok "已存在，跳过"; return 0
    fi
    # 【安全】先卸载可能残留的伪文件系统挂载（例如上次中断遗留的 $ROOTFS/dev 是宿主 /dev 的 rbind），
    # 否则 rm -rf 会穿透挂载点把宿主 /dev 里的设备节点全部删光。
    unmount_pseudo_fs
    for d in dev sys run tmp; do force_unmount_dir "$ROOTFS/$d"; done
    rm -rf "$ROOTFS"
    mkdir -p "$WORK_DIR/debootstrap-cache" "$ROOTFS/dev"
    # 本沙箱禁止 mknod：先把宿主 /dev rbind 进目标（setup_devices_simple 会跳过已存在的设备），
    # 并用 container=lxc 让 debootstrap 跳过 mknod 自检。
    mount --rbind /dev "$ROOTFS/dev" 2>/dev/null || warn "/dev rbind 失败"
    MOUNTS_DONE=1   # 交给 EXIT trap 兜底卸载：debootstrap 中途失败也不会把 /dev 挂载留在 rootfs 里被 rm -rf 穿透
    if [[ -n "$DEBOOTSTRAP_DATA_DIR" ]]; then
        container=lxc DEBOOTSTRAP_DIR="$DEBOOTSTRAP_DATA_DIR" "$DEBOOTSTRAP_BIN" --variant=minbase --arch=amd64 \
            --cache-dir="$WORK_DIR/debootstrap-cache" \
            "$UBUNTU_CODENAME" "$ROOTFS" "$MIRROR"
    else
        container=lxc "$DEBOOTSTRAP_BIN" --variant=minbase --arch=amd64 \
            --cache-dir="$WORK_DIR/debootstrap-cache" \
            "$UBUNTU_CODENAME" "$ROOTFS" "$MIRROR"
    fi
    umount -R "$ROOTFS/dev" 2>/dev/null || true
    MOUNTS_DONE=0
    mark_stage debootstrap
    ok "debootstrap 完成：$(du -sh "$ROOTFS" | cut -f1)"
}

# ---------------------------------------------------------------------------
# 2. chroot 内配置源 + 安装软件包
# ---------------------------------------------------------------------------
prepare_rootfs_files() {
    mkdir -p "$ROOTFS/etc/apt" "$ROOTFS/etc/apt/sources.list.d" "$ROOTFS/usr/sbin"
    cat > "$ROOTFS/etc/apt/sources.list" <<EOF
deb $MIRROR $UBUNTU_CODENAME main restricted universe multiverse
deb $MIRROR $UBUNTU_CODENAME-updates main restricted universe multiverse
deb $MIRROR $UBUNTU_CODENAME-backports main restricted universe multiverse
deb $SEC_MIRROR $UBUNTU_CODENAME-security main restricted universe multiverse
EOF
    rm -f "$ROOTFS/etc/apt/sources.list.d"/* 2>/dev/null || true
    # 安装期间不允许服务自启动
    cat > "$ROOTFS/usr/sbin/policy-rc.d" <<'EOF'
#!/bin/sh
exit 101
EOF
    chmod 755 "$ROOTFS/usr/sbin/policy-rc.d"
    # DNS
    rm -f "$ROOTFS/etc/resolv.conf"
    cp -L /etc/resolv.conf "$ROOTFS/etc/resolv.conf" 2>/dev/null || echo "nameserver 223.5.5.5" > "$ROOTFS/etc/resolv.conf"
    # 避免 debconf 弹窗
    cat > "$ROOTFS/etc/apt/apt.conf.d/99augus-norecommends" <<'EOF'
APT::Install-Recommends "false";
APT::Install-Suggests "false";
Dpkg::Options:: "--force-confdef";
Dpkg::Options:: "--force-confold";
Acquire::Retries "3";
EOF
}

stage_packages() {
    step "2/9 chroot 安装软件包（$(grep -vc '^#' "$PACKAGE_LIST") 行清单 · $UBUNTU_CODENAME $UBUNTU_RELEASE）"
    if stage_done packages; then ok "已存在，跳过"; return 0; fi
    prepare_rootfs_files
    mount_pseudo_fs

    # 断点续跑：上一次安装若被中途打断，先恢复 dpkg 状态（干净状态下这两步是空操作）
    # 注意：不能用 `dpkg --audit | grep -q` 判断——pipefail 下 grep 提前退出会让 dpkg 收到 SIGPIPE 导致判断失效
    log "确认 dpkg 状态 ..."
    in_chroot dpkg --configure -a >/dev/null 2>&1 || true
    in_chroot apt-get -f install -y -qq >/dev/null 2>&1 || true
    log "apt-get update ..."
    in_chroot apt-get update -qq

    log "第一阶段：内核 $KERNEL_IMAGE_PACKAGE + casper + 基础"
    in_chroot apt-get install -y -qq --no-install-recommends \
        "$KERNEL_IMAGE_PACKAGE" casper ubiquity-casper localechooser-data \
        initramfs-tools initramfs-tools-core initramfs-tools-bin kmod \
        console-setup keyboard-configuration locales tzdata sudo ca-certificates \
        network-manager plymouth plymouth-themes plymouth-label 2>&1 | tail -4

    log "第二阶段：全部应用与桌面（约 350 个包，可能需要 10-25 分钟）..."
    grep -v '^#' "$PACKAGE_LIST" | sed '/^$/d' | sort -u | tr '\n' ' ' > "$WORK_DIR/pkglist.txt"
    # shellcheck disable=SC2046
    in_chroot apt-get install -y -qq --no-install-recommends $(cat "$WORK_DIR/pkglist.txt") 2>&1 | tail -8

    log "清理 apt 缓存..."
    in_chroot apt-get clean
    rm -rf "$ROOTFS/var/lib/apt/lists"/* "$ROOTFS/var/cache/apt/archives"/*.deb "$ROOTFS/var/cache/apt/archives/partial"/* 2>/dev/null || true
    mark_stage packages
    ok "软件包安装完成：$(du -sh "$ROOTFS" | cut -f1)"
}

# ---------------------------------------------------------------------------
# 3. 覆盖 airootfs 并执行定制脚本
# ---------------------------------------------------------------------------
stage_overlay() {
    step "3/9 覆盖 airootfs 并执行定制脚本"
    if stage_done overlay; then ok "已存在，跳过"; return 0; fi
    mount_pseudo_fs
    rsync -a --chown=0:0 "$PROFILE_DIR/airootfs/" "$ROOTFS/"
    chmod +x "$ROOTFS/root/customize_airootfs.sh" "$ROOTFS/root/02-user-home.sh" 2>/dev/null || true
    chmod +x "$ROOTFS"/usr/local/bin/* 2>/dev/null || true
    chmod 644 "$ROOTFS"/usr/share/themes/AugusOS-LiquidGlass/gtk-2.0/gtkrc 2>/dev/null || true

    log "执行 customize_airootfs.sh ..."
    in_chroot bash /root/customize_airootfs.sh 2>&1 | tail -25

    log "执行 02-user-home.sh ..."
    in_chroot bash /root/02-user-home.sh 2>&1 | tail -12

    if [[ "$INCLUDE_MACOS_DE" == "1" && -d "$MACOS_DE_SRC/crates" ]]; then
        log "打包 macos-de 源码到 /usr/share/macos-de-src ..."
        mkdir -p "$ROOTFS/usr/share/macos-de-src"
        rsync -a --exclude target --exclude .git --chown=0:0 "$MACOS_DE_SRC/" "$ROOTFS/usr/share/macos-de-src/"
    fi
    mark_stage overlay
    ok "airootfs 定制完成"
}

# ---------------------------------------------------------------------------
# 4. 额外组件：Firefox（Mozilla 官方 tar 包，jammy 仓库只有 snap 占位）
# ---------------------------------------------------------------------------
stage_firefox() {
    step "4/9 Firefox（Mozilla 官方 tar 包）"
    if stage_done firefox || [[ -x "$ROOTFS/opt/firefox/firefox" ]]; then ok "已存在，跳过"; return 0; fi
    local tar="$WORK_DIR/firefox.tar.bz2"
    if [[ ! -s "$tar" ]]; then
        log "下载 Firefox (zh-CN) ..."
        local got=0
        for url in \
            "https://download.mozilla.org/?product=firefox-latest-ssl&os=linux64&lang=zh-CN" \
            "https://download.mozilla.org/?product=firefox-esr-latest-ssl&os=linux64&lang=zh-CN"; do
            if curl -fsSL --retry 2 -m 300 -o "$tar" "$url" && [[ -s "$tar" ]]; then got=1; break; fi
            rm -f "$tar"
        done
        if [[ "$got" != "1" ]]; then warn "Firefox 下载失败，跳过（Live 仍可用）"; return 0; fi
    fi
    rm -rf "$ROOTFS/opt/firefox"
    mkdir -p "$ROOTFS/opt/firefox"
    # 解压到 /opt/firefox：-C 指向 firefox 目录，--strip-components=1 去掉包内顶层 firefox/
    # GNU tar 自动识别 xz / bz2：Mozilla 现已改发 .tar.xz
    tar xf "$tar" -C "$ROOTFS/opt/firefox" --strip-components=1 firefox 2>/dev/null || true
    if [[ -x "$ROOTFS/opt/firefox/firefox" ]]; then
        mkdir -p "$ROOTFS/usr/local/bin" "$ROOTFS/usr/share/applications" "$ROOTFS/usr/share/icons/hicolor/64x64/apps"
        ln -sf /opt/firefox/firefox "$ROOTFS/usr/local/bin/firefox"
        [[ -f "$ROOTFS/opt/firefox/browser/chrome/icons/default/default64.png" ]] && \
            cp "$ROOTFS/opt/firefox/browser/chrome/icons/default/default64.png" "$ROOTFS/usr/share/icons/hicolor/64x64/apps/firefox.png"
        cat > "$ROOTFS/usr/share/applications/firefox.desktop" <<'EOF'
[Desktop Entry]
Name=Firefox 浏览器
Name[en]=Firefox Browser
Comment=快速、私密、安全的网页浏览器
Comment[en]=Fast, private and secure web browser
Exec=/opt/firefox/firefox %u
Icon=firefox
Terminal=false
Type=Application
Categories=Network;WebBrowser;
MimeType=text/html;text/xml;application/xhtml+xml;x-scheme-handler/http;x-scheme-handler/https;
StartupWMClass=firefox
EOF
        ok "Firefox 已安装到 /opt/firefox（$(du -sh "$ROOTFS/opt/firefox" | cut -f1)）"
    else
        warn "Firefox 解压失败，跳过"
    fi
    mark_stage firefox
}

# ---------------------------------------------------------------------------
# 5. 清理 rootfs，准备打包
# ---------------------------------------------------------------------------
cleanup_rootfs() {
    step "5/9 清理 rootfs"
    rm -f "$ROOTFS/usr/sbin/policy-rc.d"
    # casper 使用 /etc/casper.conf
    cat > "$ROOTFS/etc/casper.conf" <<EOF
export USERNAME="$LIVE_USER"
export USERFULLNAME="Augus OS Live Session"
export HOST="$HOSTNAME_AUGUS"
export BUILD_SYSTEM="Ubuntu"
export FLAVOUR="Augus OS"
EOF
    # machine-id 清空（首次启动由 systemd 生成）
    : > "$ROOTFS/etc/machine-id"
    rm -f "$ROOTFS/var/lib/dbus/machine-id" && ln -sf /etc/machine-id "$ROOTFS/var/lib/dbus/machine-id"
    # 清日志、历史、临时文件
    find "$ROOTFS/var/log" -type f -size +0 2>/dev/null | while read -r f; do : > "$f"; done
    rm -rf "$ROOTFS/tmp/"* "$ROOTFS/root/.bash_history" "$ROOTFS/home/$LIVE_USER/.bash_history" 2>/dev/null || true
    rm -f "$ROOTFS/etc/ssh/ssh_host_"* 2>/dev/null || true
    rm -rf "$ROOTFS/var/lib/apt/lists/"* "$ROOTFS/var/cache/apt/archives/"*.deb 2>/dev/null || true
    rm -rf "$ROOTFS/.disk" 2>/dev/null || true
    mkdir -p "$ROOTFS/.disk"
    echo "Augus OS 27 January V1.0.0 - amd64 ($(date +%Y%m%d))" > "$ROOTFS/.disk/info"
    echo "Augus OS Project" > "$ROOTFS/.disk/base_installable" 2>/dev/null || true
    ok "清理完成"
}

# ---------------------------------------------------------------------------
# 6. squashfs + casper 文件
# ---------------------------------------------------------------------------
stage_squashfs() {
    step "6/9 生成 casper 文件 + squashfs (zstd)"
    if stage_done squashfs && [[ -f "$ISO_STAGE/casper/filesystem.squashfs" ]]; then ok "已存在，跳过"; return 0; fi
    mkdir -p "$ISO_STAGE/casper"
    local k v
    v="$(ls "$ROOTFS/boot"/vmlinuz-* 2>/dev/null | head -1)"
    [[ -n "$v" ]] || { err "rootfs 中没有内核 /boot/vmlinuz-*"; exit 1; }
    k="${v#$ROOTFS/boot/vmlinuz-}"
    cp -f "$v" "$ISO_STAGE/casper/vmlinuz"
    cp -f "$ROOTFS/boot/initrd.img-$k" "$ISO_STAGE/casper/initrd"
    log "内核 $k，initrd $(du -h "$ISO_STAGE/casper/initrd" | cut -f1)"
    in_chroot dpkg-query -W --showformat='${Package} ${Version}\n' > "$ISO_STAGE/casper/filesystem.manifest"
    du -sx --block-size=1 "$ROOTFS" | cut -f1 > "$ISO_STAGE/casper/filesystem.size"
    # 生成 squashfs 前必须先卸载 /dev /sys /run /tmp 伪文件系统，否则会把它们打进镜像
    unmount_pseudo_fs
    log "mksquashfs（zstd-3，2 核约 1-2 分钟）..."
    rm -f "$ISO_STAGE/casper/filesystem.squashfs"
    mksquashfs "$ROOTFS" "$ISO_STAGE/casper/filesystem.squashfs" \
        -comp zstd -Xcompression-level 3 -b 1M -noappend -no-progress -quiet
    mark_stage squashfs
    ok "filesystem.squashfs = $(du -h "$ISO_STAGE/casper/filesystem.squashfs" | cut -f1)"
}

# ---------------------------------------------------------------------------
# 7. 引导器：BIOS isolinux + UEFI GRUB standalone
# ---------------------------------------------------------------------------
stage_bootloaders() {
    step "7/9 生成引导器（BIOS isolinux + UEFI GRUB）"
    if stage_done bootloaders; then ok "已存在，跳过"; return 0; fi
    mkdir -p "$ISO_STAGE/isolinux" "$ISO_STAGE/boot/grub" "$ISO_STAGE/.disk"

    # ---- BIOS: isolinux ----
    cp /usr/lib/ISOLINUX/isolinux.bin "$ISO_STAGE/isolinux/"
    cp /usr/lib/ISOLINUX/isohdpfx.bin "$ISO_STAGE/isolinux/isohdpfx.bin"
    for m in ldlinux.c32 libcom32.c32 libutil.c32 menu.c32 vesamenu.c32 reboot.c32 poweroff.c32; do
        [[ -f "/usr/lib/syslinux/modules/bios/$m" ]] && cp "/usr/lib/syslinux/modules/bios/$m" "$ISO_STAGE/isolinux/"
    done
    if [[ -f "$PROFILE_DIR/airootfs/usr/share/backgrounds/augusos/liquid-glass-dark.png" ]] && command -v convert >/dev/null; then
        convert "$PROFILE_DIR/airootfs/usr/share/backgrounds/augusos/liquid-glass-dark.png" \
            -resize 640x480! -quality 92 "$ISO_STAGE/isolinux/splash.png" 2>/dev/null || true
    fi
    cat > "$ISO_STAGE/isolinux/isolinux.cfg" <<'EOF'
DEFAULT live
PROMPT 0
TIMEOUT 50
ONTIMEOUT live

MENU TITLE Augus OS 27 January
MENU BACKGROUND splash.png

LABEL live
  MENU LABEL ^1. Augus OS 27 January —— 试用或安装
  KERNEL /casper/vmlinuz
  APPEND initrd=/casper/initrd boot=casper locale=zh_CN.UTF-8 quiet splash ---
  INITRD /casper/initrd

LABEL safe
  MENU LABEL ^2. 安全图形模式（nomodeset）
  KERNEL /casper/vmlinuz
  APPEND initrd=/casper/initrd boot=casper nomodeset locale=zh_CN.UTF-8 quiet splash ---
  INITRD /casper/initrd

LABEL server
  MENU LABEL ^3. Server 模式（纯命令行 · 无桌面）
  KERNEL /casper/vmlinuz
  APPEND initrd=/casper/initrd boot=casper systemd.unit=multi-user.target locale=zh_CN.UTF-8 ---
  INITRD /casper/initrd

LABEL serial
  MENU LABEL ^4. 串口调试控制台（ttyS0）
  KERNEL /casper/vmlinuz
  APPEND initrd=/casper/initrd boot=casper console=ttyS0,115200 console=tty0 ---
  INITRD /casper/initrd

LABEL hd
  MENU LABEL ^5. 从硬盘启动
  LOCALBOOT 0x80
EOF

    # ---- UEFI: GRUB standalone (内嵌 grub.cfg) ----
    cat > "$WORK_DIR/grub-efi.cfg" <<'EOF'
set timeout=8
set default=0
insmod part_gpt
insmod part_msdos
insmod fat
insmod iso9660
insmod ext2
insmod all_video
insmod gfxterm
insmod png
insmod search
insmod search_fs_file
terminal_output gfxterm
search --no-floppy --set=root --file /casper/vmlinuz

menuentry "Augus OS 27 January — 试用或安装" {
    linux /casper/vmlinuz boot=casper locale=zh_CN.UTF-8 quiet splash ---
    initrd /casper/initrd
}
menuentry "Augus OS 27 January — 安全图形模式 (nomodeset)" {
    linux /casper/vmlinuz boot=casper nomodeset locale=zh_CN.UTF-8 quiet splash ---
    initrd /casper/initrd
}
menuentry "Augus OS 27 January — Server 模式（纯命令行）" {
    linux /casper/vmlinuz boot=casper systemd.unit=multi-user.target locale=zh_CN.UTF-8 ---
    initrd /casper/initrd
}
menuentry "Augus OS 27 January — 串口调试控制台 (ttyS0)" {
    linux /casper/vmlinuz boot=casper console=ttyS0,115200 console=tty0 ---
    initrd /casper/initrd
}
menuentry "从硬盘启动 (UEFI)" {
    exit
}
EOF
    grub-mkstandalone -O x86_64-efi \
        -o "$WORK_DIR/BOOTX64.EFI" \
        -d /usr/lib/grub/x86_64-efi \
        --modules="part_gpt part_msdos fat iso9660 ext2 all_video gfxterm png search search_fs_file normal linux boot echo test configfile" \
        "boot/grub/grub.cfg=$WORK_DIR/grub-efi.cfg"
    local efi_img="$ISO_STAGE/boot/grub/efi.img"
    rm -f "$efi_img" && rm -rf "$WORK_DIR/efi-tree"
    truncate -s 16M "$efi_img"
    mkfs.fat -F 16 -n AUGUSEFI "$efi_img" >/dev/null
    mkdir -p "$WORK_DIR/efi-tree/EFI/BOOT"
    cp "$WORK_DIR/BOOTX64.EFI" "$WORK_DIR/efi-tree/EFI/BOOT/BOOTX64.EFI"
    MTOOLS_SKIP_CHECK=1 mcopy -i "$efi_img" -s "$WORK_DIR/efi-tree/EFI" ::/
    MTOOLS_SKIP_CHECK=1 mdir -i "$efi_img" ::/EFI/BOOT
    mark_stage bootloaders
    ok "isolinux.bin + efi.img ($(du -h "$efi_img" | cut -f1)) 就绪"
}

# ---------------------------------------------------------------------------
# 8. xorriso 混合 ISO
# ---------------------------------------------------------------------------
stage_iso() {
    step "8/9 xorriso 打包混合 ISO"
    rm -f "$OUT_DIR/$ISO_FILE"
    xorriso -as mkisofs \
        -r -V "$ISO_VOLID" -J -joliet-long -l \
        -isohybrid-mbr "$ISO_STAGE/isolinux/isohdpfx.bin" \
        -c isolinux/boot.cat \
        -b isolinux/isolinux.bin \
            -no-emul-boot -boot-load-size 4 -boot-info-table \
        -eltorito-alt-boot \
        -e boot/grub/efi.img \
            -no-emul-boot -isohybrid-gpt-basdat \
        -o "$OUT_DIR/$ISO_FILE" \
        "$ISO_STAGE" 2>&1 | tail -6
    mark_stage iso
    ok "ISO: $OUT_DIR/$ISO_FILE ($(du -h "$OUT_DIR/$ISO_FILE" | cut -f1))"
    sha256sum "$OUT_DIR/$ISO_FILE" | tee "$OUT_DIR/$ISO_FILE.sha256"
}

# ---------------------------------------------------------------------------
# 9. 校验与摘要
# ---------------------------------------------------------------------------
stage_verify() {
    step "9/9 校验 ISO"
    xorriso -indev "$OUT_DIR/$ISO_FILE" -report_el_torito plain 2>/dev/null | grep -E "El Torito|Boot record|boot img" | head -8 || true
    local iso_size; iso_size=$(stat -c %s "$OUT_DIR/$ISO_FILE")
    local sq_size; sq_size=$(stat -c %s "$ISO_STAGE/casper/filesystem.squashfs")
    printf '\n%-42s %s\n' "ISO 文件" "$OUT_DIR/$ISO_FILE"
    printf '%-42s %s bytes (%.2f GiB)\n' "ISO 大小" "$iso_size" "$(awk -v s="$iso_size" 'BEGIN{print s/1073741824}')"
    printf '%-42s %s bytes (%.2f GiB)\n' "squashfs 大小" "$sq_size" "$(awk -v s="$sq_size" 'BEGIN{print s/1073741824}')"
    printf '%-42s %s\n' "内核" "$(basename "$(ls "$ROOTFS/boot"/vmlinuz-* | head -1)")"
    printf '%-42s %s\n' "sha256" "$(cut -d' ' -f1 "$OUT_DIR/$ISO_FILE.sha256")"
}

# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
[[ "$CLEAN" == "1" ]] && { log "--clean: 删除 $WORK_DIR 与 out/$ISO_FILE"; rm -rf "$WORK_DIR" "$OUT_DIR/$ISO_FILE" "$OUT_DIR/$ISO_FILE.sha256"; }

run_stage() {
    local name="$1"
    "stage_$name"
    if [[ -n "$STOP_STAGE" && "$STOP_STAGE" == "$name" ]]; then log "--stage=$name 完成，停止"; exit 0; fi
}

check_env
run_stage debootstrap
run_stage packages
run_stage overlay
run_stage firefox
cleanup_rootfs
run_stage squashfs
run_stage bootloaders
run_stage iso
run_stage verify
step "全部完成 🎉"
echo "ISO: $OUT_DIR/$ISO_FILE"