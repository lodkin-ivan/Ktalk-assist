#!/bin/zsh
# Сборка и установка «Meetings Digest.app». Нужны только Command Line Tools (swiftc).
# Приложение запускает код из папки проекта, поэтому правки Python/HTML подхватываются без пересборки.
set -euo pipefail
HERE=${0:A:h}
ROOT=${HERE:h}
BUILD="$HERE/build"
APP="$BUILD/Meetings Digest.app"

rm -rf "$BUILD"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

echo "→ компиляция"
swiftc -O -o "$APP/Contents/MacOS/MeetingsDigest" "$HERE/main.swift" \
  -framework Cocoa -framework WebKit -framework UserNotifications

echo "→ иконка"
swiftc -O -o "$BUILD/make_icon" "$HERE/make_icon.swift" -framework Cocoa
"$BUILD/make_icon" "$BUILD/AppIcon.iconset"
iconutil -c icns "$BUILD/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns"

sed "s|__PROJECT_DIR__|$ROOT|" "$HERE/Info.plist" > "$APP/Contents/Info.plist"
codesign --force --deep -s - "$APP"

DEST=/Applications
[[ -w "$DEST" ]] || DEST="$HOME/Applications"
mkdir -p "$DEST"
pkill -x MeetingsDigest 2>/dev/null && sleep 1 || true
rm -rf "$DEST/Meetings Digest.app"
cp -R "$APP" "$DEST/"
echo "✓ Установлено: $DEST/Meetings Digest.app"
