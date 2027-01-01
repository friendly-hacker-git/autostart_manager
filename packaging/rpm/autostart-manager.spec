# Made with Open Code (AI) for the world
Name:           autostart-manager
Version:        1.5.0
Release:        1
Summary:        Boot and login autostart manager (GTK window and terminal UI)
License:        CC0-1.0
URL:            https://opencode.ai
BuildArch:      noarch
Source0:        autostart-manager-root.tar.gz

Requires:       python3 >= 3.6
Requires:       python3-gobject
Requires:       gtk3
Recommends:     systemd
Recommends:     cronie
Suggests:       sudo, xdotool, wmctrl, xorg-x11-server-xvfb

%description
Autostart Manager lists, adds, enables, disables and removes programs and
scripts that start at boot or at login. It supports desktop autostart files,
systemd system and user services, cron @reboot, /etc/rc.local and /etc/init.d.
The GTK window manages the login account's own entries without an admin
password and elevates itself for system-wide entries; the terminal interface
needs no desktop environment and uses only the Python standard library.

%prep
rm -rf %{_builddir}/payload
mkdir -p %{_builddir}/payload
tar -xzf %{SOURCE0} -C %{_builddir}/payload

%install
rm -rf %{buildroot}
mkdir -p %{buildroot}
cp -a %{_builddir}/payload/root/. %{buildroot}/

%post
if [ "${1:-1}" = "1" ]; then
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

%files
%defattr(-,root,root,-)
/usr/bin/autostart
/usr/lib/autostart-manager/autostart
/usr/lib/autostart-manager/autostart_manager/
/usr/share/applications/autostart-manager.desktop
%doc /usr/share/doc/autostart-manager/README.md
%doc /usr/share/doc/autostart-manager/packages-README.md
%doc /usr/share/doc/autostart-manager/copyright
%license /usr/share/doc/autostart-manager/LICENSE
