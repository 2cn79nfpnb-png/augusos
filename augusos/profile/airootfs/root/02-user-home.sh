#!/usr/bin/env bash
# Augus OS 27 January —— 在 Live 用户 augus 的家目录里放置桌面配置、快捷方式
set -eu

mkdir -p /home/augus/{Desktop,Documents,Downloads,Music,Pictures,Videos}

# 复制 /etc/skel 里的 .config（plank dock、xfconf 等）
if [ -d /etc/skel/.config ]; then
    mkdir -p /home/augus/.config
    cp -a /etc/skel/.config/. /home/augus/.config/ 2>/dev/null || true
fi

# 桌面快捷方式：安装 Augus OS 到硬盘
cat > /home/augus/Desktop/install-augusos.desktop <<'EOF'
[Desktop Entry]
Name=安装 Augus OS 27 January
Name[en]=Install Augus OS 27 January
Comment=使用 Calamares 将 Augus OS 安装到硬盘
Comment[en]=Install Augus OS to disk with Calamares
Exec=pkexec calamares
Icon=augusos-installer
Terminal=false
Type=Application
Categories=System;
EOF
chmod +x /home/augus/Desktop/install-augusos.desktop

# 桌面快捷方式：欢迎中心
cat > /home/augus/Desktop/augusos-welcome.desktop <<'EOF'
[Desktop Entry]
Name=Augus OS 欢迎中心
Name[en]=Augus OS Welcome
Comment=Augus OS 27 January 介绍与快捷操作
Exec=/usr/local/bin/augusos-welcome
Icon=augusos
Terminal=false
Type=Application
Categories=System;
EOF
chmod +x /home/augus/Desktop/augusos-welcome.desktop

# 桌面快捷方式：自动安装（无交互）
if [ -x /usr/local/bin/augus-auto-install ]; then
cat > /home/augus/Desktop/auto-install.desktop <<'EOF'
[Desktop Entry]
Name=自动安装（无交互）
Name[en]=Auto Install (Unattended)
Comment=一键自动安装 Augus OS，无需手动操作
Exec=sudo /usr/local/bin/augus-auto-install
Icon=augusos-installer
Terminal=true
Type=Application
Categories=System;
EOF
chmod +x /home/augus/Desktop/auto-install.desktop
fi

# 终端环境：输入法 + 品牌别名
cat > /home/augus/.xprofile <<'EOF'
export GTK_IM_MODULE=fcitx
export QT_IM_MODULE=fcitx
export XMODIFIERS=@im=fcitx
export SDL_IM_MODULE=fcitx
EOF

cat >> /home/augus/.bashrc <<'EOF'

# ===== Augus OS 环境 =====
export GTK_IM_MODULE=fcitx QT_IM_MODULE=fcitx XMODIFIERS=@im=fcitx
alias augus-install='sudo calamares'
alias augus-welcome='/usr/local/bin/augusos-welcome'
alias augus-theme='/usr/local/bin/augusos-theme-toggle'
alias augus-update='sudo apt update && sudo apt full-upgrade -y'
alias ll='ls -alF'
alias oc='opencode'
alias augus-code='/usr/local/bin/augus-code'

if [ -t 1 ] && [ -z "${AUGUS_MOTD_SHOWN:-}" ]; then
    export AUGUS_MOTD_SHOWN=1
    echo ""
    echo -e "\e[1;36m  Augus OS 27 January\e[0m  ·  \e[0;37m试试: augus-welcome / augus-install\e[0m"
    echo ""
fi
EOF

chown -R augus:augus /home/augus
chmod 755 /home/augus
echo "[Augus OS] 用户家目录配置完成"