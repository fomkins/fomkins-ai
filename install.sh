#!/bin/bash
# First-time Public Preview install. Does not modify ~/GPT-OSS or the existing desktop application.
set -euo pipefail
umask 077
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$HOME/FomkinsAI"
APPDIR="$HOME/Applications"
APP="$APPDIR/Fomkins AI.app"
MODE=""
MODEL_DIR=""
PYTHON_BIN="$(printenv PYTHON || true)"
usage() {
  cat <<'EOF'
Fomkins AI 17.3 Public Preview — Apple silicon, macOS 15+, native Python 3.11–3.13.
  bash install.sh --download-model                 # download pinned ~11.2 GB MLX model
  bash install.sh --reuse-model "$HOME/GPT-OSS/model" # reuse an existing compatible model (no copy)
  bash install.sh --check-only                     # prerequisites and offline tests only
Optional: PYTHON=/absolute/path/to/python3.12 bash install.sh ...
Installs separately into ~/FomkinsAI and ~/Applications/Fomkins AI.app.
No sudo, no Docker, no automatic modification of previous GPT-OSS installations.
EOF
}
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0;;
    --download-model) [[ -z "$MODE" ]] || { usage; exit 2; }; MODE=download; shift;;
    --reuse-model) [[ -z "$MODE" && $# -ge 2 ]] || { usage; exit 2; }; MODE=reuse; MODEL_DIR="$2"; shift 2;;
    --check-only) [[ -z "$MODE" ]] || { usage; exit 2; }; MODE=check; shift;;
    *) usage; exit 2;;
  esac
done
[[ -n "$MODE" ]] || { usage; exit 2; }
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] || { echo "Apple silicon macOS (native arm64 Terminal) required."; exit 1; }
major="$(sw_vers -productVersion | cut -d. -f1)"
[[ "$major" =~ ^[0-9]+$ && "$major" -ge 15 ]] || { echo "macOS 15+ required for this preview."; exit 1; }
xcode-select -p >/dev/null 2>&1 || { echo "Install Apple Command Line Tools: xcode-select --install"; exit 1; }
if [[ -z "$PYTHON_BIN" ]]; then
  for candidate in python3.12 python3.13 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import platform,sys; assert platform.machine()=="arm64" and (3,11)<=sys.version_info[:2]<=(3,13)' >/dev/null 2>&1; then
      PYTHON_BIN="$(command -v "$candidate")"; break
    fi
  done
fi
[[ -n "$PYTHON_BIN" ]] || { echo "Native Python 3.11–3.13 required; Python 3.12 recommended (python.org)."; exit 1; }
"$PYTHON_BIN" -c 'import platform,sys; assert platform.machine()=="arm64" and (3,11)<=sys.version_info[:2]<=(3,13)' || { echo "Use a native supported Python."; exit 1; }
echo "1/5 — Running offline tests (no model, account, or network required)"
PYTHONDONTWRITEBYTECODE=1 "$PYTHON_BIN" "$HERE/scripts/test.py"
[[ "$MODE" != check ]] || { echo "Offline checks passed. Model/Metal and app compilation were not tested."; exit 0; }
# Never overwrite the private app, an unknown directory, or even a previous Public Preview.
[[ ! -L "$ROOT" && ! -L "$APPDIR" && ! -e "$APP" && ! -L "$APP" ]] || { echo "Existing app or symlink detected; will not overwrite. Move the old Public Preview aside manually."; exit 1; }
if [[ -e "$ROOT" ]]; then
  [[ -d "$ROOT" && -f "$ROOT/.fomkins-installing" && ! -L "$ROOT/.fomkins-installing" && ! -e "$ROOT/.fomkins-installed" ]] || { echo "Existing FomkinsAI data directory; refusing to overwrite it."; exit 1; }
else
  mkdir "$ROOT"; : > "$ROOT/.fomkins-installing"
fi
mkdir -p "$APPDIR"
for sub in core memory projects .venv; do
  [[ ! -L "$ROOT/$sub" ]] || { echo "Unexpected symlink in runtime directory: $sub"; exit 1; }
done
mkdir -p "$ROOT/core" "$ROOT/memory" "$ROOT/projects"
TMP="$(mktemp -d "$APPDIR/.fomkins-preview.XXXXXX")"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT
trap 'echo "Install stopped. No old GPT-OSS files were altered. Retry the same install command to resume the incomplete Public Preview." >&2' ERR
echo "2/5 — Building native application"
mkdir -p "$TMP/Fomkins AI.app/Contents/MacOS" "$TMP/Fomkins AI.app/Contents/Resources"
BUNDLE="$TMP/Fomkins AI.app"
cp "$HERE/ui/"{index.html,style.css,app.js,Fomkins.png,Fomkins.icns} "$BUNDLE/Contents/Resources/"
cat > "$BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>FomkinsDesktop</string>
<key>CFBundleIdentifier</key><string>dev.fomkins.ai.preview</string>
<key>CFBundleName</key><string>Fomkins AI</string>
<key>CFBundleDisplayName</key><string>Fomkins AI</string>
<key>CFBundleIconFile</key><string>Fomkins.icns</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>17.3.0</string>
<key>CFBundleShortVersionString</key><string>17.3.0</string>
<key>LSMinimumSystemVersion</key><string>15.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSAppleEventsUsageDescription</key><string>Only requested Safari and Finder actions. Page reads and trash actions require confirmation.</string>
<key>NSDesktopFolderUsageDescription</key><string>Find files and create folders at your request.</string>
<key>NSDocumentsFolderUsageDescription</key><string>Find documents at your request.</string>
<key>NSDownloadsFolderUsageDescription</key><string>Find downloaded files at your request.</string>
</dict></plist>
PLIST
/usr/bin/plutil -lint "$BUNDLE/Contents/Info.plist"
/usr/bin/xcrun swiftc -O -framework AppKit -framework WebKit -framework PDFKit -framework UniformTypeIdentifiers "$HERE/macos/GPTDesktop16.swift" -o "$BUNDLE/Contents/MacOS/FomkinsDesktop"
/usr/bin/xcrun swiftc -O -framework AppKit "$HERE/macos/GPTAgentMac.swift" -o "$BUNDLE/Contents/MacOS/GPTAgentMac"
/usr/bin/codesign --force --sign - "$BUNDLE/Contents/MacOS/GPTAgentMac"
/usr/bin/codesign --force --sign - "$BUNDLE"
/usr/bin/codesign --verify "$BUNDLE"
echo "3/5 — Creating isolated Python environment and installing dependencies"
"$PYTHON_BIN" -m venv "$ROOT/.venv"
PY="$ROOT/.venv/bin/python"
"$PY" -m pip install --only-binary=:all: -r "$HERE/requirements-macos.txt"
"$PY" -m pip check
"$PY" -c 'from mlx_lm import load,stream_generate; from mlx_lm.sample_utils import make_sampler,make_logits_processors; import mlx.core as mx; print("MLX imports verified")'
echo "4/5 — Preparing model and installing runtime"
if [[ "$MODE" == reuse ]]; then
  "$PY" "$HERE/scripts/model_setup.py" "$ROOT/model" --reuse "$MODEL_DIR"
else
  "$PY" "$HERE/scripts/model_setup.py" "$ROOT/model" --download
fi
cp "$HERE/core/"*.py "$ROOT/core/"
PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/core/v16_core.py" --self-test
PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/core/custom_v16.py" --self-test
echo "5/5 — Installing locally built app (ad-hoc signed, not notarized)"
[[ ! -e "$APP" && ! -L "$APP" ]] || { echo "App already exists; refusing to overwrite."; exit 1; }
mv "$BUNDLE" "$APP"
mv "$ROOT/.fomkins-installing" "$ROOT/.fomkins-installed"
echo "Installed: $APP"
echo "Runtime and separate new history: $ROOT"
echo "Open Fomkins AI, send a short message, and verify an answer on this Mac."
/usr/bin/open "$APP"
