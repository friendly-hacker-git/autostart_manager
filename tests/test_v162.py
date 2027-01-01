#!/usr/bin/env python3
# Made with Open Code (AI) for the world
"""Tests for 1.6.2: RustDesk starts WITHOUT --tray in minimized mode.

RustDesk's --tray flag only shows the tray icon (companion to an already
running server daemon) and never starts the connection server. Passing
--tray made autostarted RustDesk unreachable for remote connections until
the user clicked "Open". The window enforcer minimizes the window instead.

Run with:
    python3 -m unittest discover -s tests -v
"""

import importlib.machinery
import importlib.util
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from autostart_manager.config import APP_VERSION  # noqa: E402

LAUNCH_PATH = os.path.join(ROOT, "autostart_manager", "launch")


def load_launch_module():
    loader = importlib.machinery.SourceFileLoader("am_launch_v162_test", LAUNCH_PATH)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class RustDeskMinimizedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.launch = load_launch_module()

    def test_version(self):
        self.assertEqual(APP_VERSION, "1.6.2")

    def test_rustdesk_not_mapped_to_tray(self):
        self.assertNotIn("rustdesk", self.launch.KNOWN_HIDDEN_FLAGS)
        self.assertNotIn("com.rustdesk.rustdesk", self.launch.KNOWN_HIDDEN_FLAGS)
        self.assertIsNone(self.launch._native_hidden_flag(["rustdesk"]))
        self.assertIsNone(self.launch._native_hidden_flag(
            ["/usr/bin/rustdesk", "%u"]))
        self.assertIsNone(self.launch._native_hidden_flag(
            ["/usr/bin/flatpak", "run", "com.rustdesk.RustDesk"]))

    def test_minimized_rustdesk_argv_unchanged(self):
        argv = ["/usr/bin/flatpak", "run", "com.rustdesk.RustDesk"]
        self.assertEqual(self.launch._argv_with_native_flag(argv), argv)
        plain = ["rustdesk"]
        self.assertEqual(self.launch._argv_with_native_flag(plain), plain)

    def test_explicit_user_tray_flag_not_duplicated(self):
        argv = ["rustdesk", "--tray"]
        self.assertEqual(self.launch._argv_with_native_flag(argv), argv)

    def test_other_start_hidden_flags_still_work(self):
        self.assertEqual(
            self.launch._native_hidden_flag(["signal-desktop"]), "--start-in-tray")
        self.assertEqual(
            self.launch._native_hidden_flag(["telegram-desktop"]), "-startintray")
        self.assertEqual(
            self.launch._native_hidden_flag(["nextcloud"]), "--background")
        self.assertEqual(
            self.launch._argv_with_native_flag(
                ["/usr/bin/flatpak", "run", "org.telegram.desktop"]),
            ["/usr/bin/flatpak", "run", "org.telegram.desktop", "-startintray"])

    def test_rustdesk_window_class_keys_still_matched(self):
        keys = self.launch._class_keys(
            ["/usr/bin/flatpak", "run", "com.rustdesk.RustDesk"])
        self.assertIn("com.rustdesk.rustdesk", keys)
        self.assertIn("rustdesk", keys)

    def test_kwin_enforcer_keeps_minimizing_for_full_watch(self):
        source = self.launch._kwin_script_source({101}, {"rustdesk"})
        self.assertIn("new QTimer()", source)
        self.assertIn("timer.start()", source)
        self.assertIn("windowAdded", source)
        self.assertIn("if (!e.win.minimized) { e.win.minimized = true; }", source)
        # no early give-up after 2s of stability (session restore / late
        # activation during the watch minute must be countered too)
        self.assertNotIn("e.stable", source)
        self.assertNotIn("if (e.done)", source)
        self.assertIn("tracked.splice(i, 1)", source)

    def test_dolphin_class_keys_cover_plasma_class(self):
        keys = self.launch._class_keys(["/usr/bin/dolphin"])
        self.assertIn("dolphin", keys)
        source = self.launch._kwin_script_source({42}, keys)
        self.assertIn("endsWithDot(rc, k)", source)

    def test_mode_minimized_watches_until_deadline_and_unloads(self):
        from unittest import mock
        clock = [1000.0]

        class FakeChild(object):
            pid = 4242

            def poll(self):
                return None

            def returncode(self):
                return None

        fake_enforcer = mock.Mock()
        fake_enforcer.start.return_value = True
        fake_enforcer.unusable_reason = None

        def fake_sleep(seconds):
            clock[0] += seconds

        with mock.patch.object(self.launch.subprocess, "Popen",
                               return_value=FakeChild()) as popen, \
                mock.patch.object(self.launch, "KWinEnforcer",
                                  return_value=fake_enforcer), \
                mock.patch.object(self.launch.time, "time",
                                  side_effect=lambda: clock[0]), \
                mock.patch.object(self.launch.time, "sleep",
                                  side_effect=fake_sleep):
            with self.assertRaises(SystemExit) as ctx:
                self.launch.mode_minimized(["/usr/bin/dolphin"])
        self.assertEqual(ctx.exception.code, 0)
        popen.assert_called_once_with(["/usr/bin/dolphin"])
        self.assertEqual(fake_enforcer.start.call_count, 1)
        self.assertGreaterEqual(fake_enforcer.update.call_count, 1)
        self.assertGreaterEqual(
            fake_enforcer.update.call_args_list[-1][0][0], {4242})
        fake_enforcer.stop.assert_called_once_with()
        self.assertGreaterEqual(clock[0] - 1000.0,
                               self.launch.WATCH_SECONDS_MINIMIZED)

    def test_descendant_pids_finds_grandchildren(self):
        import signal
        import subprocess
        import time
        proc = subprocess.Popen(
            ["sh", "-c", 'sh -c "sleep 30 & sleep 30" & sleep 30'],
            start_new_session=True)
        try:
            time.sleep(0.5)
            group = set()
            for name in os.listdir("/proc"):
                if not name.isdigit():
                    continue
                try:
                    if os.getpgid(int(name)) == proc.pid:
                        group.add(int(name))
                except OSError:
                    continue
            self.assertGreaterEqual(len(group), 4)
            pids = self.launch._descendant_pids(proc.pid)
            self.assertTrue(group.issubset(pids),
                            "missing: %r" % (sorted(group - pids)))
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
