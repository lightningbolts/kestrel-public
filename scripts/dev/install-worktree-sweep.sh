#!/usr/bin/env bash
# Installs (or with --uninstall removes) a launchd job that runs `make prune-worktrees` and
# `make clean-test-dbs` from this checkout every day at 04:30, or at the next wake if the Mac was
# asleep (decisions 0488 and 0973).
set -euo pipefail
label=com.clickplatforms.kestrel.prune-worktrees
plist="$HOME/Library/LaunchAgents/$label.plist"
log="$HOME/Library/Logs/kestrel-prune-worktrees.log"
[ "$(uname)" = Darwin ] || { echo "launchd is macOS only; on Linux use a systemd timer" >&2; exit 1; }
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
if [ "${1:-}" = --uninstall ]; then rm -f "$plist"; echo "removed $label"; exit 0; fi

repo=$(cd "$(dirname "$0")/../.." && pwd)
uv=$(command -v uv) || { echo "uv not found" >&2; exit 1; }
# launchd starts jobs with a bare PATH; git, gh and lsof must be on this one.
path="$(dirname "$uv"):$(dirname "$(command -v gh || echo /opt/homebrew/bin/gh)"):/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
mkdir -p "$(dirname "$plist")" "$(dirname "$log")"
cat >"$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array><string>/bin/sh</string><string>$repo/scripts/dev/daily-sweep.sh</string><string>$uv</string></array>
  <key>WorkingDirectory</key><string>$repo</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$path</string></dict>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>4</integer><key>Minute</key><integer>30</integer></dict>
  <key>StandardOutPath</key><string>$log</string>
  <key>StandardErrorPath</key><string>$log</string>
</dict>
</plist>
PLIST
launchctl bootstrap "gui/$(id -u)" "$plist"
echo "installed $label: daily at 04:30 from $repo, log $log"
