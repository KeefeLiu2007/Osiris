#!/bin/bash
# Make Osiris start by itself when you log in (no Terminal needed).
#   bash autostart.sh on    turn it on (and start Osiris now)
#   bash autostart.sh off   turn it off
cd "$(dirname "$0")"
DIR="$(pwd)"
APP="$HOME/Applications/Osiris.app"
LOG="$HOME/Library/Logs/Osiris.log"

case "$1" in
  on)
    if [ ! -x .venv/bin/python ]; then
      echo "Please run  bash setup.sh  first."; exit 1
    fi
    mkdir -p "$HOME/Applications"
    rm -rf "$APP"

    # 1. Build a tiny Osiris app that runs Osiris in the background.
    osacompile -o "$APP" -e "do shell script \"cd \" & quoted form of \"$DIR\" & \" && ./.venv/bin/python osiris.py >> \" & quoted form of \"$LOG\" & \" 2>&1\"" || exit 1
    PLIST="$APP/Contents/Info.plist"
    plutil -replace NSMicrophoneUsageDescription -string "Osiris listens for its name so it can help you." "$PLIST"
    plutil -replace NSAppleEventsUsageDescription -string "Osiris controls music, volume and brightness when you ask." "$PLIST"
    plutil -replace LSUIElement -bool true "$PLIST"          # no Dock icon
    plutil -replace CFBundleIdentifier -string "com.osiris.assistant" "$PLIST"
    plutil -replace CFBundleName -string "Osiris" "$PLIST"
    codesign --force --deep --sign - "$APP" >/dev/null 2>&1

    # 2. Add it to Login Items.
    osascript -e 'tell application "System Events" to delete (every login item whose name is "Osiris")' >/dev/null 2>&1
    osascript -e "tell application \"System Events\" to make login item at end with properties {path:\"$APP\", hidden:true}" >/dev/null \
      || echo "Couldn't add the login item automatically. Add $APP in System Settings → General → Login Items."

    # 3. Start it now (stop a Terminal copy first, if one is running).
    pkill -f "$DIR/.venv/bin/python osiris.py" 2>/dev/null
    pkill -f "python osiris.py" 2>/dev/null
    sleep 1
    open "$APP"
    echo
    echo "Done! Osiris will now start by itself whenever you log in."
    echo "If macOS asks to let Osiris use the microphone, click Allow."
    echo "You can also start it any time by opening Osiris from your Applications folder in Finder (Go → Home → Applications)."
    echo "If something goes wrong, the log is at: $LOG"
    ;;
  off)
    osascript -e 'tell application "System Events" to delete (every login item whose name is "Osiris")' >/dev/null 2>&1
    pkill -f "python osiris.py" 2>/dev/null
    rm -rf "$APP"
    echo "Osiris will no longer start when you log in."
    ;;
  *)
    echo "Usage:  bash autostart.sh on    or    bash autostart.sh off"
    ;;
esac
