#!/bin/zsh
# Сборка установочного DMG для коллег: «Meetings Digest-<версия>.dmg».
#  • внутри .app — код проекта и собственный Python (arm64 + Intel), ставить ничего не нужно;
#  • данные пользователя — в ~/Library/Application Support/Meetings Digest;
#  • стартовые настройки (seed_config.json) делаются из твоего config.json БЕЗ ключей API
#    и без провайдеров из локальной сети; флаг --no-providers — не класть провайдеров вообще.
# Нужны только Command Line Tools (swiftc) и интернет для первой загрузки Python (дальше — кеш).
set -euo pipefail
HERE=${0:A:h}
ROOT=${HERE:h}
VERSION=$(cat "$ROOT/VERSION")
PY_TAG=20261201
PY_VER=3.12.16
NO_PROVIDERS=0
[[ "${1:-}" == "--no-providers" ]] && NO_PROVIDERS=1

OUT="$HERE/dist"
WORK="$OUT/work"
APP="$WORK/Meetings Digest.app"
CACHE="$HERE/.cache"
RES="$APP/Contents/Resources"

rm -rf "$WORK"
mkdir -p "$APP/Contents/MacOS" "$RES" "$CACHE"

echo "→ Python $PY_VER"
SUMS="$CACHE/SHA256SUMS-$PY_TAG"
BASE="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_TAG"
# скачивание с повторами и докачкой: корпоративный прокси/VPN иногда рвёт соединение
fetch() {
  local url=$1 dst=$2 i
  for i in 1 2 3 4 5 6; do
    curl -fL --progress-bar --retry 3 --retry-all-errors -C - -o "$dst.part" "$url" && { mv "$dst.part" "$dst"; return 0; }
    echo "   обрыв загрузки, повтор $i…"; sleep 2
  done
  echo "✗ не удалось скачать $url"; return 1
}
[[ -s "$SUMS" ]] || fetch "$BASE/SHA256SUMS" "$SUMS"
for arch in arm64 x86_64; do
  triple=$([[ $arch == arm64 ]] && echo aarch64 || echo x86_64)
  name="cpython-$PY_VER+$PY_TAG-$triple-apple-darwin-install_only_stripped.tar.gz"
  tgz="$CACHE/$name"
  [[ -s "$tgz" ]] || fetch "$BASE/${name//+/%2B}" "$tgz"
  want=$(grep " $name\$" "$SUMS" | cut -d' ' -f1)
  have=$(shasum -a 256 "$tgz" | cut -d' ' -f1)
  [[ -n "$want" && "$want" == "$have" ]] || { echo "✗ контрольная сумма $name не совпала"; rm -f "$tgz"; exit 1; }
  mkdir -p "$WORK/py-$arch"
  tar -xzf "$tgz" -C "$WORK/py-$arch"
  mv "$WORK/py-$arch/python" "$RES/python-$arch"
  rmdir "$WORK/py-$arch"
  # выкидываем то, что инструменту не нужно (тесты, tkinter, pip, заголовки)
  L="$RES/python-$arch/lib/python3.12"
  rm -rf "$L"/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3,pydoc_data,site-packages/pip*} \
         "$L"/lib-dynload/_tkinter* "$RES/python-$arch"/{include,share} \
         "$RES/python-$arch"/lib/{tcl*,tk*,itcl*,thread*,pkgconfig}
done

echo "→ код"
mkdir -p "$RES/app"
cp -R "$ROOT/digest" "$ROOT/web" "$ROOT/cli.py" "$ROOT/server.py" "$ROOT/VERSION" "$RES/app/"
find "$RES/app" -name __pycache__ -prune -exec rm -rf {} +
/usr/bin/python3 "$ROOT/tools/make_seed.py" "$ROOT/config.json" "$RES/app/seed_config.json" "$NO_PROVIDERS" \
  "~/Library/Application Support/ktalk-assist/transcripts"
grep -q '"api_key": "[^"]' "$RES/app/seed_config.json" && { echo "✗ в seed_config.json попал ключ"; exit 1; }

echo "→ компиляция (arm64 + x86_64)"
for arch in arm64 x86_64; do
  swiftc -O -target $arch-apple-macos13.0 -o "$WORK/MeetingsDigest-$arch" "$HERE/main.swift" \
    -framework Cocoa -framework WebKit -framework UserNotifications
done
lipo -create -output "$APP/Contents/MacOS/MeetingsDigest" "$WORK"/MeetingsDigest-{arm64,x86_64}

echo "→ иконка"
swiftc -O -o "$WORK/make_icon" "$HERE/make_icon.swift" -framework Cocoa
"$WORK/make_icon" "$WORK/AppIcon.iconset"
iconutil -c icns "$WORK/AppIcon.iconset" -o "$RES/AppIcon.icns"

grep -v MDProjectDir "$HERE/Info.plist" \
  | sed "s|<key>CFBundleShortVersionString</key><string>[^<]*|<key>CFBundleShortVersionString</key><string>$VERSION|" \
  > "$APP/Contents/Info.plist"

echo "→ проверка встроенного Python"
TMPD=$(mktemp -d)
MD_DATA_DIR="$TMPD" PYTHONDONTWRITEBYTECODE=1 "$RES/python-$(uname -m)/bin/python3" -I -c \
  "import sys; sys.path.insert(0, '$RES/app'); from digest import config; c = config.load(); \
print('   python', sys.version.split()[0], '· провайдеров:', len(c['providers']), '· папка:', c['transcripts_dir'])"
rm -rf "$TMPD"
find "$RES" -name __pycache__ -path "*/app/*" -prune -exec rm -rf {} +

echo "→ подпись (ad-hoc)"
find "$RES" -type f \( -perm -u+x -o -name "*.so" -o -name "*.dylib" \) -print0 \
  | while IFS= read -r -d '' f; do
      file -b "$f" | grep -q Mach-O && codesign --force -s - "$f" >/dev/null 2>&1
    done
codesign --force -s - "$APP"
codesign --verify --strict "$APP"

echo "→ DMG"
STAGE="$WORK/dmg"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
cp "$HERE/INSTALL.txt" "$STAGE/Как установить.txt"
DMG="$OUT/Meetings Digest-$VERSION.dmg"
rm -f "$DMG"
hdiutil create -quiet -volname "Meetings Digest $VERSION" -srcfolder "$STAGE" -fs HFS+ -format UDZO -ov "$DMG"
rm -rf "$WORK"
echo "✓ $DMG ($(du -h "$DMG" | cut -f1))"
