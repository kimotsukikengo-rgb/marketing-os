#!/usr/bin/env bash
# macOS launchd install script
# 毎日09:00 JSTに daily_loop.py を実行、15分ごとに quick_loop を実行

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PLIST_DIR="$HOME/Library/LaunchAgents"
mkdir -p "$PLIST_DIR"

PYTHON_BIN="$(command -v python3)"
DAILY_PLIST="$PLIST_DIR/com.marketing-os.daily.plist"
QUICK_PLIST="$PLIST_DIR/com.marketing-os.quick.plist"

cat > "$DAILY_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple Computer//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.marketing-os.daily</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>${PROJECT_DIR}/scripts/daily_loop.py</string>
  </array>
  <key>WorkingDirectory</key><string>${PROJECT_DIR}</string>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>${PROJECT_DIR}/data/logs/daily.out.log</string>
  <key>StandardErrorPath</key><string>${PROJECT_DIR}/data/logs/daily.err.log</string>
  <key>RunAtLoad</key><false/>
</dict></plist>
EOF

cat > "$QUICK_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple Computer//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.marketing-os.quick</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>${PROJECT_DIR}/scripts/daily_loop.py</string>
    <string>--quick</string>
  </array>
  <key>WorkingDirectory</key><string>${PROJECT_DIR}</string>
  <key>StartInterval</key><integer>900</integer>
  <key>StandardOutPath</key><string>${PROJECT_DIR}/data/logs/quick.out.log</string>
  <key>StandardErrorPath</key><string>${PROJECT_DIR}/data/logs/quick.err.log</string>
  <key>RunAtLoad</key><false/>
</dict></plist>
EOF

launchctl unload "$DAILY_PLIST" 2>/dev/null || true
launchctl unload "$QUICK_PLIST" 2>/dev/null || true
launchctl load "$DAILY_PLIST"
launchctl load "$QUICK_PLIST"

echo "✅ Installed:"
echo "  - $DAILY_PLIST  (毎日09:00 JST)"
echo "  - $QUICK_PLIST  (15分ごと)"
echo ""
echo "確認: launchctl list | grep marketing-os"
echo "停止: launchctl unload $DAILY_PLIST $QUICK_PLIST"
