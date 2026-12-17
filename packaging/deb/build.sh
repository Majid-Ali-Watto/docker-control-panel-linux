#!/bin/bash
# Builds dist/docker-control-panel_<version>_all.deb from the working tree.
# Usage: packaging/deb/build.sh <version> [output-dir]
set -euo pipefail

VERSION="${1:?usage: build.sh <version> [output-dir]}"
HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="${2:-$ROOT/dist}"
NAME="docker-control-panel"
APP="opt/$NAME"

command -v dpkg-deb > /dev/null || { echo "dpkg-deb not found (install the 'dpkg' package)" >&2; exit 1; }
# Debian versions start with a digit and allow only [A-Za-z0-9.+~-]
[[ "$VERSION" =~ ^[0-9][A-Za-z0-9.+~-]*$ ]] || { echo "invalid version '$VERSION'" >&2; exit 1; }

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/$NAME-deb.XXXXXX")"
trap 'rm -rf -- "$STAGE"' EXIT
PKG="$STAGE/pkg"

# Only what the app needs at run time: no tests, caches, .venv or git data
install -d "$PKG/$APP" "$PKG/DEBIAN" "$PKG/usr/bin" "$PKG/usr/share/applications" \
           "$PKG/usr/share/doc/$NAME" "$PKG/usr/share/icons/hicolor/scalable/apps" \
           "$PKG/usr/share/icons/hicolor/256x256/apps"
cp -r "$ROOT/src" "$PKG/$APP/src"
cp -r "$ROOT/assets" "$PKG/$APP/assets"
install -m 0644 "$ROOT/docker_gui_modular.py" "$ROOT/requirements.txt" "$PKG/$APP/"
install -m 0755 "$ROOT/docker-gui" "$PKG/$APP/docker-gui"
find "$PKG" -name __pycache__ -type d -prune -exec rm -rf -- {} +
find "$PKG" -name '*.pyc' -delete
find "$PKG" -type d -exec chmod 0755 {} +
find "$PKG/$APP" -type f ! -name docker-gui -exec chmod 0644 {} +

# docker-gui follows its own symlink, so /usr/bin/docker-gui reaches the app directory
ln -s "/$APP/docker-gui" "$PKG/usr/bin/docker-gui"
install -m 0644 "$HERE/docker-gui.desktop" "$PKG/usr/share/applications/docker-gui.desktop"
install -m 0644 "$ROOT/assets/docker-icon.svg" "$PKG/usr/share/icons/hicolor/scalable/apps/docker-control-panel.svg"
install -m 0644 "$ROOT/assets/docker-icon.png" "$PKG/usr/share/icons/hicolor/256x256/apps/docker-control-panel.png"

# Docs. The project has no licence file; the copyright file says so instead of inventing one.
install -m 0644 "$ROOT/README.md" "$ROOT/PRIVACY.md" "$ROOT/TERMS.md" "$PKG/usr/share/doc/$NAME/"
cat > "$PKG/usr/share/doc/$NAME/copyright" <<COPYRIGHT
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Docker Control Panel
Upstream-Contact: Majid Ali <majidaliqau@gmail.com>
Source: https://github.com/Majid-Ali-Watto/docker-control-panel-linux

Files: *
Copyright: Majid Ali
License: custom
 No licence file ships with the project. The use terms are in TERMS.md and the
 data handling in PRIVACY.md, both in this directory.
COPYRIGHT
{
    echo "$NAME ($VERSION) unstable; urgency=medium"
    echo
    echo "  * Package built from the upstream source tree."
    echo
    echo " -- Majid Ali <majidaliqau@gmail.com>  $(LC_ALL=C date -R)"
} | gzip -9n > "$PKG/usr/share/doc/$NAME/changelog.gz"
chmod 0644 "$PKG/usr/share/doc/$NAME/"*

SIZE="$(du -sk --exclude=DEBIAN "$PKG" | cut -f1)"
sed -e "s/@VERSION@/$VERSION/" -e "s/@SIZE@/$SIZE/" "$HERE/control.in" > "$PKG/DEBIAN/control"
install -m 0755 "$HERE/postinst" "$HERE/postrm" "$PKG/DEBIAN/"

# md5sums for `dpkg --verify` / debsums
(cd "$PKG" && find . -type f ! -path './DEBIAN/*' -print0 | sort -z | xargs -0 md5sum | sed 's# \./# #') > "$PKG/DEBIAN/md5sums"
chmod 0644 "$PKG/DEBIAN/md5sums"

mkdir -p "$OUT"
DEB="$OUT/${NAME}_${VERSION}_all.deb"
# xz: older dpkg (Ubuntu 20.04) cannot always read the zstd default of new ones
dpkg-deb --root-owner-group -Zxz --build "$PKG" "$DEB" > /dev/null
echo "$DEB"
