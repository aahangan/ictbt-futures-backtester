#!/bin/bash
# Run the paper bot automatically every weekday (macOS launchd).
#
#   scripts/schedule_paper_bot.sh install [profile] [YYYY-MM-DD|-] [ny|london|both] [shadows]
#   scripts/schedule_paper_bot.sh uninstall
#   scripts/schedule_paper_bot.sh status
#
# "shadows" also runs the shadow bots (bot/shadows.py) beside the main bot, each with its own paper account.
# ny (default): starts 09:15 ET Mon-Fri. london/both: starts 01:45 ET Mon-Fri (the evening before, in
# US time zones west of ET), with a 09:15 ET backup start. launchd never runs a second copy while one is
# running, so the backup only matters if the overnight start was missed. The bot stops at 16:15 ET.
# Start times are converted to your Mac's local time zone when you install.
# The Mac must be awake at start time: launchd does not wake a sleeping Mac (see README for pmset).
# While the bot runs, caffeinate keeps the Mac from idle-sleeping.
set -euo pipefail

LABEL="com.ictbt.paperbot"
PROFILE="${2:-standard}"
START_DATE="${3:-}"
[ "$START_DATE" = "-" ] && START_DATE=""
SESSIONS="${4:-ny}"
case "$SESSIONS" in ny|london|both) ;; *) echo "sessions must be ny, london or both"; exit 1 ;; esac
SHADOWS="${5:-}"
case "$SHADOWS" in ""|shadows) ;; *) echo "5th argument must be 'shadows' or empty"; exit 1 ;; esac
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

bot_running() { pgrep -f "$ROOT/run_bot.py" >/dev/null; }

case "${1:-}" in
install)
  if bot_running && [ "${FORCE:-}" != "1" ]; then
    echo "The bot is running right now; reinstalling would stop it. Re-run after it stops (16:15 ET),"
    echo "or with FORCE=1 to stop it now (any open paper position stays in its saved state)."
    exit 1
  fi
  # launchd calendar entries (weekday hour minute, local time) for each ET start time.
  # An ET weekday start can fall on the previous local day (01:45 ET Monday = Sunday 22:45 in California).
  STARTS="$("$ROOT/.venv/bin/python" -c "
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
ny = ZoneInfo('America/New_York')
times = [(9, 15)] if '$SESSIONS' == 'ny' else [(1, 45), (9, 15)]
base = datetime.now(ny).replace(second=0, microsecond=0)
for hh, mm in times:
    for d in range(5):                                   # Mon..Fri in ET
        et = base + timedelta(days=(d - base.weekday()) % 7)
        loc = et.replace(hour=hh, minute=mm).astimezone()
        print((loc.weekday() + 1) % 7, loc.hour, loc.minute)   # launchd: 0 = Sunday
")"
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
    echo "    <string>--mode</string><string>paper</string><string>--until</string><string>16:15</string><string>--profile</string><string>$PROFILE</string><string>--sessions</string><string>$SESSIONS</string>${SHADOWS:+<string>--shadows</string>}${START_DATE:+<string>--not-before</string><string>$START_DATE</string>}"
    echo '  </array>'
    echo '  <key>StartCalendarInterval</key><array>'
    while read -r D HH MM; do
      echo "    <dict><key>Weekday</key><integer>$D</integer><key>Hour</key><integer>$HH</integer><key>Minute</key><integer>$MM</integer></dict>"
    done <<< "$STARTS"
    echo '  </array>'
    echo "  <key>StandardOutPath</key><string>$ROOT/bot_logs/scheduled.log</string>"
    echo "  <key>StandardErrorPath</key><string>$ROOT/bot_logs/scheduled.log</string>"
    echo '</dict></plist>'
  } > "$PLIST"
  plutil -lint "$PLIST" >/dev/null
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do                 # bootout finishes asynchronously
    launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break
    sleep 0.5
  done
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
  echo "Installed: paper bot ($PROFILE, sessions: $SESSIONS${SHADOWS:+, with shadow bots}), stops 16:15 ET${START_DATE:+, beginning $START_DATE}."
  echo "Starts (local weekday 0=Sun, hour, minute):"
  echo "$STARTS" | sed 's/^/  /'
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
