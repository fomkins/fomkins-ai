#!/bin/bash
set -euo pipefail
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"
APPDIR="$HOME/Applications"
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo 'Для установки нужен Mac с Apple Silicon.'; exit 1
fi
if [[ "$(sw_vers -productVersion | cut -d. -f1)" -lt 15 ]]; then echo "Нужна macOS 15+"; exit 1; fi
if /usr/bin/pgrep -f '/Contents/MacOS/(GPTDesktop|FomkinsDesktop)( |$)' >/dev/null; then
  echo 'Закрой Fomkins AI и GPT-OSS через Cmd+Q и повтори установку.'; exit 1
fi
xcode-select -p >/dev/null || { echo 'Нужны Apple Command Line Tools: xcode-select --install'; exit 1; }
[[ ! -L "$APPDIR" ]] || { echo "Папка Applications не должна быть ссылкой."; exit 1; }
mkdir -p "$APPDIR"
PY=""
case "${1:-}" in
  --fresh) PY="${PYTHON:-python3.12}";;
  "") for candidate in "$HOME/GPT-OSS/.venv/bin/python" "$HOME/FomkinsAI/.venv/bin/python" "$(command -v python3 || true)"; do
        if [[ -x "$candidate" ]] && "$candidate" -c 'import sys; assert sys.version_info >= (3,10)' ; then PY="$candidate"; break; fi
      done ;;
  *) echo 'bash install.sh для обновления или bash install.sh --fresh для новой установки'; exit 2;;
esac
[[ -n "$PY" ]] || { echo 'Не найден Python 3.10+.'; exit 1; }
export PYTHONDONTWRITEBYTECODE=1
TMP="$(mktemp -d "$APPDIR/.fomkins-preview.XXXXXX")"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT
trap 'echo "Установка остановлена. Проверь сообщение выше." >&2' ERR
echo "Собираю Fomkins AI 18"
mkdir -p "$TMP/Fomkins AI.app/Contents/MacOS" "$TMP/Fomkins AI.app/Contents/Resources"
BUNDLE="$TMP/Fomkins AI.app"
cp "$HERE/ui/"{index.html,style.css,app.js,Fomkins.png,Fomkins.icns} "$BUNDLE/Contents/Resources/"
cat > "$BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>FomkinsDesktop</string>
<key>CFBundleIdentifier</key><string>dev.fomkins.ai.desktop</string>
<key>CFBundleName</key><string>Fomkins AI</string>
<key>CFBundleDisplayName</key><string>Fomkins AI</string>
<key>CFBundleIconFile</key><string>Fomkins.icns</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>18.0.0</string>
<key>CFBundleShortVersionString</key><string>18.0.0</string>
<key>LSMinimumSystemVersion</key><string>15.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSAppleEventsUsageDescription</key><string>Only requested Safari and Finder actions. Page reads and trash actions require confirmation.</string>
<key>NSDesktopFolderUsageDescription</key><string>Find files and create folders at your request.</string>
<key>NSDocumentsFolderUsageDescription</key><string>Find documents at your request.</string>
<key>NSDownloadsFolderUsageDescription</key><string>Find downloaded files at your request.</string>
</dict></plist>
PLIST
/usr/bin/plutil -lint "$BUNDLE/Contents/Info.plist"
/usr/bin/xcrun swiftc -O -framework AppKit -framework WebKit -framework PDFKit -framework UniformTypeIdentifiers "$HERE/macos/FomkinsDesktop.swift" -o "$BUNDLE/Contents/MacOS/FomkinsDesktop"
/usr/bin/xcrun swiftc -O -framework AppKit "$HERE/macos/GPTAgentMac.swift" -o "$BUNDLE/Contents/MacOS/GPTAgentMac"
/usr/bin/codesign --force --sign - "$BUNDLE/Contents/MacOS/GPTAgentMac"
/usr/bin/codesign --force --sign - "$BUNDLE"
/usr/bin/codesign --verify "$BUNDLE"
echo 'Проверяю окружение, историю и приложение'
"$PY" "$HERE/scripts/upgrade.py" "$BUNDLE" "$@"
