#!/bin/sh
# Build + install the Investing View menu bar app into /Applications (macOS, OPS-001).
#   sh ops/install_app.sh            build, install, start it
#   sh ops/install_app.sh uninstall  quit it (stops its server) and remove it
# Safe to re-run after a change to ops/menubar/*.swift or after moving the repo (paths go into config.json).
# The app starts the server when it launches and stops it on Quit; see ops/menubar/InvestingView.swift.
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="/Applications/Investing View.app"
PORT="${PORT:-8790}"

quit_app() {
  osascript -e 'tell application id "com.investingview.menubar" to quit' >/dev/null 2>&1 || true
  sleep 1
  pkill -x InvestingView 2>/dev/null || true
}

if [ "$1" = "uninstall" ]; then
  quit_app; rm -rf "$APP"; echo "removed $APP (start by hand: python3 server.py)"; exit 0
fi

PY="$(command -v python3)"
[ -n "$PY" ] || { echo "python3 not found" >&2; exit 1; }
TMP="$(mktemp -d)"; B="$TMP/Investing View.app"
mkdir -p "$B/Contents/MacOS" "$B/Contents/Resources"

echo "compiling…"
swiftc -O -o "$B/Contents/MacOS/InvestingView" "$ROOT/ops/menubar/InvestingView.swift"

echo "icon…"
swift "$ROOT/ops/menubar/make_icon.swift" "$TMP/icon.png"
mkdir "$TMP/AppIcon.iconset"
for s in 16 32 128 256 512; do
  sips -z $s $s "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$TMP/AppIcon.iconset" -o "$B/Contents/Resources/AppIcon.icns"

cat > "$B/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Investing View</string>
  <key>CFBundleDisplayName</key><string>Investing View</string>
  <key>CFBundleIdentifier</key><string>com.investingview.menubar</string>
  <key>CFBundleExecutable</key><string>InvestingView</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
  <key>NSDesktopFolderUsageDescription</key><string>Investing View starts its server from the project folder on your Desktop.</string>
</dict></plist>
EOF

python3 -c 'import json,sys; json.dump({"repo": sys.argv[1], "python": sys.argv[2], "port": int(sys.argv[3])}, open(sys.argv[4], "w"))' \
  "$ROOT" "$PY" "$PORT" "$B/Contents/Resources/config.json"

quit_app
rm -rf "$APP"
cp -R "$B" "$APP"
codesign --force --deep --sign - "$APP" 2>/dev/null
rm -rf "$TMP"
echo "installed $APP (repo $ROOT, python $PY, port $PORT)"
open "$APP"
echo "started: look for the chart icon in the menu bar"
