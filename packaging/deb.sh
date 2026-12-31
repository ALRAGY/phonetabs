#!/bin/sh
# Builds dist/phonetabs_VERSION_all.deb; needs make, gettext and dpkg-deb.
set -eu
cd "$(dirname "$0")/.."
VERSION=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' phonetabs/__init__.py)
SITE=$(python3 -c 'import phonetabs; print(phonetabs.WEBSITE)')
ROOT=$(mktemp -d)
chmod 755 "$ROOT"
make -s install DESTDIR="$ROOT" PREFIX=/usr
install -Dm644 LICENSE "$ROOT/usr/share/doc/phonetabs/copyright"
install -m644 NOTICE THIRD_PARTY.md "$ROOT/usr/share/doc/phonetabs"
mkdir "$ROOT/DEBIAN"
cat > "$ROOT/DEBIAN/control" <<END
Package: phonetabs
Version: $VERSION
Architecture: all
Maintainer: The PhoneTabs contributors <noreply@github.com>
Section: utils
Priority: optional
Homepage: $SITE
Installed-Size: $(du -sk "$ROOT/usr" | cut -f1)
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0 (>= 4.14), gir1.2-adw-1 (>= 1.5), gir1.2-gstreamer-1.0,
 gir1.2-gst-plugins-base-1.0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad,
 gstreamer1.0-libav, adwaita-icon-theme, librsvg2-common
Recommends: adb, android-sdk-platform-tools-common, gstreamer1.0-gtk4
Description: apps of your Android phone, in tabs on your computer
 Opens each app of a connected Android phone in a tab or window of its own,
 with its notifications, calls and quick settings in a side panel.
END
cat > "$ROOT/DEBIAN/prerm" <<'END'
#!/bin/sh
set -e
find /usr/share/phonetabs -name __pycache__ -type d -prune -exec rm -r {} + 2>/dev/null || true
END
chmod 755 "$ROOT/DEBIAN/prerm"
mkdir -p dist
dpkg-deb --root-owner-group --build "$ROOT" "dist/phonetabs_${VERSION}_all.deb"
rm -r -- "$ROOT"
