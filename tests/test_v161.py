# Made with Open Code (AI) for the world
"""Tests for 1.6.1: removed external entries are REALLY defused.

User report 2026-12-31 (Ubuntu 26.04, Plasma 6, Wayland):
- "Start minimized still does not work" - cause: the packages shipped
  the launch helper without the executable bit, every XDG entry died
  with "Permission denied" at login (fixed in packaging/build.sh - the
  payload permission is verified by the package build itself).
- "RustDesk started twice again" - cause: removing an EXTERNAL entry
  only renamed the file away. The systemd xdg-autostart-generator and
  Plasma's ksmserver started the renamed file anyway (it ran at every
  login, and KDE's launcher added a second instance). Fixed here: the
  rename now also writes Hidden=true into the backup, and every scan
  defuses leftovers from older versions.

Run with:
    python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from autostart_manager import backends  # noqa: E402
from autostart_manager.config import read_text  # noqa: E402

from test_core import Base  # noqa: E402


EXTERNAL_DESKTOP = """[Desktop Entry]
Type=Application
Name=External Tool
Exec=/usr/bin/some-tool --quiet
"""


class RemoveExternalDefusedTests(Base):
    def _add_external(self):
        self.cfg.ensure_user_dir(self.cfg.user_autostart, 0o755)
        path = os.path.join(self.cfg.user_autostart, "some-tool.desktop")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(EXTERNAL_DESKTOP)
        return path

    def _entry_for(self, path):
        entries = backends.scan_all(self.cfg, include_external=True)
        matches = [item for item in entries if item.path == path]
        self.assertTrue(matches, "external entry not scanned")
        return matches[0]

    def test_remove_external_writes_hidden_true(self):
        path = self._add_external()
        entry = self._entry_for(path)
        self.assertFalse(entry.managed)
        backends.remove_xdg(self.cfg, entry, None)
        backups = [name for name in os.listdir(self.cfg.user_autostart)
                   if ".disabled-by-autostart-manager-" in name]
        self.assertEqual(len(backups), 1, "no backup file after remove")
        text = read_text(os.path.join(self.cfg.user_autostart, backups[0]))
        self.assertIn("Hidden=true", text,
                      "renamed backup must carry Hidden=true (otherwise the "
                      "systemd xdg-autostart-generator still starts it)")
        self.assertIn("Exec=/usr/bin/some-tool", text,
                      "the backup keeps the original command")

    def test_scan_defuses_legacy_renamed_backups(self):
        self._add_external()
        legacy = os.path.join(
            self.cfg.user_autostart,
            "some-tool.desktop.disabled-by-autostart-manager-20251201-000000")
        os.replace(os.path.join(self.cfg.user_autostart, "some-tool.desktop"), legacy)
        self.assertNotIn("Hidden=true", read_text(legacy))
        backends.scan_all(self.cfg, include_external=True)
        self.assertIn("Hidden=true", read_text(legacy),
                      "scan must defuse renamed backups from older versions")

    def test_scan_keeps_defused_backup_defused(self):
        self._add_external()
        legacy = os.path.join(
            self.cfg.user_autostart,
            "some-tool.desktop.disabled-by-autostart-manager-20251201-000000")
        os.replace(os.path.join(self.cfg.user_autostart, "some-tool.desktop"), legacy)
        backends.scan_all(self.cfg, include_external=True)   # defuses once
        first = read_text(legacy)
        backends.scan_all(self.cfg, include_external=True)   # must stay stable
        self.assertEqual(first, read_text(legacy),
                         "an already defused backup must not be rewritten")

    def test_removed_backups_are_not_listed(self):
        self._add_external()
        entry = self._entry_for(os.path.join(self.cfg.user_autostart, "some-tool.desktop"))
        backends.remove_xdg(self.cfg, entry, None)
        entries = backends.scan_all(self.cfg, include_external=True)
        self.assertFalse(
            [item for item in entries if "some-tool" in item.name],
            "renamed backups must not appear as entries")


if __name__ == "__main__":
    unittest.main()
