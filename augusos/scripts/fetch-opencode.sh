#!/usr/bin/env bash
# Augus OS 27 January —— 获取 OpenCode 单文件可执行程序（不纳入 Git 仓库，约 206 MB）
#
# 用法：
#   bash scripts/fetch-opencode.sh                 # 从 GitHub Releases 下载 linux-x64 版本
#   AUGUS_OPENCODE_URL=<url> bash scripts/fetch-opencode.sh   # 自定义下载地址（zip / tar.gz / 裸 ELF）
#   bash scripts/fetch-opencode.sh --dry-run       # 只打印将执行的动作，不下载
#
# 下载完成后放到 augusos/profile/airootfs/usr/local/bin/opencode（chmod +x），
# 之后 build-ubuntu.sh 就会把它打进 ISO 的 /usr/local/bin/opencode。
# 预置配置（权限 600，同样被 .gitignore 排除）请自备：
#   augusos/profile/airootfs/etc/skel/.config/opencode/opencode.json
#
# 说明：本脚本只负责“获取与放置”，不代表 OpenCode 能在此环境运行；二进制版权归其上游所有。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
DEST_DIR="$PROJECT_ROOT/profile/airootfs/usr/local/bin"
DEST="$DEST_DIR/opencode"
DRY=0
[[ "${1:-}" == "--dry-run" ]] && DRY=1

log() { echo "[fetch-opencode] $*"; }
die() { echo "[fetch-opencode] 错误：$*" >&2; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

URL="${AUGUS_OPENCODE_URL:-}"
if [[ -z "$URL" ]]; then
    command -v curl >/dev/null 2>&1 || die "需要 curl"
    command -v python3 >/dev/null 2>&1 || die "需要 python3（解析 GitHub API 响应）"
    api="https://api.github.com/repos/sst/opencode/releases/latest"
    log "查询最新 Release：$api"
    json="$TMP/release.json"
    if curl -fsSL --retry 2 -H "Accept: application/vnd.github+json" -H "User-Agent: augusos-fetch-opencode" "$api" -o "$json" 2>/dev/null; then
        URL="$(python3 - "$json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
assets = d.get("assets") or []
cands = [a for a in assets if "linux" in a["name"].lower() and ("x64" in a["name"].lower() or "amd64" in a["name"].lower())]
cands.sort(key=lambda a: (0 if a["name"].endswith(".zip") else 1 if a["name"].endswith((".tar.gz", ".tgz")) else 2, len(a["name"])))
print(cands[0]["browser_download_url"] if cands else "")
PY
)"
    fi
    if [[ -z "$URL" ]]; then
        # GitHub API 被限流（403）时改走 releases/latest 重定向取 tag，再拼资产直链
        log "GitHub API 不可用，改用 releases/latest 重定向解析版本"
        loc="$(curl -fsSLI -o /dev/null -w '%{url_effective}' -H "User-Agent: augusos-fetch-opencode" \
               "https://github.com/sst/opencode/releases/latest" 2>/dev/null || true)"
        tag="${loc##*/}"
        if [[ -n "$tag" && "$tag" != "latest" && "$tag" != "$loc" ]]; then
            for name in "opencode-linux-x64.zip" "opencode-linux-x64.tar.gz" "opencode-linux-x64"; do
                cand="https://github.com/sst/opencode/releases/download/$tag/$name"
                if curl -fsSLI -o /dev/null -H "User-Agent: augusos-fetch-opencode" "$cand" 2>/dev/null; then
                    URL="$cand"
                    break
                fi
            done
        fi
    fi
    [[ -n "$URL" ]] || die "无法从 GitHub 解析到 linux-x64 资产（受限网络可改用 AUGUS_OPENCODE_URL 指定直链）"
fi

if [[ "$DRY" == "1" ]]; then
    log "dry-run：将下载 $URL"
    log "dry-run：解出 opencode 并安装到 $DEST（chmod 755）"
    exit 0
fi

archive="$TMP/download"
log "下载：$URL"
curl -fL --retry 2 -o "$archive" "$URL" || die "下载失败"
log "大小：$(du -h "$archive" | cut -f1)"

case "$URL" in
    *.zip)   unzip -o -q "$archive" -d "$TMP/x" || die "unzip 失败（需要 unzip）" ;;
    *.tar.gz|*.tgz) mkdir -p "$TMP/x" && tar -xzf "$archive" -C "$TMP/x" || die "tar 解压失败" ;;
    *)       mkdir -p "$TMP/x" && cp "$archive" "$TMP/x/opencode" ;;
esac

BIN="$(find "$TMP/x" -type f -name opencode -print -quit || true)"
[[ -n "$BIN" ]] || die "压缩包里没有找到名为 opencode 的可执行文件"
mkdir -p "$DEST_DIR"
install -m 755 "$BIN" "$DEST"
log "已安装：$DEST"
log "sha256：$(sha256sum "$DEST" | awk '{print $1}')"
log "提醒：该文件被 .gitignore 排除，不要提交进仓库；ISO 构建会自动带上它。"
