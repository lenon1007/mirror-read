#!/usr/bin/env bash
# Compile `weread_shelf_rotate.swift` into a standalone headless `LSUIElement` macOS app
# (`~/Applications/WeReadRotator.app`) so `launchd` / `cron` background tasks get independent
# macOS Accessibility TCC permission without needing Terminal or an IDE open.
#
# NOTE: Skip recompilation if `WeReadRotator.app` already exists unless `--force` is passed,
# because ad-hoc signing generates a new CDHash that would require re-toggling Accessibility in System Settings.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${WEREAD_ROTATOR_APP:-$HOME/Applications/WeReadRotator.app}"
BUNDLE_ID="${WEREAD_ROTATOR_BUNDLE_ID:-com.mirrorread.weread-rotator}"
FORCE=0

for arg in "$@"; do
  if [[ "$arg" == "--force" ]]; then
    FORCE=1
  fi
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "非 macOS 系统，跳过 WeReadRotator.app 编译。"
  exit 0
fi

if [[ -x "$APP_DIR/Contents/MacOS/WeReadRotator" && "$FORCE" -ne 1 ]]; then
  echo "已存在 $APP_DIR（为避免重编译改变 ad-hoc 签名失效辅助功能授权，跳过重编译；如需强制重编请加 --force）。"
  exit 0
fi

mkdir -p "$APP_DIR/Contents/MacOS"

cat > "$APP_DIR/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>WeReadRotator</string>
    <key>CFBundleIdentifier</key>
    <string>${BUNDLE_ID}</string>
    <key>CFBundleName</key>
    <string>WeReadRotator</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>LSUIElement</key>
    <true/>
</dict>
</plist>
EOF

swiftc -O "$SCRIPT_DIR/weread_shelf_rotate.swift" -o "$APP_DIR/Contents/MacOS/WeReadRotator"
codesign --force --sign - "$APP_DIR"
echo "已编译无界面后台分组应用: $APP_DIR"
echo "首次使用请运行一次授权弹窗并在「系统设置 → 隐私与安全性 → 辅助功能」勾选 WeReadRotator："
echo "  /usr/bin/open -W -g -a \"$APP_DIR\" --args --prompt-ax check-ax"
