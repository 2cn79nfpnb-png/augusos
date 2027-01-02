#!/usr/bin/env bash
# Augus OS 27 January —— airootfs 定制脚本（在构建 ISO 时于 chroot 内执行）
# 由 scripts/build-ubuntu.sh 调用。也可在 Arch 下由 archiso 调用（自动检测发行版）。

set -euo pipefail

# ---- 构建目标解析（Ubuntu codename / release / 内核元包）----
# 由 build-ubuntu.sh 通过环境变量注入；缺省 resolute / 26.04 / linux-generic-hwe-26.04
# （Ubuntu 26.04 LTS 为默认基础系统）。
AUGUS_CUSTOMIZE_LIB="${AUGUS_CUSTOMIZE_LIB:-0}"
TGT_CODENAME="${AUGUS_UBUNTU_CODENAME:-resolute}"
case "$TGT_CODENAME" in
    jammy)    TGT_RELEASE_DEFAULT="22.04";  TGT_KERNEL_DEFAULT="linux-generic-hwe-22.04" ;;
    noble)    TGT_RELEASE_DEFAULT="24.04";  TGT_KERNEL_DEFAULT="linux-generic-hwe-24.04" ;;
    resolute) TGT_RELEASE_DEFAULT="26.04";  TGT_KERNEL_DEFAULT="linux-generic-hwe-26.04" ;;
    *) echo "[Augus OS] 未知 AUGUS_UBUNTU_CODENAME=$TGT_CODENAME（白名单 jammy/noble/resolute）" >&2; exit 1 ;;
esac
TGT_RELEASE="${AUGUS_UBUNTU_RELEASE:-$TGT_RELEASE_DEFAULT}"
TGT_KERNEL_PACKAGE="${AUGUS_KERNEL_PACKAGE:-$TGT_KERNEL_DEFAULT}"

detect_distro() {
    if command -v pacman >/dev/null 2>&1; then echo "arch"
    elif command -v apt-get >/dev/null 2>&1; then echo "ubuntu"
    else echo "unknown"; fi
}

enable_unit() {  # enable_unit <unit>
    local unit="$1"
    if systemctl enable "$unit" >/dev/null 2>&1; then return 0; fi
    local frag
    frag="$(ls "/lib/systemd/system/$unit" "/usr/lib/systemd/system/$unit" 2>/dev/null | head -1 || true)"
    if [ -n "$frag" ]; then
        mkdir -p /etc/systemd/system/multi-user.target.wants
        ln -sf "$frag" "/etc/systemd/system/multi-user.target.wants/$unit"
        return 0
    fi
    return 1
}

enable_timer() {  # enable_timer <unit>：systemd 不可用时回退 timers.target.wants 软链
    local unit="$1"
    if systemctl enable "$unit" >/dev/null 2>&1; then return 0; fi
    local frag
    frag="$(ls "/etc/systemd/system/$unit" "/lib/systemd/system/$unit" "/usr/lib/systemd/system/$unit" 2>/dev/null | head -1 || true)"
    if [ -n "$frag" ]; then
        mkdir -p /etc/systemd/system/timers.target.wants
        ln -sf "$frag" "/etc/systemd/system/timers.target.wants/$unit"
        return 0
    fi
    return 1
}

# ---- 目标发行版写入（root 前缀可指定，便于在沙箱中测试；默认 /）----
augus_write_build_target() {  # $1 = root prefix
    local root="${1:-/}"
    mkdir -p "$root/etc/augusos"
    cat > "$root/etc/augusos/build-target" <<EOF
codename=$TGT_CODENAME
release=$TGT_RELEASE
kernel_package=$TGT_KERNEL_PACKAGE
EOF
}

augus_apply_target_os_release() {  # $1 = root prefix
    local root="${1:-/}"
    [ -f "$root/etc/os-release" ] || return 0
    sed -i "s/^UBUNTU_CODENAME=.*/UBUNTU_CODENAME=$TGT_CODENAME/" "$root/etc/os-release"
}

augus_apply_target_autoupdate_conf() {  # $1 = root prefix
    local root="${1:-/}"
    [ -f "$root/etc/augusos/autoupdate.conf" ] || return 0
    sed -i "s|^kernel_package=.*|kernel_package=$TGT_KERNEL_PACKAGE|" "$root/etc/augusos/autoupdate.conf"
}

augus_write_motd() {  # $1 = root prefix
    local root="${1:-/}"
    mkdir -p "$root/etc"
    cat > "$root/etc/motd" <<EOF

   █████╗ ██╗   ██╗ ██████╗ ██╗   ██╗███████╗ ██████╗ ███████╗
  ██╔══██╗██║   ██║██╔════╝ ██║   ██║██╔════╝██╔═══██╗██╔════╝
  ███████║██║   ██║██║  ███╗██║   ██║███████╗██║   ██║███████╗
  ██╔══██║██║   ██║██║   ██║██║   ██║╚════██║██║   ██║╚════██║
  ██║  ██║╚██████╔╝╚██████╔╝╚██████╔╝███████║╚██████╔╝███████║
  ╚═╝  ╚═╝ ╚═════╝  ╚═════╝  ╚═════╝ ╚══════╝ ╚═════╝ ╚══════╝

        Augus OS 27 January  ·  Ubuntu $TGT_RELEASE LTS 内核

    默认账号: augus    密码: augus    （sudo 免密）
    安装到硬盘: 桌面「安装 Augus OS 27 January」或 sudo calamares
    欢迎中心: /usr/local/bin/augusos-welcome

EOF
}

# AUGUS_CUSTOMIZE_LIB=1 时仅加载函数，不执行主流程（测试用）
if [ "$AUGUS_CUSTOMIZE_LIB" != "1" ]; then

echo "[Augus OS] 开始定制 airootfs ..."

DISTRO="$(detect_distro)"
echo "[Augus OS] 检测到发行版: $DISTRO（目标 Ubuntu: $TGT_CODENAME $TGT_RELEASE）"

# ===== 1. 品牌信息 =====
if [[ "$DISTRO" == "arch" ]]; then
    cat > /etc/os-release <<'EOF'
NAME="Augus OS"
VERSION="V1.0.0"
VERSION_ID="V1.0.0"
PRETTY_NAME="Augus OS 27 January"
ID=augusos
ID_LIKE=arch
ANSI_COLOR="0;36"
HOME_URL="https://augusos.local"
LOGO=augusos
EOF
else
    cat > /etc/os-release <<EOF
NAME="Augus OS"
VERSION="V1.0.0"
VERSION_ID="V1.0.0"
VERSION_CODENAME=augus
ID=augusos
ID_LIKE=ubuntu
PRETTY_NAME="Augus OS 27 January"
ANSI_COLOR="0;36"
HOME_URL="https://augusos.local"
LOGO=augusos
UBUNTU_CODENAME=$TGT_CODENAME
EOF
fi
cat > /etc/lsb-release <<'EOF'
DISTRIB_ID="Augus OS"
DISTRIB_RELEASE=V1.0.0
DISTRIB_CODENAME=augus
DISTRIB_DESCRIPTION="Augus OS 27 January"
EOF
echo "augusos" > /etc/hostname
cat > /etc/hosts <<'EOF'
127.0.0.1 localhost
127.0.1.1 augusos
::1 localhost ip6-localhost ip6-loopback
ff02::1 ip6-allnodes
ff02::2 ip6-allrouters
EOF

# ===== 2. 语言、时区、键盘 =====
if [[ "$DISTRO" == "ubuntu" ]]; then
    if [ -f /etc/locale.gen ]; then
        sed -i 's/^# *zh_CN.UTF-8 UTF-8/zh_CN.UTF-8 UTF-8/; s/^# *en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen
        locale-gen >/dev/null 2>&1 || true
    fi
    cat > /etc/default/locale <<'EOF'
LANG=zh_CN.UTF-8
LANGUAGE=zh_CN:zh
LC_NUMERIC=zh_CN.UTF-8
LC_TIME=zh_CN.UTF-8
LC_MONETARY=zh_CN.UTF-8
LC_PAPER=zh_CN.UTF-8
LC_MEASUREMENT=zh_CN.UTF-8
LC_IDENTIFICATION=zh_CN.UTF-8
EOF
fi
ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime
echo "Asia/Shanghai" > /etc/timezone
cat > /etc/default/keyboard <<'EOF'
XKBMODEL="pc105"
XKBLAYOUT="us"
XKBVARIANT=""
XKBOPTIONS=""
BACKSPACE="guess"
EOF

# ===== 3. Live 用户 augus（密码 augus，sudo 免密）=====
if ! id augus >/dev/null 2>&1; then
    if [[ "$DISTRO" == "arch" ]]; then
        groupadd -f augus
        useradd -m -g augus -G wheel,audio,video,network,storage,input,power,optical,lp -s /bin/bash augus
    else
        useradd -m -s /bin/bash -c "Augus OS User" augus
        usermod -aG sudo,audio,video,netdev,input,plugdev,cdrom,floppy,dip,scanner,bluetooth augus 2>/dev/null || true
    fi
fi
echo "augus:augus" | chpasswd
echo "root:augus" | chpasswd
mkdir -p /etc/sudoers.d
if [[ "$DISTRO" == "arch" ]]; then
    cat > /etc/sudoers.d/10-augus-live <<'EOF'
augus ALL=(ALL) NOPASSWD: ALL
%wheel ALL=(ALL) NOPASSWD: ALL
EOF
else
    cat > /etc/sudoers.d/10-augus-live <<'EOF'
augus ALL=(ALL) NOPASSWD: ALL
%sudo ALL=(ALL) NOPASSWD: ALL
EOF
fi
chmod 440 /etc/sudoers.d/10-augus-live

# ===== 4. 自动登录 =====
if [[ "$DISTRO" == "arch" ]]; then
    mkdir -p /etc/systemd/system/getty@tty1.service.d
    cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin augus --noclear %I $TERM
EOF
    mkdir -p /etc/sddm.conf.d
    cat > /etc/sddm.conf.d/autologin.conf <<'EOF'
[Autologin]
User=augus
Session=xfce.desktop
EOF
else
    groupadd -f nopasswdlogin 2>/dev/null || true
    usermod -aG nopasswdlogin augus 2>/dev/null || true
    mkdir -p /etc/lightdm/lightdm.conf.d
    cat > /etc/lightdm/lightdm.conf.d/50-augusos-autologin.conf <<'EOF'
[Seat:*]
autologin-user=augus
autologin-user-timeout=0
autologin-session=xfce
user-session=xfce
greeter-session=lightdm-gtk-greeter
EOF
fi

# ===== 5. 系统服务 =====
if [[ "$DISTRO" == "arch" ]]; then
    systemctl enable NetworkManager 2>/dev/null || true
    systemctl enable sddm 2>/dev/null || true
else
    enable_unit lightdm.service || true
    ln -sf /lib/systemd/system/lightdm.service /etc/systemd/system/display-manager.service 2>/dev/null || true
    enable_unit NetworkManager.service || true
    enable_unit ufw.service || true
    enable_unit apparmor.service || true
    enable_unit e2scrub_reap.service 2>/dev/null || true
    enable_unit augus-mode-guard.service || true
    enable_unit augus-netd.service || true
    enable_unit augus-framegen.service || true
    # 开机自动更新：timer 在进入系统约 2 分钟后触发 oneshot 服务；用户可在设置/自动更新中心关闭
    enable_timer augus-autoupdate.timer || true
    systemctl set-default graphical.target >/dev/null 2>&1 || ln -sf /lib/systemd/system/graphical.target /etc/systemd/system/default.target
    # 关掉 live 不需要的服务，加快开机
    systemctl disable cups-browsed.service 2>/dev/null || true
    systemctl disable ModemManager.service 2>/dev/null || true
    systemctl disable unattended-upgrades.service 2>/dev/null || true
    systemctl disable apt-daily.timer apt-daily-upgrade.timer 2>/dev/null || true
    systemctl disable snapd.service snapd.socket snapd.seeded.service 2>/dev/null || true
    systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target 2>/dev/null || true
fi

# ===== 6. 安全基线（ufw 防火墙默认拒绝入站）=====
if command -v ufw >/dev/null 2>&1; then
    ufw --force reset >/dev/null 2>&1 || true
    ufw default deny incoming >/dev/null 2>&1 || true
    ufw default allow outgoing >/dev/null 2>&1 || true
    ufw --force enable >/dev/null 2>&1 || true
fi

# ===== 7. Plymouth 与 GRUB 默认 =====
if [ -f /usr/share/plymouth/themes/augusos/augusos.plymouth ]; then
    update-alternatives --install /usr/share/plymouth/themes/default.plymouth default.plymouth \
        /usr/share/plymouth/themes/augusos/augusos.plymouth 300 >/dev/null 2>&1 || true
    update-alternatives --set default.plymouth \
        /usr/share/plymouth/themes/augusos/augusos.plymouth >/dev/null 2>&1 || true
fi
if [ -f /etc/default/grub ]; then
    sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=.*/GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"/' /etc/default/grub
    sed -i 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=5/' /etc/default/grub
fi

# ===== 8. 中文输入法环境（fcitx5）=====
cat > /etc/environment <<'EOF'
GTK_IM_MODULE=fcitx
QT_IM_MODULE=fcitx
XMODIFIERS=@im=fcitx
SDL_IM_MODULE=fcitx
GLFW_IM_MODULE=ibus
EOF
if command -v im-config >/dev/null 2>&1; then
    im-config -n fcitx5 >/dev/null 2>&1 || true
fi

# ===== 9. 主机名/用户目录骨架 =====
mkdir -p /etc/skel/Desktop /etc/skel/Documents /etc/skel/Downloads /etc/skel/Music /etc/skel/Pictures /etc/skel/Videos
if [ -d /etc/skel/.config ]; then
    cp -a /etc/skel/.config/. /home/augus/.config/ 2>/dev/null || true
fi
for d in Desktop Documents Downloads Music Pictures Videos; do
    mkdir -p "/home/augus/$d"
done
chown -R augus:augus /home/augus

# ===== 10. 字体/图标/桌面缓存 =====
if command -v fc-cache >/dev/null 2>&1; then fc-cache -f >/dev/null 2>&1 || true; fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true; fi
if command -v update-desktop-database >/dev/null 2>&1; then update-desktop-database /usr/share/applications >/dev/null 2>&1 || true; fi

# ===== 11. initramfs =====
if [[ "$DISTRO" != "arch" ]]; then
    grep -qx 'plymouth' /etc/initramfs-tools/modules 2>/dev/null || echo 'plymouth' >> /etc/initramfs-tools/modules
    KVER="$(ls /boot/vmlinuz-* 2>/dev/null | head -1 | sed 's|.*/vmlinuz-||')"
    if [ -n "$KVER" ]; then
        update-initramfs -u -k "$KVER" >/dev/null 2>&1 || update-initramfs -u -k all >/dev/null 2>&1 || true
    fi
fi

# ===== 12. 注入构建目标：build-target / os-release / autoupdate.conf / motd =====
augus_write_build_target /
augus_apply_target_os_release /
augus_apply_target_autoupdate_conf /
augus_write_motd /

# ===== 13. issue 品牌横幅 =====
cat > /etc/issue <<'EOF'
Augus OS 27 January \n \l

EOF

echo "[Augus OS] airootfs 定制完成"
fi
