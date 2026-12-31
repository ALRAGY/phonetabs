#!/bin/sh
# Builds dist/PhoneTabs-Setup.exe and dist/PhoneTabs-windows.zip on Linux.
#   packaging/windows/build.sh [CACHE]
# On Ubuntu: apt install gcc-mingw-w64-x86-64 nsis librsvg2-bin zstd zip
set -eu
cd "$(dirname "$0")/../.."
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' phonetabs/__init__.py)
WORK=$(mktemp -d)
mkdir -p dist
python3 packaging/windows/bundle.py "$WORK/PhoneTabs" ${1:+"$1"}

ICON=$(echo phonetabs/data/icons/hicolor/scalable/apps/*.svg)
for size in 16 24 32 48 64 256; do
  rsvg-convert -w $size -h $size "$ICON" -o "$WORK/$size.png"
done
python3 packaging/windows/ico.py "$WORK/phonetabs.ico" "$WORK"/16.png "$WORK"/24.png "$WORK"/32.png "$WORK"/48.png \
  "$WORK"/64.png "$WORK"/256.png
cat > "$WORK/launcher.rc" <<EOF
1 ICON "phonetabs.ico"
1 VERSIONINFO
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "040904b0"
    BEGIN
      VALUE "FileDescription", "PhoneTabs"
      VALUE "ProductName", "PhoneTabs"
      VALUE "ProductVersion", "$VERSION"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x409, 1200
  END
END
EOF
(cd "$WORK" && x86_64-w64-mingw32-windres launcher.rc launcher.o)
x86_64-w64-mingw32-gcc -O2 -s -municode -mwindows -o "$WORK/PhoneTabs/PhoneTabs.exe" packaging/windows/launcher.c "$WORK/launcher.o"

rm -f dist/PhoneTabs-windows.zip
OUT=$PWD/dist
(cd "$WORK" && zip -qr "$OUT/PhoneTabs-windows.zip" PhoneTabs)
makensis -V2 -DVERSION="$VERSION" -DSOURCE="$WORK/PhoneTabs" -DICON="$WORK/phonetabs.ico" \
  -DOUTPUT="$OUT/PhoneTabs-Setup.exe" packaging/windows/installer.nsi
rm -r -- "$WORK"
ls -l dist
