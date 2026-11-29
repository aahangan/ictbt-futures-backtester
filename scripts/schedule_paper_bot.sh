#!/bin/bash
# Run the paper bot automatically every weekday (macOS launchd).
#
#   scripts/schedule_paper_bot.sh install [profile] [YYYY-MM-DD]   # 9:15-16:15 ET Mon-Fri, optionally from a date
#   scripts/schedule_paper_bot.sh uninstall
#   scripts/schedule_paper_bot.sh status
#
# Start time is given in your Mac's local time zone; it's computed from 9:15 ET when you install.
# The Mac must be awake at start time: launchd does not wake a sleeping Mac (see README for pmset).
# While the bot runs, caffeinate keeps the Mac from idle-sleeping.
set -euo pipefail

LABEL="com.ictbt.paperbot"
PROFILE="${2:-standard}"
START_DATE="${3:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

case "${1:-}" in
install)
  # local hour/minute that equals 09:15 New York today
  read -r HH MM < <("$ROOT/.venv/bin/python" -c "
from datetime import datetime
from zoneinfo import ZoneInfo
l = datetime.now(ZoneInfo('America/New_York')).replace(hour=9, minute=15).astimezone()
print(l.hour, l.minute)")
  mkdir -p "$ROOT/bot_logs" "$HOME/Library/LaunchAgents"
  {
    echo '<?xml version="1.0" encoding="UTF-8"?>'
    echo '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
    echo '<plist version="1.0"><dict>'
    echo "  <key>Label</key><string>$LABEL</string>"
    echo "  <key>WorkingDirectory</key><string>$ROOT</string>"
    echo '  <key>ProgramArguments</key><array>'
    echo '    <string>/usr/bin/caffeinate</string><string>-i</string>'
    echo "    <string>$ROOT/.venv/bin/python</string><string>-u</string><string>$ROOT/run_bot.py</string>"
    echo "    <string>--mode</string><string>paper</string><string>--until</string><string>16:15</string><string>--profile</string><string>$PROFILE</string>${START_DATE:+<string>--not-before</string><string>$START_DATE</string>}"
    echo '  </array>'
    echo '  <key>StartCalendarInterval</key><array>'
    for d in 1 2 3 4 5; do
      echo "    <dict><key>Weekday</key><integer>$d</integer><key>Hour</key><integer>$HH</integer><key>Minute</key><integer>$MM</integer></dict>"
    done
    echo '  </array>'
    echo "  <key>StandardOutPath</key><string>$ROOT/bot_logs/scheduled.log</string>"
    echo "  <key>StandardErrorPath</key><string>$ROOT/bot_logs/scheduled.log</string>"
    echo '</dict></plist>'
  } > "$PLIST"
  plutil -lint "$PLIST" >/dev/null
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  printf 'Installed: paper bot (%s) starts Mon-Fri at %02d:%02d local (09:15 ET), stops 16:15 ET%s.\n' \
    "$PROFILE" "$HH" "$MM" "${START_DATE:+, beginning $START_DATE}"
  echo "Log: $ROOT/bot_logs/scheduled.log   Journal: $ROOT/bot_logs/journal.jsonl"
  ;;
uninstall)
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Removed the paper bot schedule."
  ;;
status)
  launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | grep -E "state|last exit|runs" || echo "Not installed."
  ;;
*)
  echo "usage: $0 install|uninstall|status"; exit 1 ;;
esac
