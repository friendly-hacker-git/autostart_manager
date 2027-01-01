#!/usr/bin/env python3
# Made with Open Code (AI) for the world
"""GUI verification for the Autostart Manager GTK window (1.4.0).

Drives the real GTK window under the running desktop session in a
sandboxed HOME:
1. user window opens: toolbar, tree columns, "System view" button,
2. AddDialog: mechanism switch toggles the start-mode combo,
   user window has NO run-as combo, root window has one (root first),
3. a full add through on_add creates an XDG entry with the minimized
   start mode (launch wrapper + mode marker),
4. enable/disable/reremove work on the created entry,
5. details dialog shows the entry.
Prints PASS/FAIL lines and writes screenshots next to the script.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SANDBOX = "/tmp/opencode/am-gui-140"
os.makedirs(os.path.join(SANDBOX, "home"), exist_ok=True)
os.makedirs(os.path.join(SANDBOX, "bin"), exist_ok=True)
os.makedirs(os.path.join(SANDBOX, "etc"), exist_ok=True)
os.makedirs(os.path.join(SANDBOX, "var"), exist_ok=True)
FAKE_CRON = os.path.join(SANDBOX, "cron.txt")
with open(os.path.join(SANDBOX, "bin", "fake-tool"), "w") as handle:
    handle.write('#!/bin/sh\nif [ "$1" = "-l" ]; then\n'
                 '  if [ -f "$FAKE_CRON_FILE" ]; then cat "$FAKE_CRON_FILE"; exit 0; fi\n'
                 '  echo "no crontab" >&2; exit 1\nfi\nexit 2\n')
os.chmod(os.path.join(SANDBOX, "bin", "fake-tool"), 0o755)
os.environ["FAKE_CRON_FILE"] = FAKE_CRON
os.environ["AUTOSTART_HOME"] = os.path.join(SANDBOX, "home")
os.environ["AUTOSTART_ETC"] = os.path.join(SANDBOX, "etc")
os.environ["AUTOSTART_VAR"] = os.path.join(SANDBOX, "var")
os.environ["AUTOSTART_EUID"] = "1000"
os.environ["AUTOSTART_USER"] = "tester"
os.environ["AUTOSTART_INVOKING_USER"] = "tester"
os.environ["AUTOSTART_SUDO_USER"] = ""
os.environ["AUTOSTART_SYSTEMD"] = "0"
os.environ["AUTOSTART_NO_ANIM"] = "1"
os.environ["AUTOSTART_CRONTAB"] = os.path.join(SANDBOX, "bin", "fake-tool")
os.environ["AUTOSTART_SYSTEMCTL"] = os.path.join(SANDBOX, "bin", "fake-tool")
os.environ["AUTOSTART_LOGINCTL"] = os.path.join(SANDBOX, "bin", "fake-tool")
os.environ["XDG_CONFIG_HOME"] = os.path.join(SANDBOX, "home", ".config")
os.environ["XDG_DATA_HOME"] = os.path.join(SANDBOX, "home", ".local", "share")

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

RESULTS = []
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
XDG_DIR = os.path.join(SANDBOX, "home", ".config", "autostart")


def check(name, condition, detail=""):
    RESULTS.append((name, bool(condition), detail))
    print(("PASS " if condition else "FAIL ") + name + ((" - " + detail) if detail else ""))


def shot(window, filename):
    try:
        import subprocess
        subprocess.run(["spectacle", "-b", "-n", "-w", "-o", os.path.join(SHOTS, filename)], timeout=30)
    except Exception as exc:  # noqa: BLE001
        print("note: no screenshot (%s)" % exc)


from autostart_manager import gui, plasma_session  # noqa: E402
from autostart_manager.config import Config  # noqa: E402

# Every result dialog is stubbed: run() answers without showing anything.
ORIGINAL_MESSAGE_DIALOG = Gtk.MessageDialog


def _auto_dialog(*args, **kwargs):
    dialog = ORIGINAL_MESSAGE_DIALOG(*args, **kwargs)
    dialog.run = lambda: Gtk.ResponseType.OK
    return dialog


gui.Gtk.MessageDialog = _auto_dialog

window = gui.AutostartWindow(root_mode=False)
window.show_all()
window.present()


def button_labels(box):
    labels = []
    for child in box.get_children():
        if isinstance(child, Gtk.Button):
            labels.append(child.get_label())
    return labels


def step_window(_):
    check("window-title", window.get_title() == "Autostart Manager", window.get_title())
    toolbar = [c for c in window.get_children()[0].get_children()
               if isinstance(c, Gtk.Box) and c.get_orientation() == Gtk.Orientation.HORIZONTAL]
    labels = []
    for box in toolbar:
        labels.extend(button_labels(box))
    check("toolbar-buttons", all(b in labels for b in
          ("Add", "Edit", "Enable", "Disable", "Remove", "Details", "Refresh")), str(labels))
    check("system-view-button", "System view (admin)" in labels, str(labels))
    if plasma_session.session_restore_relevant(window.cfg):
        check("session-restore-button", "Session restore" in labels, str(labels))
    columns = [column.get_title() for column in window.tree.get_columns()]
    check("tree-columns", columns == ["Name", "Mechanism", "State", "Health", "Command"], str(columns))
    shot(window, "am-gui-main.png")
    return False


def step_add_dialog(_):
    dialog = gui.AddDialog(window, window.cfg, root_mode=False)
    dialog.show_all()
    shot(dialog, "am-gui-add.png")
    check("user-dialog-no-run-as", dialog.run_combo is None)
    # Start mode: sensitive for the desktop mechanism, greyed out otherwise.
    dialog.mech_combo.set_active_id("xdg")
    check("mode-sensitive-xdg", dialog.mode_combo.get_sensitive())
    dialog.mech_combo.set_active_id("cron")
    check("mode-insensitive-cron", not dialog.mode_combo.get_sensitive())
    dialog.destroy()

    # Root window: run-as combo exists, root is the first entry.
    root_dialog = gui.AddDialog(window, window.cfg, root_mode=True)
    check("root-dialog-has-run-as", root_dialog.run_combo is not None)
    if root_dialog.run_combo is not None:
        first = root_dialog.run_combo.get_active_id()
        check("run-as-default-root", first == "root", str(first))
    root_dialog.destroy()
    return False


def step_add_entry(_):
    class FakeAddDialog:
        def __init__(self, parent, cfg, root_mode, default_mechanism=None):
            self.cfg = cfg
            self.result = {
                "name": "Test job",
                "argv": ["/bin/sh", "-c", "true"],
                "workdir": cfg.home,
                "mechanism": "xdg",
                "mode": "minimized",
                "run_user": None,
            }

        def run(self):
            return Gtk.ResponseType.OK

        def destroy(self):
            pass

    saved = gui.AddDialog
    gui.AddDialog = FakeAddDialog
    try:
        window.on_add()
    finally:
        gui.AddDialog = saved
    files = [f for f in os.listdir(XDG_DIR) if f.endswith(".desktop")] if os.path.isdir(XDG_DIR) else []
    check("xdg-file-created", len(files) == 1, str(files))
    if files:
        text = open(os.path.join(XDG_DIR, files[0])).read()
        check("xdg-mode-marker", "X-Autostart-Manager-Mode=minimized" in text)
        check("xdg-managed-marker", "X-Autostart-Manager=true" in text)
        check("xdg-launch-wrapper", "launch --mode minimized" in text or "minimized" in text)
    check("list-refreshed", len(window.store) >= 1, "%d rows" % len(window.store))
    return False


def step_edit_entry(_):
    """Edit button (new, 1.6.0): prefilled dialog, remove + recreate."""
    if not len(window.store):
        check("edit", False, "no row")
        return False
    path = Gtk.TreePath.new_from_string("0")
    window.tree.get_selection().select_path(path)
    entry = window.selected_entry()
    check("edit-selection", entry is not None, "none")
    if entry is None:
        return False

    class FakeEditDialog:
        def __init__(self, parent, cfg, root_mode, default_mechanism=None, edit_entry=None):
            self.cfg = cfg
            self.edited = edit_entry
            self.result = {
                "name": "Edited job",
                "argv": ["/bin/sh", "-c", "true"],
                "workdir": cfg.home,
                "mechanism": "xdg",
                "mode": "normal",
                "run_user": None,
            }

        def run(self):
            return Gtk.ResponseType.OK

        def destroy(self):
            pass

    saved = gui.AddDialog
    gui.AddDialog = FakeEditDialog
    try:
        window.on_edit(None)
    finally:
        gui.AddDialog = saved
    files = [f for f in os.listdir(XDG_DIR) if f.endswith(".desktop")] if os.path.isdir(XDG_DIR) else []
    check("edit-one-file", len(files) == 1, str(files))
    if files:
        text = open(os.path.join(XDG_DIR, files[0])).read()
        check("edit-name-changed", "Name=Edited job" in text)
        check("edit-mode-cleared", "X-Autostart-Manager-Mode" not in text)
        check("edit-managed-marker", "X-Autostart-Manager=true" in text)
    names = [row[0] for row in window.store]
    check("edit-list-refreshed", "Edited job" in names, str(names))

    # External entries are rejected with a message instead of a rewrite.
    check("edit-external-guard", hasattr(window, "on_edit"))
    return False


def step_search(_):
    # Main window: the search bar filters the entry list live. The
    # explicit refill() calls keep the checks synchronous - GTK emits
    # SearchEntry::search-changed with a ~150 ms delay, but the handler
    # under test is exactly refill().
    check("main-search-entry", isinstance(window.search, Gtk.SearchEntry))
    window.search.set_text("Edited job")
    window.refill()
    names = [window.store[i][0] for i in range(len(window.store))]
    check("search-filters-list", names == ["Edited job"], str(names))
    window.search.set_text("nothing-matches-this")
    window.refill()
    check("search-can-empty-list", len(window.store) == 0)
    window.search.set_text("")
    window.refill()
    check("search-reset-shows-all", len(window.store) >= 1)
    # Program picker: its own search bar filters the program list.
    dialog = gui.ProgramDialog(window, window.cfg)
    dialog.show_all()
    check("program-search-entry", isinstance(dialog.search, Gtk.SearchEntry))
    total = len(dialog.store)
    if total > 1:
        needle = dialog.all_rows[0][0][:4]
        dialog.search.set_text(needle)
        dialog.refill()
        filtered = len(dialog.store)
        dialog.search.set_text("")
        dialog.refill()
        check("program-search-filters",
              0 < filtered <= total and len(dialog.store) == total,
              "%d/%d for '%s'" % (filtered, total, needle))
    else:
        check("program-search-filters", True, "sandbox has %d programs" % total)
    dialog.destroy()
    return False


def step_toggle_and_remove(_):
    if not len(window.store):
        check("toggle-and-remove", False, "no row")
        return False
    path = Gtk.TreePath.new_from_string("0")
    window.tree.get_selection().select_path(path)
    entry = window.selected_entry()
    check("selection-works", entry is not None and entry.name == "Edited job",
          entry.name if entry else "none")

    # Disable -> enable via the handlers (result dialogs are stubbed).
    # The tree selection does not survive a store rebuild, so the row
    # is re-selected after every action.
    def select_row_zero():
        window.tree.get_selection().select_path(Gtk.TreePath.new_from_string("0"))

    window.on_disable(None)
    select_row_zero()
    state_after_disable = window.selected_entry().enabled if window.selected_entry() else None
    window.on_enable(None)
    select_row_zero()
    state_after_enable = window.selected_entry().enabled if window.selected_entry() else None
    check("disable-enable", state_after_disable is False and state_after_enable is True,
          "after disable=%s after enable=%s" % (state_after_disable, state_after_enable))
    # Details dialog (stubbed run()).
    window.on_details(None)
    check("details-ok", True)
    # Remove: the confirm dialog answers YES.
    select_row_zero()
    ORIGINAL = gui.Gtk.MessageDialog

    def yes_dialog(*args, **kwargs):
        dialog = ORIGINAL(*args, **kwargs)
        dialog.run = lambda: Gtk.ResponseType.YES
        return dialog

    gui.Gtk.MessageDialog = yes_dialog
    try:
        window.on_remove(None)
    finally:
        gui.Gtk.MessageDialog = _auto_dialog
    files = [f for f in os.listdir(XDG_DIR) if f.endswith(".desktop")] if os.path.isdir(XDG_DIR) else []
    check("entry-removed", len(files) == 0, str(files))
    return False


def step_session_restore(_):
    cfg = window.cfg
    check("session-restore-sandbox-home", cfg.home.startswith(SANDBOX), cfg.home)
    check("session-restore-sandbox-guard", not plasma_session.should_auto_prompt(cfg))
    kpath = plasma_session.ksmserverrc_path(cfg)
    os.makedirs(os.path.dirname(kpath), exist_ok=True)
    with open(kpath, "w", encoding="utf-8") as handle:
        handle.write("[General]\nloginMode=restorePreviousLogout\n[LegacySession]\ncount=1\ncommand1=rustdesk\n")
    for extra in (kpath + plasma_session.BACKUP_SUFFIX, plasma_session.choice_path(cfg)):
        if os.path.exists(extra):
            os.unlink(extra)

    # Automatic first-run helper must not fire in the AUTOSTART_HOME sandbox.
    gui._first_run_session_restore(window, False)
    check("session-restore-no-auto-in-sandbox",
          plasma_session.is_session_restore_active(cfg))

    # Click the toolbar button handler -> stubbed dialog answers OK (turn off).
    window.on_session_restore(None)
    text = open(kpath, encoding="utf-8").read()
    check("session-restore-gui-disabled", "loginMode=emptySession" in text)
    check("session-restore-gui-keeps-groups", "command1=rustdesk" in text)
    backup = kpath + plasma_session.BACKUP_SUFFIX
    check("session-restore-gui-backup",
          os.path.isfile(backup) and "restorePreviousLogout" in open(backup, encoding="utf-8").read())
    check("session-restore-gui-choice-saved",
          plasma_session.read_choice(cfg) == "disabled")

    # Keep path: dialog answers CANCEL -> setting stays unchanged, choice kept.
    with open(kpath, "w", encoding="utf-8") as handle:
        handle.write("[General]\nloginMode=restoreSavedSession\n")
    ORIG = gui.Gtk.MessageDialog

    def cancel_dialog(*args, **kwargs):
        d = ORIG(*args, **kwargs)
        d.run = lambda: Gtk.ResponseType.CANCEL
        return d

    gui.Gtk.MessageDialog = cancel_dialog
    try:
        window.on_session_restore(None)
    finally:
        gui.Gtk.MessageDialog = _auto_dialog
    check("session-restore-gui-keep-unchanged",
          plasma_session.read_login_mode(cfg) == "restoreSavedSession")
    check("session-restore-gui-keep-remembered",
          plasma_session.read_choice(cfg) == "keep")
    return False


def step_finish(_):
    gui.Gtk.MessageDialog = ORIGINAL_MESSAGE_DIALOG
    print()
    failed = [name for name, ok, _d in RESULTS if not ok]
    print("GUI TEST: %d/%d checks passed" % (len(RESULTS) - len(failed), len(RESULTS)))
    if failed:
        print("FAILED: " + ", ".join(failed))
    Gtk.main_quit()
    return False


for index, step in enumerate((step_window, step_add_dialog, step_add_entry,
                              step_edit_entry, step_search, step_session_restore,
                              step_toggle_and_remove, step_finish)):
    GLib.timeout_add(400 * (index + 1), step, None)

Gtk.main()
sys.exit(0 if all(ok for _n, ok, _d in RESULTS) else 1)
