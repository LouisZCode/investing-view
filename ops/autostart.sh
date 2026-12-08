#!/bin/sh
# Investing View autostart (macOS LaunchAgent): the server starts at login and restarts if it stops.
#   sh ops/autostart.sh install     write + load ~/Library/LaunchAgents/com.investingview.server.plist
#   sh ops/autostart.sh uninstall   stop + remove it (back to starting by hand)
#   sh ops/autostart.sh status      is it loaded / is the port answering
#   sh ops/autostart.sh restart     after a code change (git pull etc.)
# Log: ~/Library/Logs/investingview.log  (the [mcp] lines show each agent call)
set -e
LABEL=com.investingview.server
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$(command -v python3)"
LOG="$HOME/Library/Logs/investingview.log"
PORT="${PORT:-8765}"
DOMAIN="gui/$(id -u)"

case "$1" in
install)
  mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>-u</string><string>$ROOT/server.py</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>PORT</key><string>$PORT</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict></plist>
EOF
  if lsof -ti ":$PORT" >/dev/null 2>&1; then
    echo "port $PORT is in use (a server started by hand?): stopping it"
    kill $(lsof -ti ":$PORT") 2>/dev/null || true; sleep 1
  fi
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  launchctl bootstrap "$DOMAIN" "$PLIST"
  sleep 2
  "$0" status
  ;;
uninstall)
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "autostart removed (start by hand: python3 server.py)"
  ;;
restart)
  launchctl kickstart -k "$DOMAIN/$LABEL" && sleep 2 && "$0" status
  ;;
status)
  if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then echo "autostart: installed ($PLIST)"; else echo "autostart: not installed"; fi
  if curl -s -o /dev/null "http://127.0.0.1:$PORT/login.html"; then echo "server: running on http://localhost:$PORT"; else echo "server: NOT answering on port $PORT (see $LOG)"; fi
  ;;
*)
  sed -n '2,8p' "$0"; exit 1
  ;;
esac
