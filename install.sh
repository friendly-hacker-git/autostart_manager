#!/usr/bin/env bash
# Made with Open Code (AI) for the world
set -euo pipefail

APP="autostart-manager"
PREFIX="${PREFIX:-/usr/local}"
DESTDIR="${DESTDIR:-}"
PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIBDIR="$PREFIX/lib/$APP"
BINDIR="$PREFIX/bin"
DOCDIR="$PREFIX/share/doc/$APP"

usage() {
    cat <<'EOF'
Usage:
  sudo ./install.sh              install to /usr/local
  sudo PREFIX=/usr ./install.sh  install to /usr
  ./install.sh --uninstall       remove an installation from PREFIX

Environment:
  PREFIX   installation prefix (default: /usr/local)
  DESTDIR  staging directory for package builds (optional)
EOF
}

need_root() {
    if [ -z "$DESTDIR" ] && [ "$(id -u)" -ne 0 ]; then
        printf 'install.sh: please run with sudo (or set DESTDIR for staging).\n' >&2
        exit 1
    fi
}

case "${1:-}" in
    -h|--help)
        usage
        exit 0
        ;;
    --uninstall)
        need_root
        rm -f "$DESTDIR$BINDIR/autostart"
        rm -f "$DESTDIR$PREFIX/share/applications/autostart-manager.desktop"
        rm -rf "$DESTDIR$LIBDIR" "$DESTDIR$DOCDIR"
        printf 'Removed %s from %s.\n' "$APP" "$PREFIX"
        printf 'Autostart entries created by users were not touched.\n'
        exit 0
        ;;
    "")
        ;;
    *)
        printf 'install.sh: unknown option: %s\n' "$1" >&2
        usage >&2
        exit 2
        ;;
esac

need_root
case "$PREFIX" in
    /*) ;;
    *) printf 'install.sh: PREFIX must be an absolute path.\n' >&2; exit 2 ;;
esac

install -d -m 0755 "$DESTDIR$LIBDIR" "$DESTDIR$BINDIR" "$DESTDIR$DOCDIR"
install -m 0755 "$PROJECT/autostart" "$DESTDIR$LIBDIR/autostart"
rm -rf "$DESTDIR$LIBDIR/autostart_manager"
cp -a "$PROJECT/autostart_manager" "$DESTDIR$LIBDIR/"
find "$DESTDIR$LIBDIR/autostart_manager" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$DESTDIR$LIBDIR/autostart_manager" -type f -name '*.pyc' -delete
find "$DESTDIR$LIBDIR/autostart_manager" -type d -exec chmod 0755 {} +
find "$DESTDIR$LIBDIR/autostart_manager" -type f -exec chmod 0644 {} +
# Start-mode helper (task 9): desktop entries with "minimized"/"headless"
# call this launcher. It must stay EXECUTABLE.
install -m 0755 "$PROJECT/autostart_manager/launch" "$DESTDIR$LIBDIR/autostart_manager/launch"
# The manager finds the helper by itself: installed standard paths first,
# then the copy next to the package (source installs in /usr/local).
install -m 0644 "$PROJECT/project_infos/README.md" "$DESTDIR$DOCDIR/README.md"
install -m 0644 "$PROJECT/project_infos/LICENSE" "$DESTDIR$DOCDIR/LICENSE"
ln -sfn "$LIBDIR/autostart" "$DESTDIR$BINDIR/autostart"

# Program shortcut (menu entry) - opens the GTK GUI (new, 1.4.0). It
# starts WITHOUT root: the user view manages the login account's own
# autostart; the "System view" button inside elevates itself through
# pkexec when system-wide entries are needed. The terminal interface
# stays available as `autostart` in any shell.
APPSDIR="$DESTDIR$PREFIX/share/applications"
install -d -m 0755 "$APPSDIR"
cat > "$APPSDIR/autostart-manager.desktop" <<EOF
# Made with Open Code (AI) for the world
[Desktop Entry]
Type=Application
Version=1.0
Name=Autostart Manager
Comment=Manage programs that start automatically at boot or at login
Comment[de]=Programme verwalten, die beim Start oder Login automatisch laufen
Exec=$PREFIX/bin/autostart --gui
Terminal=false
Categories=System;Settings;
Keywords=autostart;boot;startup;systemd;cron;rc.local;launch;
EOF
chmod 0644 "$APPSDIR/autostart-manager.desktop"

printf 'Installed %s to %s.\n' "$APP" "$PREFIX"
printf 'Run: autostart\n'
printf 'Menu entry: %s/autostart-manager.desktop\n' "$PREFIX/share/applications"

# KDE Plasma session restore recommendation:
# Interactive terminal installs ask via the TUI prompt when session restore is
# currently active. Non-interactive installs only print the recommendation and
# never prompt or touch user settings. Package staging (DESTDIR) skips it.
if [ -z "$DESTDIR" ]; then
    HELPER="$LIBDIR/autostart"
    if [ -t 0 ] && [ -t 1 ]; then
        INVOKING_HOME="${AUTOSTART_HOME:-}"
        if [ -z "$INVOKING_HOME" ] && [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ] && command -v runuser >/dev/null 2>&1; then
            INVOKING_HOME="$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6)"
        fi
        if [ -n "$INVOKING_HOME" ] && [ -d "$INVOKING_HOME" ]; then
            runuser -u "$SUDO_USER" -- env HOME="$INVOKING_HOME" XDG_CONFIG_HOME="$INVOKING_HOME/.config" SUDO_USER="" \
                "$HELPER" session-restore --install || true
        else
            "$HELPER" session-restore --install || true
        fi
    else
        cat <<'EOF'

Recommendation: turn off KDE Plasma's session restore ("Sitzungswiederherstellung")
to avoid double starts (System Settings > Startup and Shutdown > Desktop Session
-> "Start with an empty session" / "Mit leerer Sitzung starten").
To let Autostart Manager check and apply this for you, run:
  autostart session-restore            (interactive TUI prompt)
  autostart session-restore --disable  (turn off immediately)
  autostart --gui                      (GTK window: asks once on first start)
EOF
    fi
fi
