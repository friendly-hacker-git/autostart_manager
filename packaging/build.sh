#!/usr/bin/env bash
# Made with Open Code (AI) for the world
set -euo pipefail
umask 022

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT="$(cd "$HERE/.." && pwd)"
PKG="autostart-manager"
VERSION="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from autostart_manager.config import APP_VERSION; print(APP_VERSION)' "$PROJECT")"
RELEASE="1"
FINAL_OUT="$PROJECT/packages"
WORK="$(mktemp -d /tmp/autostart-manager-package.XXXXXX)"
OUT="$WORK/out"
STAGE="$WORK/root"
BSDTAR="${BSDTAR:-}"
RPMBUILD="${RPMBUILD:-}"

cleanup() {
    rm -rf "$WORK"
}
trap cleanup EXIT

die() {
    printf 'build: %s\n' "$*" >&2
    exit 1
}

need() {
    command -v "$1" >/dev/null 2>&1 || die "missing build tool: $1"
}

need dpkg-deb
need gzip
need python3
need sha256sum
need tar

if [ -z "$BSDTAR" ]; then
    BSDTAR="$(command -v bsdtar || true)"
fi
[ -n "$BSDTAR" ] && [ -x "$BSDTAR" ] || die "missing build tool: bsdtar (set BSDTAR=/path/to/bsdtar)"

if [ -z "$RPMBUILD" ]; then
    RPMBUILD="$(command -v rpmbuild || true)"
fi
[ -n "$RPMBUILD" ] && [ -x "$RPMBUILD" ] || die "missing build tool: rpmbuild (set RPMBUILD=/path/to/rpmbuild)"

install -d -m 0755 "$OUT"

build_stage() {
    PREFIX=/usr DESTDIR="$STAGE" "$PROJECT/install.sh" >/dev/null
    install -d -m 0755 "$STAGE/usr/share/doc/$PKG"
    install -m 0644 "$HERE/packages-README.md" "$STAGE/usr/share/doc/$PKG/packages-README.md"

    cat > "$STAGE/usr/share/doc/$PKG/copyright" <<'EOF'
Autostart Manager
=================

Author: Open Code (AI) with @FriendlyHacker

This project is released into the public domain under CC0 1.0 Universal.
There are no copyright reservations. See LICENSE for the full text.

Made with Open Code (AI) for the world.
EOF

    find "$STAGE" -type d -exec chmod 0755 {} +
    find "$STAGE/usr/lib/autostart-manager" -type f -exec chmod 0644 {} +
    chmod 0755 "$STAGE/usr/lib/autostart-manager/autostart"
    # The launch helper MUST stay executable: XDG autostart entries call
    # it ("launch --mode minimized -- real command"). The blanket 0644
    # above flattened it in every package up to 1.6.0 - the entries
    # failed with "Permission denied" at every login (user report
    # 2026-12-31: minimized starts "never worked", RustDesk seemed to
    # start on its own).
    chmod 0755 "$STAGE/usr/lib/autostart-manager/autostart_manager/launch"
}

build_deb() {
    local distro="$1"
    local output="$2"
    local root="$WORK/deb-$distro"
    local installed_size

    rm -rf "$root"
    cp -a "$STAGE" "$root"
    install -d -m 0755 "$root/DEBIAN"
    installed_size="$(du -sk "$root" | awk '{print $1}')"

    cat > "$root/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION-$RELEASE
Section: admin
Priority: optional
Architecture: all
Maintainer: Open Code (AI) <noreply@localhost>
Installed-Size: $installed_size
Depends: python3 (>= 3.6), python3-gi, gir1.2-gtk-3.0
Recommends: systemd | cron
Suggests: sudo, xdotool, wmctrl, xvfb
Homepage: https://opencode.ai
X-Package-Distro: $distro
Description: Boot and login autostart manager (GTK window and terminal UI)
 Autostart Manager lists, adds, enables, disables and removes programs
 and scripts that start at boot or at login. It supports desktop
 autostart files, systemd system and user services, cron @reboot,
 /etc/rc.local and /etc/init.d. The GTK window manages the login
 account's own entries without an admin password and elevates itself
 for system-wide entries; the terminal interface needs no desktop
 environment and uses only the Python standard library.
EOF

    cat > "$root/DEBIAN/postinst" <<'EOF'
#!/bin/sh
# Made with Open Code (AI) for the world
set -e

if [ "${1:-}" = "configure" ] && [ -z "${2:-}" ]; then
    cat <<'NOTICE' || true
Autostart Manager: recommendation on KDE Plasma
  To avoid DOUBLE STARTS, turn off Plasma's session restore
  ("Sitzungswiederherstellung") in System Settings > Startup and Shutdown
  > Desktop Session ("Arbeitsflächen-Sitzung") -> "Start with an empty session"
  ("Mit leerer Sitzung starten"). Session restore starts programs that were
  open at logout on its own and can start them a second time alongside
  Autostart Manager's entries.
  Review and apply this setting via TUI or GUI:
    autostart session-restore            (interactive TUI prompt)
    autostart session-restore --disable  (turn off immediately)
  The GTK window also asks once on first start and has a "Session restore" button.
NOTICE
fi

exit 0
EOF
    chmod 0755 "$root/DEBIAN/postinst"

    (
        cd "$root"
        find . -type f ! -path './DEBIAN/*' -printf '%P\0' | sort -z | xargs -0 md5sum > DEBIAN/md5sums
    )

    dpkg-deb --build -Zxz --root-owner-group "$root" "$OUT/$output" >/dev/null
}

build_rpm() {
    local top="$WORK/rpm"
    local built

    install -d -m 0755 "$top/BUILD" "$top/BUILDROOT" "$top/RPMS" "$top/SOURCES" "$top/SPECS" "$top/SRPMS" "$top/rpmdb"
    install -m 0644 "$HERE/rpm/autostart-manager.spec" "$top/SPECS/autostart-manager.spec"
    # The version/release come from the program source (config.py) -
    # otherwise the RPM silently ships as 1.0.0 while the .deb builds
    # carry the real version.
    sed -i "s/^Version:.*/Version:        $VERSION/" "$top/SPECS/autostart-manager.spec"
    sed -i "s/^Release:.*/Release:        $RELEASE/" "$top/SPECS/autostart-manager.spec"
    tar --sort=name --mtime='2026-11-01 00:00:00 UTC' --owner=0 --group=0 --numeric-owner \
        -czf "$top/SOURCES/autostart-manager-root.tar.gz" -C "$WORK" root

    "$RPMBUILD" -bb \
        --dbpath "$top/rpmdb" \
        --define "_dbpath $top/rpmdb" \
        --define "_dbpath_rebuild $top/rpmdb" \
        --define "_topdir $top" \
        --define "_builddir $top/BUILD" \
        --define "_buildrootdir $top/BUILDROOT" \
        "$top/SPECS/autostart-manager.spec"

    built="$(find "$top/RPMS" -type f -name '*.rpm' -print -quit)"
    [ -n "$built" ] || die "rpmbuild produced no package"
    cp "$built" "$OUT/Autostart_Manager_Fedora.rpm"
}

build_arch() {
    local arch="$WORK/arch"
    local installed_size
    local builddate

    rm -rf "$arch"
    cp -a "$STAGE" "$arch"

    cat > "$arch/.INSTALL" <<'EOF'
# Made with Open Code (AI) for the world
post_install() {
    cat <<'NOTICE' || true
Autostart Manager: recommendation on KDE Plasma
  To avoid DOUBLE STARTS, turn off Plasma's session restore
  ("Sitzungswiederherstellung") in System Settings > Startup and Shutdown
  > Desktop Session ("Arbeitsflächen-Sitzung") -> "Start with an empty session"
  ("Mit leerer Sitzung starten"). Session restore starts programs that were
  open at logout on its own and can start them a second time alongside
  Autostart Manager's entries.
  Review and apply this setting via TUI or GUI:
    autostart session-restore            (interactive TUI prompt)
    autostart session-restore --disable  (turn off immediately)
  The GTK window also asks once on first start and has a "Session restore" button.
NOTICE
}

post_upgrade() {
    :
}
EOF

    installed_size="$(find "$arch" -type f -printf '%s\n' | awk '{s+=$1} END {print s+0}')"
    builddate="$(date +%s)"

    cat > "$arch/.PKGINFO" <<EOF
# Generated by build.sh
pkgname = $PKG
pkgbase = $PKG
xdata = pkgtype=pkg
pkgver = $VERSION-$RELEASE
pkgdesc = Boot and login autostart manager (GTK window and terminal UI)
url = https://opencode.ai
builddate = $builddate
packager = Open Code (AI) <noreply@localhost>
size = $installed_size
arch = any
license = CC0-1.0
depend = python
depend = python-gobject
depend = gtk3
EOF

    cat > "$arch/.BUILDINFO" <<EOF
format = 2
pkgname = $PKG
pkgbase = $PKG
pkgver = $VERSION-$RELEASE
pkgarch = any
packager = Open Code (AI) <noreply@localhost>
builddate = $builddate
builddir = /build
startdir = /startdir
buildtool = manual
buildtoolver = 1
buildenv = !distcc
buildenv = color
options = !strip
options = !debug
EOF

    chmod 0644 "$arch/.PKGINFO" "$arch/.BUILDINFO" "$arch/.INSTALL"

    "$BSDTAR" -cf - --format=mtree \
        --uid 0 --gid 0 --uname root --gname root \
        --options='!all,use-set,type,uid,gid,mode,time,size,sha256,link' \
        -C "$arch" . | grep -v '^\. ' | gzip -n > "$WORK/arch.MTREE"
    install -m 0644 "$WORK/arch.MTREE" "$arch/.MTREE"

    "$BSDTAR" --uid 0 --gid 0 --uname root --gname root --format=pax --zstd \
        -cf "$OUT/Autostart_Manager_Arch.pkg.tar.zst" -C "$arch" .
}

write_package_docs() {
    install -m 0644 "$HERE/packages-README.md" "$OUT/README.md"
    install -m 0644 "$PROJECT/project_infos/LICENSE" "$OUT/LICENSE"
    (
        cd "$OUT"
        printf '# Made with Open Code (AI) for the world\n' > SHA256SUMS
        sha256sum "Autostart_Manager_Debian.deb" "Autostart_Manager_Ubuntu.deb" \
            "Autostart_Manager_Fedora.rpm" "Autostart_Manager_Arch.pkg.tar.zst" >> SHA256SUMS
    )
}

build_stage
build_deb debian "Autostart_Manager_Debian.deb"
build_deb ubuntu "Autostart_Manager_Ubuntu.deb"
build_rpm
build_arch
write_package_docs

rm -rf "$FINAL_OUT"
cp -a "$OUT" "$FINAL_OUT"

printf 'Built Autostart Manager %s-%s in %s\n' "$VERSION" "$RELEASE" "$FINAL_OUT"
ls -lh "$FINAL_OUT"
