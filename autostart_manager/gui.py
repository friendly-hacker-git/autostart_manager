# Made with Open Code (AI) for the world
"""GTK 3 desktop interface for the Autostart Manager (new, 1.4.0).

The window has two modes:

  * user mode (default) - manages the login account's OWN autostart:
    desktop entries, systemd user services and the user's cron. It
    starts without any admin password, which is what desktop users
    (e.g. on Linux Mint XFCE) need day to day.
  * system mode - the whole machine (systemd system services,
    rc.local, init.d). The "System view" button elevates the window
    through pkexec and hands the display environment over (the same
    pattern as the DriveMounter GUI). In system mode the list ALSO
    keeps showing the desktop user's login entries, and the add dialog
    offers the "Run as" list (root first, then every human account).

The terminal interface stays unchanged: run `autostart` in a shell.
"""

import os
import pwd
import shlex
import shutil
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from . import backends, config, model, plasma_session, programs  # noqa: E402
from .app import run_as_choices  # noqa: E402

USER_MECHANISMS = ("xdg", "systemd-user", "cron")
ROOT_MECHANISMS = ("xdg", "systemd-system", "systemd-user", "cron", "rclocal", "initd")

# Scripts without a shebang are started through an interpreter, chosen
# by file extension (same table as the terminal interface).
INTERPRETERS = {
    ".py": "python3",
    ".pl": "perl",
    ".rb": "ruby",
    ".js": "node",
    ".php": "php",
    ".lua": "lua",
    ".sh": "/bin/bash",
    ".bash": "/bin/bash",
}


def resolve_source(raw, home):
    """Turns the source field into a startable argument list.

    Compact version of the terminal resolver: expands ~, finds commands
    on PATH, checks the file and handles scripts (shebang direct,
    without shebang through an interpreter). Returns (argv, workdir,
    error); argv/workdir are None when error is set.
    """
    value = (raw or "").strip()
    if not value:
        return None, None, "Please enter a program, script or command."
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        value = value[1:-1]
    value = os.path.expandvars(value)
    if value == "~" or value.startswith("~/"):
        value = home + value[1:]
    if not os.path.isabs(value):
        found = shutil.which(value)
        if found:
            return [found], os.path.dirname(found) or home, ""
        return None, None, "Command not found: %s" % value
    path = os.path.abspath(value)
    if not os.path.exists(path):
        return None, None, "Path not found: %s" % path
    if os.path.isdir(path):
        return None, None, "This is a directory, not a program or script."
    if not os.path.isfile(path):
        return None, None, "Not a regular file: %s" % path
    try:
        with open(path, "rb") as handle:
            head = handle.read(4096)
    except OSError as exc:
        return None, None, "Cannot read the file: %s" % exc
    binary = b"\x00" in head
    shebang = ""
    if head.startswith(b"#!"):
        end = head.find(b"\n")
        shebang = head[: end if end >= 0 else len(head)].decode("utf-8", "replace")
    executable = os.access(path, os.X_OK)
    if binary and not executable:
        return None, None, "The program is not executable: %s" % path
    argv = [path]
    if not binary:
        if shebang:
            if not executable:
                try:
                    parts = shlex.split(shebang[2:].strip())
                except ValueError:
                    parts = shebang[2:].strip().split()
                if parts:
                    argv = parts + [path]
        else:
            interpreter = INTERPRETERS.get(os.path.splitext(path)[1].lower(), "/bin/bash")
            argv = [interpreter, path]
    return argv, os.path.dirname(path) or home, ""


class ProgramDialog(Gtk.Dialog):
    """Picker for installed programs (desktop files, Flatpak, Snap, PATH)."""

    def __init__(self, parent, cfg):
        Gtk.Dialog.__init__(
            self, title="Choose an installed program", transient_for=parent, modal=True
        )
        self.set_default_size(640, 480)
        self.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "OK", Gtk.ResponseType.OK)
        self.result = None
        self.all_rows = []
        self.store = Gtk.ListStore(str, str, str)
        self.tree = Gtk.TreeView(model=self.store)
        for index, title in enumerate(("Program", "Command", "Source")):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            column.set_resizable(True)
            if index == 0:
                column.set_min_width(200)
            self.tree.append_column(column)
        self.tree.connect("row-activated", lambda *_: self.response(Gtk.ResponseType.OK))
        scroller = Gtk.ScrolledWindow()
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)
        scroller.add(self.tree)
        # Search bar: filters the program list while typing.
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search programs...")
        self.search.connect("search-changed", self.on_search)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        box.pack_start(self.search, False, False, 0)
        box.pack_start(scroller, True, True, 0)
        self.get_content_area().add(box)
        self.fill(cfg)
        self.show_all()

    def on_search(self, *_args):
        self.refill()

    def refill(self):
        needle = self.search.get_text().strip().lower()
        self.store.clear()
        for row in self.all_rows:
            if not needle or needle in row[0].lower() or needle in row[1].lower():
                self.store.append(row)

    def fill(self, cfg):
        try:
            found = programs.discover(cfg)
        except Exception:  # noqa: BLE001 - discovery must never break the dialog
            found = []
        for program in found:
            self.all_rows.append([program.name, " ".join(program.argv), program.source])
        self.refill()


class AddDialog(Gtk.Dialog):
    """The add form: source, name, arguments, mechanism, run as, mode.

    With edit_entry set (new, 1.6.0) the same form edits an EXISTING
    entry: everything is prefilled from it and the OK button reads
    'Save'."""

    def __init__(self, parent, cfg, root_mode, default_mechanism=None, edit_entry=None):
        editing = edit_entry is not None
        Gtk.Dialog.__init__(
            self,
            title="Edit autostart entry" if editing else "Add autostart entry",
            transient_for=parent, modal=True)
        self.set_default_size(560, 520)
        self.add_buttons("Cancel", Gtk.ResponseType.CANCEL,
                         "Save" if editing else "Add", Gtk.ResponseType.OK)
        self.cfg = cfg
        self.result = None

        # Prefill values from the entry being edited.
        prefill_argv = []
        if editing:
            try:
                prefill_argv = model.split_command(edit_entry.command)
            except Exception:  # noqa: BLE001 - a broken split falls back to the raw text
                prefill_argv = []
        prefill_source = prefill_argv[0] if prefill_argv else (edit_entry.command if editing else "")
        prefill_args = " ".join(prefill_argv[1:])
        prefill_mode = getattr(edit_entry, "mode", "normal") if editing else "normal"
        if prefill_mode not in ("normal", "minimized", "headless"):
            prefill_mode = "normal"

        grid = Gtk.Grid(column_spacing=10, row_spacing=8, margin=14)
        self.get_content_area().add(grid)
        row = 0

        # Source: command or path, with a file browser and the program picker.
        grid.attach(Gtk.Label(label="Program / script / command", xalign=0), 0, row, 1, 1)
        source_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.source_entry = Gtk.Entry()
        self.source_entry.set_placeholder_text("e.g. /home/user/backup.sh or firefox")
        if editing:
            self.source_entry.set_text(prefill_source)
        source_row.pack_start(self.source_entry, True, True, 0)
        browse = Gtk.Button(label="Browse...")
        browse.connect("clicked", self.on_browse)
        source_row.pack_start(browse, False, False, 0)
        pick = Gtk.Button(label="Programs...")
        pick.connect("clicked", self.on_pick_program)
        source_row.pack_start(pick, False, False, 0)
        grid.attach(source_row, 1, row, 1, 1)
        row += 1

        grid.attach(Gtk.Label(label="Display name", xalign=0), 0, row, 1, 1)
        self.name_entry = Gtk.Entry()
        self.name_entry.set_placeholder_text("empty = the program name")
        if editing:
            self.name_entry.set_text(edit_entry.name or "")
        grid.attach(self.name_entry, 1, row, 1, 1)
        row += 1

        grid.attach(Gtk.Label(label="Extra arguments", xalign=0), 0, row, 1, 1)
        self.args_entry = Gtk.Entry()
        self.args_entry.set_placeholder_text("optional, e.g. --minimize")
        if editing:
            self.args_entry.set_text(prefill_args)
        grid.attach(self.args_entry, 1, row, 1, 1)
        row += 1

        grid.attach(Gtk.Label(label="Mechanism", xalign=0), 0, row, 1, 1)
        self.mech_combo = Gtk.ComboBoxText()
        for key in (ROOT_MECHANISMS if root_mode else USER_MECHANISMS):
            label, note = self._mechanism_text(key)
            self.mech_combo.append(key, "%s - %s" % (label, note))
        default = (edit_entry.backend if editing and edit_entry.backend in
                   (ROOT_MECHANISMS if root_mode else USER_MECHANISMS) else None)
        default = default or default_mechanism or ("xdg" if cfg.session_desktop else "systemd-user")
        if default not in (ROOT_MECHANISMS if root_mode else USER_MECHANISMS):
            default = "xdg"
        self.mech_combo.set_active_id(default)
        self.mech_combo.connect("changed", self.on_mechanism_changed)
        grid.attach(self.mech_combo, 1, row, 1, 1)
        row += 1

        # Run as: only in the elevated (root) window - a list of the
        # known accounts, root first (same list as the terminal).
        self.run_combo = None
        if root_mode:
            grid.attach(Gtk.Label(label="Run as", xalign=0), 0, row, 1, 1)
            self.run_combo = Gtk.ComboBoxText()
            run_as_default = "root"
            if editing and edit_entry.user:
                run_as_default = edit_entry.user
            for name, description in run_as_choices(cfg):
                self.run_combo.append(
                    name, "%s - %s" % (name, description) if description else name)
            if run_as_default not in [name for name, _d in run_as_choices(cfg)]:
                run_as_default = "root"
            self.run_combo.set_active_id(run_as_default)
            grid.attach(self.run_combo, 1, row, 1, 1)
            row += 1

        grid.attach(Gtk.Label(label="Start mode", xalign=0), 0, row, 1, 1)
        self.mode_combo = Gtk.ComboBoxText()
        for key, label in (("normal", "Normal - as always"),
                           ("minimized", "Minimized - window opens minimized"),
                           ("headless", "Headless - runs WITHOUT a window")):
            self.mode_combo.append(key, label)
        self.mode_combo.set_active_id(prefill_mode)
        self.mode_combo.set_tooltip_text(
            "Only for desktop autostart entries - they need the login session.")
        grid.attach(self.mode_combo, 1, row, 1, 1)
        row += 1

        hint = Gtk.Label(xalign=0)
        hint.set_markup(
            "<small>Start modes change how the program starts on LOGIN (desktop "
            "autostart only). A manual start is never touched. 'Minimized' "
            "appends the app's own start-hidden flag when it has one (e.g. "
            "Signal --start-in-tray) and ENFORCES minimized windows through the "
            "window manager: natively on KDE (KWin, X11 and Wayland), via "
            "xdotool/wmctrl (X11) or kdotool on other desktops.</small>")
        hint.set_line_wrap(True)
        grid.attach(hint, 0, row, 2, 1)

        self.on_mechanism_changed(self.mech_combo)
        self.connect("response", self.on_response)
        self.show_all()

    @staticmethod
    def _mechanism_text(key):
        for mech, label, note in (
            ("xdg", "Desktop autostart (.desktop)", "login session"),
            ("systemd-system", "systemd system service", "boot, root"),
            ("systemd-user", "systemd user service", "login"),
            ("cron", "cron @reboot", "boot, no desktop needed"),
            ("rclocal", "/etc/rc.local", "boot, root"),
            ("initd", "init.d script", "boot, root"),
        ):
            if mech == key:
                return label, note
        return key, ""

    def on_mechanism_changed(self, combo):
        # Start modes exist for the desktop mechanism only - the combo
        # stays VISIBLE (greyed out) everywhere else so the feature
        # remains discoverable.
        self.mode_combo.set_sensitive((combo.get_active_id() or "") == "xdg")

    def on_browse(self, _button):
        dialog = Gtk.FileChooserDialog(
            title="Choose a program or script", transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Open", Gtk.ResponseType.OK)
        if dialog.run() == Gtk.ResponseType.OK:
            self.source_entry.set_text(dialog.get_filename())
        dialog.destroy()

    def on_pick_program(self, _button):
        dialog = ProgramDialog(self, self.cfg)
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            model_, tree_iter = dialog.tree.get_selection().get_selected()
            if tree_iter is not None:
                command = model_[tree_iter][1]
                name = model_[tree_iter][0]
                first = command.split()[0] if command.split() else ""
                rest = command[len(first):].strip()
                self.source_entry.set_text(first)
                if not self.name_entry.get_text().strip():
                    self.name_entry.set_text(name)
                if rest and not self.args_entry.get_text().strip():
                    self.args_entry.set_text(rest)
        dialog.destroy()

    def _reject(self, message):
        info = Gtk.MessageDialog(
            transient_for=self, flags=0, message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK, text=message,
        )
        info.run()
        info.destroy()
        self.stop_emission_by_name("response")

    def on_response(self, dialog, response_id):
        if response_id != Gtk.ResponseType.OK:
            return
        mechanism = self.mech_combo.get_active_id() or "xdg"
        mode = self.mode_combo.get_active_id() or "normal"
        if mode != "normal" and mechanism != "xdg":
            self._reject("Start modes only work with the desktop (XDG) mechanism.")
            return
        run_user = None
        if self.run_combo is not None:
            run_user = self.run_combo.get_active_id()
            if run_user == "root":
                run_user = None
            elif mechanism in ("systemd-system", "rclocal", "initd"):
                self._reject(
                    "The mechanism '%s' always runs as root - choose a user "
                    "mechanism (desktop autostart, systemd user or cron)."
                    % model.BACKEND_LABELS.get(mechanism, mechanism))
                return
        home = self.cfg._home_of(run_user) if run_user else self.cfg.home
        argv, workdir, error = resolve_source(self.source_entry.get_text(), home)
        if error:
            self._reject(error)
            return
        arguments = self.args_entry.get_text().strip()
        if arguments:
            try:
                argv = argv + shlex.split(arguments)
            except ValueError as exc:
                self._reject("Cannot parse the arguments: %s" % exc)
                return
        name = self.name_entry.get_text().strip() or os.path.basename(argv[0])
        self.result = {
            "name": name,
            "argv": argv,
            "workdir": workdir,
            "mechanism": mechanism,
            "mode": mode,
            "run_user": run_user,
        }


def _apply_system_theme():
    """Adapts the window colours to the system colour scheme.

    GTK alone does not follow the desktop's dark mode on every
    distribution (e.g. KDE without a configured GTK style shows a
    light window even in a dark session). The preference is therefore
    read explicitly:

      1. an already dark GTK theme name wins (nothing to do),
      2. the freedesktop portal colour scheme (KDE, GNOME, ...),
      3. KDE's kdeglobals colour scheme as a fallback,
      4. no information at all -> dark (the project's fallback design).

    An explicit GTK_THEME environment variable is always respected.
    """
    if os.environ.get("GTK_THEME"):
        return
    settings = Gtk.Settings.get_default()
    theme = (settings.get_property("gtk-theme-name") or "").lower()
    if "dark" in theme or "black" in theme:
        return
    dark = None  # None = unknown, True/False = clear answer
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Settings",
            "Read",
            GLib.Variant("(ss)", ("org.freedesktop.appearance", "color-scheme")),
            GLib.VariantType("(v)"),
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        value = reply.unpack()[0].unpack()
        if value == 1:
            dark = True
        elif value == 2:
            dark = False
    except Exception:  # noqa: BLE001 - detection is best effort
        dark = None
    if dark is None:
        # KDE fallback: the colour scheme name in the invoking user's
        # kdeglobals (the GUI often runs as root via pkexec).
        try:
            uid = int(os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or os.getuid())
            home = pwd.getpwuid(uid).pw_dir
        except (KeyError, ValueError):
            home = os.path.expanduser("~")
        try:
            with open(os.path.join(home, ".config", "kdeglobals"), "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            text = ""
        scheme = ""
        in_general = False
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                in_general = stripped == "[General]"
                continue
            if in_general and stripped.lower().startswith("colorscheme="):
                scheme = stripped.split("=", 1)[1].strip().lower()
                break
        if scheme:
            dark = "dark" in scheme or "black" in scheme
    if dark is None or dark:
        settings.set_property("gtk-application-prefer-dark-theme", True)


def prompt_session_restore(parent, cfg):
    """GTK 3 prompt for KDE Plasma session restore.

    Asks whether to turn session restore off (recommended against double
    starts) or keep it despite possible double starts. Records the answer
    so the automatic first-run prompt asks at most once. Returns True only
    when the configuration file was changed.
    """
    active = plasma_session.is_session_restore_active(cfg)
    mode = plasma_session.read_login_mode(cfg)
    title = (
        "Turn off KDE Plasma session restore?"
        if active else "KDE Plasma session restore"
    )
    kind = Gtk.MessageType.QUESTION if active else Gtk.MessageType.INFO
    secondary = (
        "KDE Plasma's session restore (\"Sitzungswiederherstellung\") starts programs "
        "that were open at logout on its own. It does not recognise Autostart "
        "Manager's entries as already started and can launch them a second time "
        "(double starts).\n\n"
        "Recommended setting: Start with an empty session "
        "(\"Mit leerer Sitzung starten\") under System Settings > Startup and "
        "Shutdown > Desktop Session (\"Arbeitsflächen-Sitzung\").\n\n"
        "Current setting: loginMode=%s (in ksmserverrc).\n" % mode
    )
    if active:
        secondary += (
            "A backup is saved as ksmserverrc" + plasma_session.BACKUP_SUFFIX + "."
        )
    dialog = Gtk.MessageDialog(
        transient_for=parent, flags=0, message_type=kind,
        buttons=Gtk.ButtonsType.NONE, text=title,
    )
    dialog.format_secondary_text(secondary)
    if active:
        dialog.add_button("Keep session restore", Gtk.ResponseType.CANCEL)
        dialog.add_button("Turn off automatically (recommended)", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
    else:
        dialog.add_button("Keep it off", Gtk.ResponseType.CLOSE)
        dialog.add_button("Turn back on (Plasma default)", Gtk.ResponseType.YES)
        dialog.set_default_response(Gtk.ResponseType.CLOSE)
    try:
        response = dialog.run()
    finally:
        dialog.destroy()

    if response == Gtk.ResponseType.OK and active:
        try:
            backup = plasma_session.disable_session_restore(cfg)
            plasma_session.write_choice(cfg, "disabled")
        except (OSError, config.ConfigError) as exc:
            parent.show_message(
                "Could not change session restore", str(exc), Gtk.MessageType.ERROR)
            return False
        info = "loginMode=emptySession is now set in ksmserverrc."
        if backup:
            info += "\nBackup of the previous configuration:\n" + backup
        info += "\n\nAutostart Manager entries will no longer be started a second time by Plasma session restore."
        parent.show_message("Session restore turned off", info)
        if hasattr(parent, "status_label"):
            parent.status_label.set_text("Session restore turned off (loginMode=emptySession).")
        return True

    if response == Gtk.ResponseType.YES and not active:
        try:
            backup = plasma_session.set_login_mode(cfg, plasma_session.DEFAULT_MODE)
            plasma_session.write_choice(cfg, "keep")
        except (OSError, config.ConfigError) as exc:
            parent.show_message(
                "Could not change session restore", str(exc), Gtk.MessageType.ERROR)
            return False
        info = "loginMode=%s (Plasma default) restored. Double starts can occur again." % (
            plasma_session.DEFAULT_MODE)
        if backup:
            info += "\nBackup of the previous configuration:\n" + backup
        parent.show_message("Session restore turned back on", info)
        if hasattr(parent, "status_label"):
            parent.status_label.set_text("Session restore turned back on (Plasma default).")
        return True

    if plasma_session.is_session_restore_active(cfg):
        try:
            plasma_session.write_choice(cfg, "keep")
        except (OSError, config.ConfigError):
            pass
    if hasattr(parent, "status_label"):
        parent.status_label.set_text("Session restore left unchanged.")
    return False


def _first_run_session_restore(window, root_mode):
    if not root_mode and plasma_session.should_auto_prompt(window.cfg):
        try:
            prompt_session_restore(window, window.cfg)
        except Exception as exc:  # noqa: BLE001 - never break GUI startup
            if window.cfg.debug:
                raise
            window.show_message(
                "Session restore check failed", str(exc), Gtk.MessageType.WARNING)
    return False


class AutostartWindow(Gtk.Window):
    def __init__(self, root_mode=False):
        Gtk.Window.__init__(self, title="Autostart Manager")
        self.cfg = config.Config()
        self.root_mode = root_mode or self.cfg.is_root
        self.entries = []
        self.set_default_size(940, 560)
        self.connect("destroy", Gtk.main_quit)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(outer)

        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        header.set_border_width(14)
        title = Gtk.Label(xalign=0)
        title.set_markup("<span size='x-large' weight='bold'>Autostart Manager</span>")
        mode_line = "system view (administrator) - all mechanisms" if self.root_mode else \
            "user view - your own login autostart (no admin password needed)"
        subtitle = Gtk.Label(xalign=0, label=config.APP_TAGLINE + "  |  " + mode_line)
        header.pack_start(title, False, False, 0)
        header.pack_start(subtitle, False, False, 0)
        outer.pack_start(header, False, False, 0)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for label, callback in (
            ("Add", self.on_add),
            ("Edit", self.on_edit),
            ("Enable", self.on_enable),
            ("Disable", self.on_disable),
            ("Remove", self.on_remove),
            ("Details", self.on_details),
            ("Refresh", self.refresh),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", callback)
            toolbar.pack_start(button, False, False, 0)
        if plasma_session.session_restore_relevant(self.cfg):
            session_button = Gtk.Button(label="Session restore")
            session_button.set_tooltip_text(
                "KDE Plasma session restore (\"Sitzungswiederherstellung\"): "
                "recommendation and switch against double starts."
            )
            session_button.connect("clicked", self.on_session_restore)
            toolbar.pack_start(session_button, False, False, 0)
        if not self.root_mode:
            system_button = Gtk.Button(label="System view (admin)")
            system_button.set_tooltip_text(
                "Elevate the window through pkexec to manage the whole "
                "machine (system services, rc.local, init.d).")
            system_button.connect("clicked", self.on_system_view)
            toolbar.pack_end(system_button, False, False, 0)
        outer.pack_start(toolbar, False, False, 4)

        self.store = Gtk.ListStore(str, str, str, str, str, str, bool)
        self.tree = Gtk.TreeView(model=self.store)
        for index, title_text in enumerate(("Name", "Mechanism", "State", "Health", "Command")):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(title_text, renderer, text=index)
            column.set_resizable(True)
            if index == 4:
                column.set_min_width(260)
            self.tree.append_column(column)
        self.tree.connect("row-activated", lambda *_: self.on_details(None))
        scroller = Gtk.ScrolledWindow()
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)
        scroller.add(self.tree)
        # Search bar above the entry list: filters by name or command.
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Search autostart entries...")
        self.search.set_margin_start(8)
        self.search.set_margin_end(8)
        self.search.connect("search-changed", self.on_search)
        outer.pack_start(self.search, False, False, 4)
        outer.pack_start(scroller, True, True, 0)

        self.status_label = Gtk.Label(xalign=0)
        self.status_label.set_margin_start(8)
        self.status_label.set_margin_top(4)
        self.status_label.set_margin_bottom(4)
        outer.pack_start(self.status_label, False, False, 0)

        footer = Gtk.Label(xalign=0.5, label=config.BRANDING)
        footer.set_margin_bottom(6)
        outer.pack_start(footer, False, False, 0)

        self.refresh()

    # ------------------------------------------------------------- listing
    def refresh(self, *_args):
        self.entries = backends.scan_all(self.cfg, include_external=True)
        backends.check_entries(self.cfg, self.entries)
        self.refill()

    def on_search(self, *_args):
        self.refill()

    def refill(self):
        """(Re)fills the list honouring the current search text."""
        needle = self.search.get_text().strip().lower()
        self.store.clear()
        for entry in self.entries:
            if needle and needle not in entry.name.lower() \
                    and needle not in entry.command.lower() \
                    and needle not in entry.label.lower():
                continue
            self.store.append([
                entry.name,
                entry.label,
                entry.state,
                entry.health()[1],
                entry.command,
                entry.id,
                entry.external,
            ])
        shown = len(self.store)
        managed = sum(1 for e in self.entries if e.managed)
        external = len(self.entries) - managed
        extra = "" if shown == len(self.entries) else " (filtered from %d)" % len(self.entries)
        self.status_label.set_text(
            "%d entr%s shown (%d managed, %d external)%s. Double-click a row for details."
            % (shown, "y" if shown == 1 else "ies", managed, external, extra))

    def selected_entry(self):
        model_, tree_iter = self.tree.get_selection().get_selected()
        if tree_iter is None:
            return None
        entry_id = model_[tree_iter][5]
        for entry in self.entries:
            if entry.id == entry_id:
                return entry
        return None

    def _need_selection(self):
        entry = self.selected_entry()
        if entry is None:
            self.show_message("Please select an entry first.")
        return entry

    def show_message(self, text, secondary="", kind=Gtk.MessageType.INFO):
        dialog = Gtk.MessageDialog(
            transient_for=self, flags=0, message_type=kind,
            buttons=Gtk.ButtonsType.OK, text=text,
        )
        if secondary:
            dialog.format_secondary_text(secondary)
        dialog.run()
        dialog.destroy()

    # ------------------------------------------------------------- actions
    def on_add(self, *_args):
        dialog = AddDialog(self, self.cfg, self.root_mode)
        response = dialog.run()
        result = dialog.result if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not result:
            return
        # Double-start protection: warn when the SAME program already
        # has an enabled autostart entry (e.g. the app's own one).
        new_identity = model.command_identity(
            " ".join(shlex.quote(str(part)) for part in result["argv"]))
        if new_identity:
            duplicates = [
                entry for entry in self.entries
                if entry.enabled and model.command_identity(entry.command) == new_identity
            ]
            if duplicates:
                listing = "\n".join(
                    "- '%s' (%s)" % (e.name, "external" if e.external else e.backend)
                    for e in duplicates)
                confirm = Gtk.MessageDialog(
                    transient_for=self, flags=0, message_type=Gtk.MessageType.WARNING,
                    buttons=Gtk.ButtonsType.OK_CANCEL,
                    text="This program already starts automatically:",
                )
                confirm.format_secondary_text(
                    "%s\n\nAdding it again may start it twice on every "
                    "boot/login. Add it anyway?" % listing)
                answer = confirm.run()
                confirm.destroy()
                if answer != Gtk.ResponseType.OK:
                    return
        original_user = self.cfg.target_user
        retargeted = False
        if result["run_user"] and result["run_user"] != self.cfg.target_user:
            if not self.cfg.is_root:
                self.show_message(
                    "Only the elevated (system) window can create entries for another user.",
                    kind=Gtk.MessageType.ERROR)
                return
            self.cfg.retarget(result["run_user"])
            retargeted = True
        try:
            self._create_entry(result)
        finally:
            if retargeted:
                self.cfg.retarget(original_user)
        self.refresh()

    def _create_entry(self, result):
        """Creates an entry from an AddDialog result (shared by Add and
        Edit). Shows success/error messages; returns True on success."""
        try:
            spec = backends.AddSpec(
                result["name"], result["argv"], result["workdir"], mode=result["mode"])
            try:
                if result["mechanism"] == "xdg":
                    marker, _slug = backends.add_xdg(self.cfg, spec, None)
                elif result["mechanism"] in ("systemd-system", "systemd-user"):
                    marker, _unit = backends.add_systemd(
                        self.cfg,
                        "system" if result["mechanism"] == "systemd-system" else "user",
                        spec, None)
                elif result["mechanism"] == "cron":
                    created = backends.add_cron(self.cfg, spec, None)
                    marker = created.line_key if created else None
                elif result["mechanism"] == "rclocal":
                    marker = backends.add_rclocal(self.cfg, spec, None)
                else:
                    marker, _slug = backends.add_initd(self.cfg, spec, None)
                self.show_message(
                    "Entry added",
                    "'%s' was created (%s)." % (result["name"], result["mechanism"]))
                return True
            except (backends.BackendError, OSError) as exc:
                self.show_message("Could not add the entry", str(exc), Gtk.MessageType.ERROR)
        except (backends.BackendError, OSError) as exc:
            self.show_message("Could not add the entry", str(exc), Gtk.MessageType.ERROR)
        return False

    def on_edit(self, *_args):
        """Edits an existing entry (new, 1.6.0): prefilled add form,
        then remove + recreate - so the mechanism and the start mode can
        change too. A previously disabled entry stays disabled."""
        entry = self._need_selection()
        if not entry:
            return
        if entry.external:
            self.show_message(
                "Only entries of the Autostart Manager can be edited.",
                "External entries (created by other programs) can be enabled, "
                "disabled or removed, but not rewritten here.",
                Gtk.MessageType.INFO)
            return
        old_mode = getattr(entry, "mode", "normal")
        if old_mode not in ("normal", "minimized", "headless"):
            old_mode = "normal"
        dialog = AddDialog(self, self.cfg, self.root_mode, edit_entry=entry)
        response = dialog.run()
        result = dialog.result if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not result:
            return
        new_command = " ".join(str(part) for part in result["argv"])
        if (result["name"] == entry.name and result["mechanism"] == entry.backend
                and result["mode"] == old_mode
                and new_command.strip() == (entry.command or "").strip()):
            self.show_message(
                "Nothing changed",
                "The entry is exactly the same as before - nothing was rewritten.",
                Gtk.MessageType.INFO)
            return
        was_enabled = entry.enabled
        original_user = self.cfg.target_user
        retargeted = False
        if result["run_user"] and result["run_user"] != self.cfg.target_user:
            if not self.cfg.is_root:
                self.show_message(
                    "Only the elevated (system) window can move an entry to another user.",
                    kind=Gtk.MessageType.ERROR)
                return
            self.cfg.retarget(result["run_user"])
            retargeted = True
        try:
            removed = True
            try:
                if entry.backend == "xdg":
                    backends.remove_xdg(self.cfg, entry, None)
                elif entry.backend in ("systemd-system", "systemd-user"):
                    backends.remove_systemd(self.cfg, entry, None)
                elif entry.backend == "cron":
                    backends.remove_cron(self.cfg, entry, None)
                elif entry.backend == "rclocal":
                    backends.remove_rclocal(self.cfg, entry, None)
                else:
                    backends.remove_initd(self.cfg, entry, None)
            except (backends.BackendError, OSError) as exc:
                removed = False
                self.show_message("Could not remove the old entry",
                                  "%s\nThe entry was not changed." % exc,
                                  Gtk.MessageType.ERROR)
            if not removed:
                return
            if not self._create_entry(result):
                return
            self.show_message(
                "Entry updated",
                "'%s' was rewritten (%s)." % (result["name"], result["mechanism"]))
        finally:
            if retargeted:
                self.cfg.retarget(original_user)
        if not was_enabled:
            # keep a previously disabled entry disabled after the rewrite
            self.refresh()
            for fresh in self.entries:
                fresh_mode = getattr(fresh, "mode", "normal")
                if (fresh.backend == result["mechanism"]
                        and fresh.name == result["name"]
                        and (fresh.command or "").strip() == new_command.strip()
                        and fresh.enabled):
                    self._set_enabled(fresh, False)
                    break
        self.refresh()

    def _set_enabled(self, entry, enabled):
        try:
            if entry.backend == "xdg":
                backends.enable_xdg(self.cfg, entry, enabled, None)
            elif entry.backend in ("systemd-system", "systemd-user"):
                backends.enable_systemd(self.cfg, entry, enabled, None)
            elif entry.backend == "cron":
                backends.enable_cron(self.cfg, entry, enabled, None)
            elif entry.backend == "rclocal":
                backends.enable_rclocal(self.cfg, entry, enabled, None)
            elif entry.backend == "initd":
                backends.enable_initd(self.cfg, entry, enabled, None)
        except (backends.BackendError, OSError) as exc:
            self.show_message("Could not change the entry", str(exc), Gtk.MessageType.ERROR)
        self.refresh()

    def on_enable(self, *_args):
        entry = self._need_selection()
        if entry:
            self._set_enabled(entry, True)

    def on_disable(self, *_args):
        entry = self._need_selection()
        if entry:
            self._set_enabled(entry, False)

    def on_remove(self, *_args):
        entry = self._need_selection()
        if not entry:
            return
        if not self.root_mode and entry.backend in ("systemd-system", "rclocal", "initd"):
            self.show_message(
                "This is a system entry",
                "Open the system view (admin) to change system entries.",
                Gtk.MessageType.WARNING)
            return
        secondary = entry.path if entry.path != "crontab" else "user crontab"
        if entry.external:
            secondary = (
                "This entry was NOT created by Autostart Manager - it is never "
                "deleted: the XDG file is renamed with a '.disabled-by' suffix, "
                "cron/rc.local lines are commented, systemd units are disabled.\n\n"
                + secondary)
        dialog = Gtk.MessageDialog(
            transient_for=self, flags=0, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO, text="Remove '%s' from the autostart?" % entry.name)
        dialog.format_secondary_text(secondary)
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.YES:
            return
        try:
            if entry.backend == "xdg":
                backends.remove_xdg(self.cfg, entry, None)
            elif entry.backend in ("systemd-system", "systemd-user"):
                backends.remove_systemd(self.cfg, entry, None)
            elif entry.backend == "cron":
                backends.remove_cron(self.cfg, entry, None)
            elif entry.backend == "rclocal":
                backends.remove_rclocal(self.cfg, entry, None)
            elif entry.backend == "initd":
                backends.remove_initd(self.cfg, entry, None)
        except (backends.BackendError, OSError) as exc:
            self.show_message("Could not remove the entry", str(exc), Gtk.MessageType.ERROR)
        self.refresh()

    def on_details(self, *_args):
        entry = self._need_selection()
        if not entry:
            return
        lines = [
            "Name:      %s" % entry.name,
            "Mechanism: %s" % entry.label,
            "State:     %s" % entry.state,
            "Health:    %s" % entry.health()[1],
            "Command:   %s" % (entry.command or "(not detected)"),
            "File:      %s" % (entry.path if entry.path != "crontab" else "user crontab"),
            "Origin:    %s" % ("managed by Autostart Manager" if entry.managed else "external"),
        ]
        if entry.user:
            lines.append("User:      %s" % entry.user)
        for note in entry.notes:
            lines.append("Note:      %s" % note)
        for issue in entry.issues:
            lines.append("Issue:     [%s] %s" % (issue.severity, issue.message))
            if issue.hint:
                lines.append("Hint:      %s" % issue.hint)
        self.show_message("Entry %s" % entry.id, "\n".join(lines))

    def on_session_restore(self, *_args):
        prompt_session_restore(self, self.cfg)

    def on_system_view(self, _button):
        code = _relaunch_as_root()
        if code is None:
            self.show_message(
                "The system view needs pkexec",
                "Install policykit-1 (Debian/Ubuntu), polkit (Fedora/Arch) - or run "
                "'sudo autostart --gui' in a terminal.",
                Gtk.MessageType.WARNING)
            return
        Gtk.main_quit()


def _relaunch_as_root():
    """Elevate the GUI through pkexec, handing the display over.

    pkexec resets the environment, so the display variables of the
    calling desktop session are passed explicitly (same pattern as the
    DriveMounter GUI). Returns the exit code, or None when a relaunch
    is not possible.
    """
    if shutil.which("pkexec") is None or not sys.argv or not sys.argv[0]:
        return None
    program = os.path.abspath(sys.argv[0])
    if not os.path.isfile(program) or not os.access(program, os.X_OK):
        return None
    if not any(os.environ.get(var) for var in ("DISPLAY", "WAYLAND_DISPLAY")):
        return None
    command = ["pkexec", "env"]
    for var in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XAUTHORITY", "XDG_SESSION_TYPE"):
        value = os.environ.get(var, "")
        if value:
            command.append("%s=%s" % (var, value))
    command.extend([program, "--gui", "--root"])
    try:
        return subprocess.call(command)
    except OSError:
        return None


def _apply_pkexec_user():
    """Under pkexec root has no desktop session - map PKEXEC_UID/SUDO_USER
    back to the desktop account so the list keeps showing THEIR login
    entries next to the system entries."""
    if os.geteuid() != 0:
        return
    hint = os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_USER")
    if not hint:
        return
    name = hint
    if hint.isdigit():
        try:
            name = pwd.getpwuid(int(hint)).pw_name
        except (KeyError, ValueError):
            return
    if name and name != "root":
        os.environ.setdefault("AUTOSTART_SUDO_USER", name)
        os.environ.setdefault("AUTOSTART_INVOKING_USER", name)


def main(root_mode=False):
    _apply_pkexec_user()
    _apply_system_theme()
    try:
        window = AutostartWindow(root_mode=root_mode)
        window.show_all()
        GLib.idle_add(_first_run_session_restore, window, root_mode)
        Gtk.main()
    except Exception as exc:  # noqa: BLE001 - Gtk aborts on display errors
        print("The GTK window could not be opened: %s" % exc)
        print("Start the Autostart Manager from the application launcher, or hand the")
        print("display over, e.g.:  pkexec env DISPLAY=$DISPLAY autostart --gui")
        return 1
    return 0
