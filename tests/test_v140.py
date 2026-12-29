# Made with Open Code (AI) for the world
"""Tests for the 1.4.0 additions: the run-as account list, the GUI
source resolver, the GUI dispatch and the menu entry."""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from autostart_manager import app as appmod  # noqa: E402
from autostart_manager import gui as guimod  # noqa: E402
from autostart_manager.config import Config  # noqa: E402


class RunAsChoicesTests(unittest.TestCase):
    def test_root_first_then_every_human_user(self):
        cfg = mock.Mock()
        cfg.human_users.return_value = ["anna", "bob", "root", "admin"]
        choices = appmod.run_as_choices(cfg)
        names = [name for name, _description in choices]
        self.assertEqual(names[0], "root")
        self.assertEqual(names[1:], ["anna", "bob", "admin"])  # no duplicate root
        descriptions = {name: description for name, description in choices}
        self.assertIn("administrator rights", descriptions["root"])
        self.assertIn("starts at login", descriptions["anna"])

    def test_without_human_users_root_only(self):
        cfg = mock.Mock()
        cfg.human_users.return_value = []
        self.assertEqual(appmod.run_as_choices(cfg), [
            ("root", "administrator rights, starts at boot")])


class ResolveSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="am-gui-test-")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, name, body, executable=False):
        path = os.path.join(self.home, name)
        with open(path, "w") as handle:
            handle.write(body)
        if executable:
            os.chmod(path, 0o755)
        return path

    def test_command_from_path(self):
        argv, workdir, error = guimod.resolve_source("sh", self.home)
        self.assertEqual(error, "")
        self.assertTrue(argv and os.path.basename(argv[0]) in ("sh", "bash"))

    def test_executable_shebang_script_starts_directly(self):
        path = self._write("job.sh", "#!/bin/sh\necho hi\n", executable=True)
        argv, _workdir, error = guimod.resolve_source(path, self.home)
        self.assertEqual(error, "")
        self.assertEqual(argv, [path])

    def test_shebang_script_without_exec_bit_uses_interpreter(self):
        path = self._write("job.sh", "#!/usr/bin/perl\nprint 1;\n")
        argv, _workdir, error = guimod.resolve_source(path, self.home)
        self.assertEqual(error, "")
        self.assertEqual(argv, ["/usr/bin/perl", path])

    def test_extension_script_without_shebang_uses_interpreter(self):
        path = self._write("tool.py", "print('hi')\n")
        argv, _workdir, error = guimod.resolve_source(path, self.home)
        self.assertEqual(error, "")
        self.assertEqual(argv[0], "python3")
        self.assertEqual(argv[1], path)

    def test_missing_and_invalid_paths(self):
        _argv, _workdir, error = guimod.resolve_source("no-such-command-xyz", self.home)
        self.assertIn("not found", error)
        _argv, _workdir, error = guimod.resolve_source(self.home, self.home)
        self.assertIn("directory", error)
        _argv, _workdir, error = guimod.resolve_source("", self.home)
        self.assertIn("enter", error)

    def test_home_expansion(self):
        path = self._write("job.sh", "#!/bin/sh\ntrue\n", executable=True)
        argv, _workdir, error = guimod.resolve_source("~/job.sh", self.home)
        self.assertEqual(error, "")
        self.assertEqual(argv, [path])


class GuiDispatchTests(unittest.TestCase):
    def test_gui_flag_opens_the_window(self):
        fake = mock.Mock()
        fake.main.return_value = 7
        # `from . import gui` resolves the ATTRIBUTE on the package, so
        # the patch must sit there (a sys.modules patch is bypassed).
        with mock.patch("autostart_manager.gui", fake):
            code = appmod.main(["--gui"])
        self.assertEqual(code, 7)
        fake.main.assert_called_once_with(root_mode=False)

    def test_gui_command_and_root_flag(self):
        fake = mock.Mock()
        fake.main.return_value = 3
        with mock.patch("autostart_manager.gui", fake):
            self.assertEqual(appmod.main(["gui"]), 3)
            self.assertEqual(appmod.main(["--gui", "--root"]), 3)
        fake.main.assert_called_with(root_mode=True)


class DesktopEntryTests(unittest.TestCase):
    def test_menu_entry_starts_the_gui(self):
        with open(os.path.join(ROOT, "install.sh"), "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("Exec=$PREFIX/bin/autostart --gui", text)
        self.assertIn("Terminal=false", text)
        self.assertNotIn("Exec=sudo", text)


if __name__ == "__main__":
    unittest.main()
