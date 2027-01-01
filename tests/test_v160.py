# Made with Open Code (AI) for the world
"""Tests for 1.6.0: enforced window behaviour (launch helper) + edit.

Run with:
    python3 -m unittest discover -s tests -v
"""

import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from autostart_manager import backends  # noqa: E402
from autostart_manager.app import App  # noqa: E402

from test_core import Base  # noqa: E402

LAUNCH_PATH = os.path.join(ROOT, "autostart_manager", "launch")


def load_launch_module():
    loader = importlib.machinery.SourceFileLoader("am_launch_test", LAUNCH_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class MiniUI(object):
    """Silent UI stub for driving App commands in tests."""

    out_is_tty = False

    def __getattr__(self, name):
        return lambda *a, **k: ""


# ============================================================================
#  edit command (remove + recreate, prefilled defaults)
# ============================================================================
class CmdEditTests(Base):
    def build_app(self):
        return App(self.cfg, MiniUI(), include_external=True, assume_yes=True)

    def add_entry(self, mode="normal", name="Edit Job"):
        path, _slug = backends.add_xdg(
            self.cfg,
            backends.AddSpec(name, [self.script()], self.home, mode=mode))
        entries = backends.scan_all(self.cfg, include_external=True)
        return [item for item in entries if item.path == path][0]

    def only_entry(self, name):
        entries = backends.scan_all(self.cfg, include_external=True)
        matches = [item for item in entries if item.name == name and item.managed]
        self.assertEqual(len(matches), 1)
        return matches[0]

    def test_edit_mode_and_name(self):
        entry = self.add_entry(mode="minimized")
        app = self.build_app()
        rc = app.cmd_edit([entry.id, "--mode", "normal", "--name", "New Name", "--yes"])
        self.assertEqual(rc, 0)
        fresh = self.only_entry("New Name")
        self.assertEqual(fresh.command, entry.command)
        self.assertEqual(getattr(fresh, "mode", "normal"), "normal")
        self.assertFalse(os.path.exists(entry.path))  # old file replaced

    def test_edit_args(self):
        entry = self.add_entry()
        script = self.script()
        app = self.build_app()
        rc = app.cmd_edit([entry.id, "--args", "--alpha --beta", "--yes"])
        self.assertEqual(rc, 0)
        fresh = self.only_entry(entry.name)
        self.assertTrue(fresh.command.startswith(script))
        self.assertIn("--alpha --beta", fresh.command)

    def test_edit_keeps_disabled_state(self):
        entry = self.add_entry(mode="minimized")
        backends.enable_xdg(self.cfg, entry, False)
        app = self.build_app()
        rc = app.cmd_edit([entry.id, "--mode", "normal", "--yes"])
        self.assertEqual(rc, 0)
        fresh = self.only_entry(entry.name)
        self.assertFalse(fresh.enabled)

    def test_edit_rejects_external_entries(self):
        os.makedirs(self.cfg.user_autostart, exist_ok=True)
        path = os.path.join(self.cfg.user_autostart, "external.desktop")
        with open(path, "w") as handle:
            handle.write("[Desktop Entry]\nType=Application\nName=ExtJob\nExec=/bin/true\n")
        entries = backends.scan_all(self.cfg, include_external=True)
        entry = [item for item in entries if item.name == "ExtJob"][0]
        app = self.build_app()
        rc = app.cmd_edit([entry.id, "--name", "Nope", "--yes"])
        self.assertEqual(rc, 1)

    def test_edit_without_changes_is_a_noop(self):
        from autostart_manager.config import read_text
        entry = self.add_entry()
        before = read_text(entry.path)
        app = self.build_app()
        rc = app.cmd_edit([entry.id, "--yes"])
        self.assertEqual(rc, 0)
        self.assertEqual(read_text(entry.path), before)

    def test_edit_rejects_mode_without_xdg(self):
        entry = self.add_entry()
        app = self.build_app()
        rc = app.cmd_edit([entry.id, "--mode", "minimized",
                           "--mechanism", "cron", "--yes"])
        self.assertEqual(rc, 1)


# ============================================================================
#  launch helper: class keys, native flags, KWin script source, enforcer
# ============================================================================
class LaunchHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.launch = load_launch_module()

    def test_class_keys_flatpak(self):
        keys = self.launch._class_keys(["/usr/bin/flatpak", "run", "com.rustdesk.RustDesk"])
        self.assertIn("com.rustdesk.rustdesk", keys)
        self.assertIn("rustdesk", keys)

    def test_class_keys_plain_and_version_stripped(self):
        self.assertIn("dolphin", self.launch._class_keys(["/usr/bin/dolphin"]))
        keys = self.launch._class_keys(["/usr/bin/systemsettings5"])
        self.assertIn("systemsettings5", keys)
        self.assertIn("systemsettings", keys)

    def test_native_flag_appended_and_not_duplicated(self):
        argv = self.launch._argv_with_native_flag(
            ["/usr/bin/flatpak", "run", "org.signal.Signal"])
        self.assertEqual(argv[-1], "--start-in-tray")
        again = self.launch._argv_with_native_flag(argv)
        self.assertEqual(argv.count("--start-in-tray"), 1)
        self.assertEqual(again, argv)

    def test_kwin_script_source(self):
        source = self.launch._kwin_script_source({101, 102}, {"dolphin"})
        self.assertIn("pids = [101, 102]", source)
        self.assertIn('"dolphin"', source)
        self.assertIn("windowAdded", source)
        self.assertIn("clientAdded", source)
        self.assertIn("minimized = true", source)
        self.assertIn("endsWithDot", source)
        # JSON quoting, not shell quoting
        self.assertIn('"dolphin"', source)
        self.assertNotIn("'dolphin'", source)

    def test_enforcer_without_session_bus(self):
        with mock.patch.dict(os.environ, {
            "DBUS_SESSION_BUS_ADDRESS": "",
            "XDG_RUNTIME_DIR": tempfile.mkdtemp(prefix="am-launch-test-"),
        }):
            enforcer = self.launch.KWinEnforcer()
            self.assertFalse(enforcer.start({123}, {"dolphin"}))
            self.assertIn("KWin", enforcer.unusable_reason)

    def test_enforcer_needs_something_to_watch(self):
        enforcer = self.launch.KWinEnforcer()
        self.assertFalse(enforcer.start(set(), set()))
        self.assertEqual(enforcer.unusable_reason, "nothing to watch")

    def test_modes_still_known(self):
        self.assertEqual(self.launch.KNOWN_HIDDEN_FLAGS.get("signal"), "--start-in-tray")
        self.assertNotIn("rustdesk", self.launch.KNOWN_HIDDEN_FLAGS)
        self.assertNotIn("com.rustdesk.rustdesk", self.launch.KNOWN_HIDDEN_FLAGS)


if __name__ == "__main__":
    unittest.main()
