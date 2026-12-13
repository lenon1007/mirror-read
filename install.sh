#!/usr/bin/env bash
# mirror-read one-command installer:
# 1. Creates `venv/` and installs Python dependencies (PyYAML, Pillow, requests; optional `--with-playwright`)
# 2. Symlinks `mirror-read` CLI into `~/.local/bin/mirror-read`
# 3. On macOS, compiles `~/Applications/WeReadRotator.app` (skips if already present to preserve TCC Accessibility grant)
# 4. Symlinks `skill/mirror-read` into existing `~/.claude/skills`, `~/.codex/skills`, `~/.agents/skills`, `~/.hermes/skills`
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WITH_PLAYWRIGHT=0
EXTRA_SKILL_DIRS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --with-playwright)
      WITH_PLAYWRIGHT=1
      shift
      ;;
    --skill-dir)
      EXTRA_SKILL_DIRS+=("$2")
      shift 2
      ;;
    *)
      echo "未知参数: $1（支持 --with-playwright | --skill-dir <DIR>）" >&2
      exit 1
      ;;
  esac
done

chmod +x "$REPO_DIR/mirror-read" "$REPO_DIR/macos/build_rotator_app.sh"

echo "[1/4] 创建虚拟环境并安装基础依赖..."
python3 -m venv "$REPO_DIR/venv"
"$REPO_DIR/venv/bin/pip" install --quiet --upgrade pip
"$REPO_DIR/venv/bin/pip" install --quiet -r "$REPO_DIR/requirements.txt"

if [[ "$WITH_PLAYWRIGHT" -eq 1 ]]; then
  echo "      正在安装 Playwright 与 Chromium（供单机自动上传微信读书使用）..."
  "$REPO_DIR/venv/bin/pip" install --quiet playwright
  "$REPO_DIR/venv/bin/playwright" install chromium
fi

echo "[2/4] 链接命令行工具到 ~/.local/bin/mirror-read ..."
mkdir -p "$HOME/.local/bin"
ln -sfn "$REPO_DIR/mirror-read" "$HOME/.local/bin/mirror-read"

echo "[3/4] 检查 macOS 微信读书后台静默归组组件..."
bash "$REPO_DIR/macos/build_rotator_app.sh"

echo "[4/4] 链接 Agent Skill (mirror-read)..."
CANDIDATE_DIRS=(
  "$HOME/.agents/skills"
  "$HOME/.claude/skills"
  "$HOME/.codex/skills"
  "$HOME/.hermes/skills"
)
if [[ ${#EXTRA_SKILL_DIRS[@]} -gt 0 ]]; then
  CANDIDATE_DIRS+=("${EXTRA_SKILL_DIRS[@]}")
fi

LINKED_ANY=0
for sdir in "${CANDIDATE_DIRS[@]}"; do
  if [[ -d "$sdir" && ! -L "$sdir" ]]; then
    ln -sfn "$REPO_DIR/skill/mirror-read" "$sdir/mirror-read"
    echo "      已链接 -> $sdir/mirror-read"
    LINKED_ANY=1
  fi
done
if [[ "$LINKED_ANY" -eq 0 ]]; then
  mkdir -p "$HOME/.claude/skills"
  ln -sfn "$REPO_DIR/skill/mirror-read" "$HOME/.claude/skills/mirror-read"
  echo "      已创建并链接 -> $HOME/.claude/skills/mirror-read"
fi

echo ""
echo "安装完成！确保 ~/.local/bin 在 PATH 中，然后执行："
echo "  mirror-read init"
if [[ "$WITH_PLAYWRIGHT" -eq 1 ]]; then
  echo "  mirror-read login-weread   # 首次扫码保存微信读书网页版登录态"
fi
