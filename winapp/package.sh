#!/bin/zsh
# Сборка установщика для Windows на Mac: «winapp/dist/Meetings Digest-Setup-<версия>.exe».
#  • внутри — код проекта, оболочка winapp.py (трей + окно Edge) и собственный Python для Windows x64;
#  • данные пользователя — в %APPDATA%\Meetings Digest;
#  • стартовые настройки — как у Mac-сборки: провайдеры без ключей API (--no-providers — без провайдеров).
# Нужны: makensis (brew install makensis), swiftc (для иконки) и интернет для первой загрузки Python.
set -euo pipefail
HERE=${0:A:h}
ROOT=${HERE:h}
VERSION=$(cat "$ROOT/VERSION")
PY_TAG=20261201
PY_VER=3.12.16
NO_PROVIDERS=0
[[ "${1:-}" == "--no-providers" ]] && NO_PROVIDERS=1
command -v makensis >/dev/null || { echo "✗ нужен makensis: brew install makensis"; exit 1; }

OUT="$HERE/dist"
WORK="$OUT/work"
STAGE="$WORK/stage"
CACHE="$ROOT/macapp/.cache"   # общий кеш загрузок с Mac-сборкой

rm -rf "$WORK"
mkdir -p "$STAGE/app" "$CACHE"

echo "→ Python $PY_VER (Windows x64)"
SUMS="$CACHE/SHA256SUMS-$PY_TAG"
BASE="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_TAG"
fetch() {
  local url=$1 dst=$2 i
  for i in 1 2 3 4 5 6; do
    curl -fL --progress-bar --retry 3 --retry-all-errors -C - -o "$dst.part" "$url" && { mv "$dst.part" "$dst"; return 0; }
    echo "   обрыв загрузки, повтор $i…"; sleep 2
  done
  echo "✗ не удалось скачать $url"; return 1
}
[[ -s "$SUMS" ]] || fetch "$BASE/SHA256SUMS" "$SUMS"
name="cpython-$PY_VER+$PY_TAG-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
tgz="$CACHE/$name"
[[ -s "$tgz" ]] || fetch "$BASE/${name//+/%2B}" "$tgz"
want=$(grep " $name\$" "$SUMS" | cut -d' ' -f1)
have=$(shasum -a 256 "$tgz" | cut -d' ' -f1)
[[ -n "$want" && "$want" == "$have" ]] || { echo "✗ контрольная сумма $name не совпала"; rm -f "$tgz"; exit 1; }
tar -xzf "$tgz" -C "$STAGE"
[[ -f "$STAGE/python/pythonw.exe" ]] || { echo "✗ в архиве нет python/pythonw.exe"; exit 1; }
# выкидываем то, что инструменту не нужно
L="$STAGE/python/Lib"
rm -rf "$L"/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3,pydoc_data} "$L"/site-packages/pip* \
       "$STAGE/python"/{include,libs,tcl,Scripts} "$STAGE/python"/DLLs/{_tkinter.pyd,tcl86t.dll,tk86t.dll}
find "$STAGE/python" -name __pycache__ -prune -exec rm -rf {} +

echo "→ код"
cp -R "$ROOT/digest" "$ROOT/web" "$ROOT/cli.py" "$ROOT/server.py" "$ROOT/VERSION" "$HERE/winapp.py" "$STAGE/app/"
find "$STAGE/app" -name __pycache__ -prune -exec rm -rf {} +
/usr/bin/python3 "$ROOT/tools/make_seed.py" "$ROOT/config.json" "$STAGE/app/seed_config.json" "$NO_PROVIDERS"
grep -q '"api_key": "[^"]' "$STAGE/app/seed_config.json" && { echo "✗ в seed_config.json попал ключ"; exit 1; }
cp "$HERE/INSTALL.txt" "$STAGE/INSTALL.txt"

echo "→ иконка"
swiftc -O -o "$WORK/make_icon" "$ROOT/macapp/make_icon.swift" -framework Cocoa
"$WORK/make_icon" "$WORK/icons"
for s in 24 48; do sips -z $s $s "$WORK/icons/icon_256x256.png" --out "$WORK/icons/ico_$s.png" >/dev/null; done
/usr/bin/python3 "$HERE/make_ico.py" "$STAGE/app/icon.ico" "$WORK/icons"/icon_{16x16,32x32,128x128,256x256}.png \
  "$WORK/icons/icon_32x32@2x.png" "$WORK/icons"/ico_{24,48}.png

echo "→ проверка кода (локальным Python, импорт без Windows-части)"
TMPD=$(mktemp -d)
(cd "$TMPD" && MD_DATA_DIR="$TMPD" PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -I -c \
  "import sys; sys.path.insert(0, '$STAGE/app'); import server; from digest import config; c = config.load(); \
print('   провайдеров:', len(c['providers']))")
rm -rf "$TMPD"
/usr/bin/python3 -c "import ast,sys; ast.parse(open(sys.argv[1], encoding='utf-8').read())" "$STAGE/app/winapp.py"

echo "→ установщик (NSIS)"
EXE="$OUT/Meetings Digest-Setup-$VERSION.exe"
rm -f "$EXE"
makensis -V2 -INPUTCHARSET UTF8 -DVERSION="$VERSION" -DSTAGE="$STAGE" -DOUTFILE="$EXE" "$HERE/installer.nsi"
cp "$HERE/INSTALL.txt" "$OUT/Как установить (Windows).txt"
rm -rf "$WORK"
echo "✓ $EXE ($(du -h "$EXE" | cut -f1))"
