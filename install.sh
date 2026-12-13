#!/usr/bin/env bash
# mirror-read one-command installer:
# 1. Creates `venv/` and installs Python dependencies (PyYAML, Pillow, requests; optional `--with-playwright`)
# 2. Symlinks `mirror-read` CLI into `~/.local/bin/mirror-read`
# 3. On macOS, compiles `~/Applications/WeReadRotator.app` (skips if already present to preserve TCC Accessibility grant)
# 4. Symlinks `skill/mirror-read` into existing `~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.hermes/skills`
# 5. Automatically pulls & installs upstream `ljg-book` skill from https://github.com/lijigang/ljg-skills (MIT License) if missing
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WITH_PLAYWRIGHT=0
SKIP_LJG_BOOK=0
UPDATE_LJG_BOOK=0
EXTRA_SKILL_DIRS=()
LJG_REPO_URL="https://github.com/lijigang/ljg-skills.git"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --with-playwright)
      WITH_PLAYWRIGHT=1
      shift
      ;;
    --skip-ljg-book)
      SKIP_LJG_BOOK=1
      shift
      ;;
    --update-ljg-book)
      UPDATE_LJG_BOOK=1
      shift
      ;;
    --skill-dir)
      EXTRA_SKILL_DIRS+=("$2")
      shift 2
      ;;
    *)
      echo "未知参数: $1（支持 --with-playwright | --update-ljg-book | --skip-ljg-book | --skill-dir <DIR>）" >&2
      exit 1
      ;;
  esac
done

chmod +x "$REPO_DIR/mirror-read" "$REPO_DIR/macos/build_rotator_app.sh"

echo "[1/5] 创建虚拟环境并安装基础依赖..."
python3 -m venv "$REPO_DIR/venv"
"$REPO_DIR/venv/bin/pip" install --quiet --upgrade pip
"$REPO_DIR/venv/bin/pip" install --quiet -r "$REPO_DIR/requirements.txt"

if [[ "$WITH_PLAYWRIGHT" -eq 1 ]]; then
  echo "      正在安装 Playwright 与 Chromium（供单机自动上传微信读书使用）..."
  "$REPO_DIR/venv/bin/pip" install --quiet playwright
  "$REPO_DIR/venv/bin/playwright" install chromium
fi

echo "[2/5] 链接命令行工具到 ~/.local/bin/mirror-read ..."
mkdir -p "$HOME/.local/bin"
ln -sfn "$REPO_DIR/mirror-read" "$HOME/.local/bin/mirror-read"

echo "[3/5] 检查 macOS 微信读书后台静默归组组件..."
bash "$REPO_DIR/macos/build_rotator_app.sh"

echo "[4/5] 链接 Agent Skill (mirror-read)..."
CANDIDATE_DIRS=(
  "$HOME/.agents/skills"
  "$HOME/.claude/skills"
  "$HOME/.codex/skills"
  "$HOME/.hermes/skills"
)
if [[ ${#EXTRA_SKILL_DIRS[@]} -gt 0 ]]; then
  CANDIDATE_DIRS+=("${EXTRA_SKILL_DIRS[@]}")
fi

ACTIVE_SKILL_DIRS=()
for sdir in "${CANDIDATE_DIRS[@]}"; do
  if [[ -d "$sdir" && ! -L "$sdir" ]]; then
    ln -sfn "$REPO_DIR/skill/mirror-read" "$sdir/mirror-read"
    echo "      已链接 -> $sdir/mirror-read"
    ACTIVE_SKILL_DIRS+=("$sdir")
  fi
done
if [[ ${#ACTIVE_SKILL_DIRS[@]} -eq 0 ]]; then
  mkdir -p "$HOME/.claude/skills"
  ln -sfn "$REPO_DIR/skill/mirror-read" "$HOME/.claude/skills/mirror-read"
  echo "      已创建并链接 -> $HOME/.claude/skills/mirror-read"
  ACTIVE_SKILL_DIRS+=("$HOME/.claude/skills")
fi

echo "[5/5] 检查上游拆书技能 ljg-book (https://github.com/lijigang/ljg-skills, MIT License)..."
if [[ "$SKIP_LJG_BOOK" -eq 1 ]]; then
  echo "      已按 --skip-ljg-book 跳过安装 ljg-book。"
else
  EXISTING_LJG=""
  for sdir in "${ACTIVE_SKILL_DIRS[@]}"; do
    if [[ -f "$sdir/ljg-book/SKILL.md" ]]; then
      EXISTING_LJG="$sdir/ljg-book"
      break
    fi
  done

  if [[ -n "$EXISTING_LJG" && "$UPDATE_LJG_BOOK" -eq 0 ]]; then
    echo "      已检测到本机 ljg-book ($EXISTING_LJG)，无需重复拉取（传 --update-ljg-book 可从上游更新）。"
  else
    PRIMARY_DIR="${ACTIVE_SKILL_DIRS[0]}"
    TMP_LJG="$(mktemp -d "${TMPDIR:-/tmp}/ljg_skills.XXXXXX")"
    echo "      正在从上游 $LJG_REPO_URL 浅克隆获取最新 ljg-book ..."
    if git clone --depth 1 --quiet "$LJG_REPO_URL" "$TMP_LJG/repo"; then
      rm -rf "$PRIMARY_DIR/ljg-book"
      cp -R "$TMP_LJG/repo/skills/ljg-book" "$PRIMARY_DIR/ljg-book"
      if [[ -f "$TMP_LJG/repo/LICENSE" ]]; then
        cp "$TMP_LJG/repo/LICENSE" "$PRIMARY_DIR/ljg-book/LICENSE"
      fi
      echo "      已安装上游 ljg-book -> $PRIMARY_DIR/ljg-book"
      EXISTING_LJG="$PRIMARY_DIR/ljg-book"
    else
      echo "      [提示] 暂时无法连接 GitHub 拉取 ljg-book，稍后可手动运行: bash install.sh --update-ljg-book" >&2
    fi
    rm -rf "$TMP_LJG"
  fi

  if [[ -n "$EXISTING_LJG" ]]; then
    for sdir in "${ACTIVE_SKILL_DIRS[@]}"; do
      if [[ ! -e "$sdir/ljg-book" ]]; then
        ln -sfn "$EXISTING_LJG" "$sdir/ljg-book"
        echo "      已同步链接 ljg-book -> $sdir/ljg-book"
      fi
    done
  fi
fi

echo ""
echo "安装完成！确保 ~/.local/bin 在 PATH 中，然后执行："
echo "  mirror-read init"
if [[ "$WITH_PLAYWRIGHT" -eq 1 ]]; then
  echo "  mirror-read login-weread   # 首次扫码保存微信读书网页版登录态"
fi
