# Made with Open Code (AI) for the world
"""Unit tests for the Autostart Manager core.

Run with:
    python3 -m unittest discover -s tests -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from autostart_manager import app as appmod  # noqa: E402
from autostart_manager import backends, model, ui as uimod  # noqa: E402
from autostart_manager.config import Config, read_text  # noqa: E402


FAKE_CRONTAB = """#!/bin/sh
if [ "$1" = "-l" ]; then
    if [ -f "$FAKE_CRON" ]; then cat "$FAKE_CRON"; exit 0; fi
    echo "no crontab for $USER" >&2
    exit 1
fi
if [ "$1" = "-" ]; then cat > "$FAKE_CRON"; exit 0; fi
exit 2
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="autostart-test-")
        self.home = os.path.join(self.tmp, "home")
        self.etc = os.path.join(self.tmp, "etc")
        self.var = os.path.join(self.tmp, "var")
        for path in (self.home, self.etc, self.var, os.path.join(self.tmp, "bin")):
            os.makedirs(path)
        self.fake_cron = os.path.join(self.tmp, "cron.txt")
        self.fake_systemd = os.path.join(self.tmp, "fake-systemd")
        os.makedirs(self.fake_systemd)
        script = os.path.join(self.tmp, "bin", "crontab")
        with open(script, "w") as handle:
            handle.write(FAKE_CRONTAB)
        os.chmod(script, 0o755)
        self.env = {
            "FAKE_CRON": self.fake_cron,
            "AUTOSTART_HOME": self.home,
            "AUTOSTART_ETC": self.etc,
            "AUTOSTART_VAR": self.var,
            "AUTOSTART_EUID": "1000",
            "AUTOSTART_USER": "tester",
            "AUTOSTART_INVOKING_USER": "tester",
            "AUTOSTART_SUDO_USER": "",
            "AUTOSTART_SYSTEMD": "0",
            "AUTOSTART_CRONTAB": script,
            "AUTOSTART_SYSTEMCTL": script,
            "AUTOSTART_LOGINCTL": script,
            "AUTOSTART_NO_ANIM": "1",
            "XDG_CONFIG_HOME": os.path.join(self.home, ".config"),
            "XDG_DATA_HOME": os.path.join(self.home, ".local", "share"),
        }
        self.patch = mock.patch.dict(os.environ, self.env, clear=False)
        self.patch.start()
        self.cfg = Config()

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def script(self, name="job.sh", body="#!/bin/sh\necho job\n"):
        path = os.path.join(self.home, name)
        with open(path, "w") as handle:
            handle.write(body)
        os.chmod(path, 0o755)
        return path

    def spec(self, name, path, workdir=None):
        return backends.AddSpec(name, [path], workdir or self.home, "test entry")


class QuotingTests(unittest.TestCase):
    def test_desktop_quoting(self):
        value = backends.desktop_quote('a "b" $c `d` 100%')
        self.assertEqual(value, '"a \\"b\\" \\$c \\`d\\` 100%%"')

    def test_systemd_quoting(self):
        self.assertEqual(backends.systemd_quote("/tmp/a b"), '"/tmp/a b"')
        self.assertEqual(backends.systemd_quote("100%"), '"100%%"')

    def test_cron_percent(self):
        self.assertEqual(
            backends.cron_command(["/bin/sh", "-c", "echo 100%"]),
            "/bin/sh -c 'echo 100\\%'",
        )
        self.assertEqual(backends.cron_command(["/bin/echo", "50%"]),
                         "/bin/echo 50\\%")


class ModelTests(Base):
    def test_shebang_is_detected(self):
        path = self.script("pyjob", "#!/usr/bin/env python3\nprint(1)\n")
        info = model.analyze_command("/bin/sh " + path)
        self.assertEqual(info.shebang, "#!/usr/bin/env python3")
        self.assertEqual(info.script, os.path.realpath(path))

    def test_explicit_interpreter_suppresses_shebang_warning(self):
        path = self.script("pyjob", "print(1)\n")
        info = model.analyze_command("python3 " + path)
        self.assertTrue(info.script)
        self.assertFalse(info.shebang)
        self.assertEqual(os.path.basename(info.interpreter), "python3")

    def test_split_command_removes_cd(self):
        self.assertEqual(model.split_command("cd /tmp && ./run.sh"), ["./run.sh"])


class DesktopTests(Base):
    def add(self, name="Desk Job", path=None):
        path, _slug = backends.add_xdg(self.cfg, self.spec(name, path or self.script()))
        entries = backends.scan_xdg(self.cfg)
        return [item for item in entries if item.path == path][0]

    def test_add_enable_disable_remove(self):
        entry = self.add()
        self.assertTrue(os.path.exists(entry.path))
        self.assertTrue(entry.enabled)
        self.assertIn("X-Autostart-Manager=true", read_text(entry.path))
        backends.enable_xdg(self.cfg, entry, False)
        text = read_text(entry.path)
        self.assertIn("Hidden=true", text)
        self.assertIn("X-GNOME-Autostart-enabled=false", text)
        backends.enable_xdg(self.cfg, entry, True)
        text = read_text(entry.path)
        self.assertIn("Hidden=false", text)
        self.assertIn("X-GNOME-Autostart-enabled=true", text)
        backends.remove_xdg(self.cfg, entry)
        self.assertFalse(os.path.exists(entry.path))

    def test_adds_group_to_file_without_group(self):
        path = os.path.join(self.cfg.user_autostart, "plain.desktop")
        os.makedirs(self.cfg.user_autostart)
        with open(path, "w") as handle:
            handle.write("Name=Plain\nExec=/bin/true\n")
        backends.set_desktop_enabled(path, False)
        text = read_text(path)
        self.assertIn("[Desktop Entry]", text)
        self.assertIn("Hidden=true", text)
        self.assertIn("X-GNOME-Autostart-enabled=false", text)

    def test_external_file_is_preserved_on_remove(self):
        os.makedirs(self.cfg.user_autostart)
        path = os.path.join(self.cfg.user_autostart, "external.desktop")
        with open(path, "w") as handle:
            handle.write("[Desktop Entry]\nType=Application\nName=External\nExec=/bin/true\n")
        entries = backends.scan_xdg(self.cfg, include_external=True)
        entry = [item for item in entries if item.name == "External"][0]
        self.assertFalse(entry.managed)
        backends.remove_xdg(self.cfg, entry)
        self.assertFalse(os.path.exists(path))
        names = os.listdir(self.cfg.user_autostart)
        self.assertTrue(any(name.startswith("external.desktop.disabled-by-autostart-manager-")
                            for name in names))

    def test_parse_escaped_exec(self):
        os.makedirs(self.cfg.user_autostart)
        path = os.path.join(self.cfg.user_autostart, "escaped.desktop")
        with open(path, "w") as handle:
            handle.write('[Desktop Entry]\nType=Application\nName=Escaped\n'
                         'Exec="/tmp/a b" 100%%\n')
        data = backends.parse_desktop_file(path)
        self.assertEqual(data["Exec"], '"/tmp/a b" 100%%')

    def test_python_without_shebang_is_started_with_python3(self):
        path = self.script("pyjob.py", "print(1)\n")
        app = appmod.App.__new__(appmod.App)
        app.cfg = self.cfg
        app.ui = uimod.UI(color=False)
        prepared = appmod.App.prepare_path(app, path, interactive=False)
        self.assertIsNotNone(prepared)
        self.assertEqual(os.path.basename(prepared.argv[0]), "python3")
        self.assertEqual(prepared.argv[-1], path)


class CronTests(Base):
    def test_add_disable_enable_remove(self):
        script = self.script()
        entry = backends.add_cron(self.cfg, self.spec("Cron Job", script))
        text = read_text(self.fake_cron)
        self.assertIn("@reboot", text)
        self.assertIn("# autostart-manager:", text)
        backends.enable_cron(self.cfg, entry, False)
        text = read_text(self.fake_cron)
        self.assertIn("#AM-OFF#", text)
        backends.enable_cron(self.cfg, entry, True)
        self.assertNotIn("#AM-OFF#", read_text(self.fake_cron))
        backends.remove_cron(self.cfg, entry)
        self.assertNotIn("# autostart-manager:", read_text(self.fake_cron))

    def test_external_cron_is_commented_not_deleted(self):
        script = self.script()
        with open(self.fake_cron, "w") as handle:
            handle.write("@reboot %s\n" % script)
        entries = backends.scan_cron(self.cfg, include_external=True)
        entry = [item for item in entries if not item.managed][0]
        backends.remove_cron(self.cfg, entry)
        text = read_text(self.fake_cron)
        self.assertIn("Removed by Autostart Manager", text)
        self.assertIn("@reboot", text)

    def test_duplicate_scripts_are_not_same_target(self):
        one = self.script("one.sh")
        two = self.script("two.sh")
        backends.add_xdg(self.cfg, self.spec("One", one))
        backends.add_xdg(self.cfg, self.spec("Two", two))
        entries = backends.scan_xdg(self.cfg)
        backends.check_entries(self.cfg, entries)
        messages = [issue.message for entry in entries for issue in entry.issues]
        self.assertFalse(any("same target" in message for message in messages))


class RcLocalTests(Base):
    def test_add_disable_enable_remove(self):
        self.cfg.is_root = True
        path = self.cfg.rc_local
        with open(path, "w") as handle:
            handle.write("#!/bin/sh -e\nexit 0\n")
        os.chmod(path, 0o755)
        backends.add_rclocal(self.cfg, self.spec("RC Job", self.script()))
        text = read_text(path)
        self.assertIn("# BEGIN autostart-manager:", text)
        entry = backends.scan_rclocal(self.cfg)[0]
        backends.enable_rclocal(self.cfg, entry, False)
        self.assertIn("#AM-OFF#", read_text(path))
        backends.enable_rclocal(self.cfg, entry, True)
        self.assertNotIn("#AM-OFF#", read_text(path))
        backends.remove_rclocal(self.cfg, entry)
        self.assertNotIn("# BEGIN autostart-manager:", read_text(path))


if __name__ == "__main__":
    unittest.main()


# ============================================================================
# Task 9 (2026-11-28): start modes (normal / minimized / headless)
# ============================================================================

class StartModeTests(unittest.TestCase):
    def _desktop_roundtrip(self, mode):
        """add_xdg with a mode writes the launcher into Exec; the scan
        unwraps it again so the entry shows the REAL command + mode."""
        import tempfile, shutil
        from drivemounter import config  # noqa: F401 (guard against wrong import)
        return None

    def test_spec_mode_validation(self):
        from autostart_manager import backends
        spec = backends.AddSpec("Test", ["/usr/bin/app"], mode="minimized")
        self.assertEqual(spec.mode, "minimized")
        spec = backends.AddSpec("Test", ["/usr/bin/app"], mode="nope")
        self.assertEqual(spec.mode, "normal")

    def test_xdg_exec_wraps_and_scan_unwraps(self):
        import tempfile, os
        from autostart_manager import backends, config, model

        class MiniUI(object):
            def __getattr__(self, name):
                return lambda *a, **k: None

        root = tempfile.mkdtemp(prefix="am-modes-")
        home = os.path.join(root, "home")
        os.makedirs(home)

        class MiniCfg(object):
            pass

        cfg = MiniCfg()
        cfg.user_autostart = os.path.join(home, ".config", "autostart")
        os.makedirs(cfg.user_autostart, exist_ok=True)
        cfg.system_autostart = os.path.join(root, "system", "autostart")
        cfg.target_user = "tester"
        cfg.user = "tester"
        cfg.home = home
        # add_xdg() ensures the directory through the config object.
        cfg.ensure_user_dir = lambda path_, mode=0o755: (
            __import__("os").makedirs(path_, exist_ok=True))
        cfg.chown_target = lambda path_: None

        spec = backends.AddSpec("My App", ["/usr/bin/myapp", "--flag"], mode="headless")
        path, slug = backends.add_xdg(cfg, spec, MiniUI())
        text = open(path).read()
        self.assertIn("X-Autostart-Manager-Mode=headless", text)
        # The Exec line is desktop-quoted (the source tree path contains
        # spaces) - compare against the real desktop_exec output.
        from autostart_manager.backends import desktop_exec
        self.assertIn(
            "Exec=" + desktop_exec([config.LAUNCHER_PATH, "--mode", "headless",
                                    "--", "/usr/bin/myapp", "--flag"]),
            text)

        entries = backends.scan_xdg(cfg)
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry.command, "/usr/bin/myapp --flag")
        self.assertEqual(getattr(entry, "mode", ""), "headless")
        self.assertIn("start mode: headless", entry.notes)

        # normal mode: no wrapper, no extra key
        spec2 = backends.AddSpec("Plain", ["/usr/bin/plain"], mode="normal")
        cfg.user_autostart = os.path.join(root, "autostart2")
        os.makedirs(cfg.user_autostart, exist_ok=True)
        path2, _slug = backends.add_xdg(cfg, spec2, MiniUI())
        text2 = open(path2).read()
        self.assertIn("Exec=\"/usr/bin/plain\"", text2)
        self.assertNotIn("X-Autostart-Manager-Mode", text2)
        entry2 = backends.scan_xdg(cfg)[0]
        self.assertEqual(entry2.command, "/usr/bin/plain")
        self.assertEqual(getattr(entry2, "mode", "normal"), "normal")

    def test_launcher_modes(self):
        """The shipped helper file knows all three modes."""
        import os
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "autostart_manager", "launch")
        text = open(path).read()
        self.assertIn('"normal", "minimized", "headless"', text)
        self.assertIn("xdotool", text)
        self.assertIn("xvfb-run", text)
        self.assertIn("kdotool", text)
        self.assertIn("KNOWN_HIDDEN_FLAGS", text)
        self.assertIn('"signal": "--start-in-tray"', text)
        self.assertNotIn('"rustdesk": "--tray"', text)


class DoubleStartTests(unittest.TestCase):
    """command_identity + the double-start warning in global_issues."""

    def test_identity_matches_flatpak_variants(self):
        from autostart_manager import model
        self.assertEqual(
            model.command_identity("/usr/bin/flatpak run com.rustdesk.RustDesk"),
            model.command_identity(
                "flatpak run --branch=stable --arch=x86_64 "
                "--file-forwarding com.rustdesk.RustDesk @@u %u @@"))
        self.assertNotEqual(
            model.command_identity("flatpak run com.rustdesk.RustDesk"),
            model.command_identity("flatpak run org.mozilla.firefox"))
        self.assertEqual(
            model.command_identity("/usr/bin/firefox"),
            model.command_identity("firefox"))

    def test_global_issues_warns_about_double_start(self):
        from autostart_manager import model
        a = model.Entry("xdg", "RustDesk", "flatpak run com.rustdesk.RustDesk",
                        "/x/a.desktop", managed=True)
        b = model.Entry("xdg", "RustDesk own", "flatpak run com.rustdesk.RustDesk",
                        "/x/b.desktop", external=True)
        c = model.Entry("xdg", "Firefox", "firefox", "/x/c.desktop", managed=True)

        class MiniCfg(object):
            scan_errors = []
            has_systemd = lambda self: True      # noqa: E731
            has_crontab = lambda self: True      # noqa: E731
            user_autostart = "/tmp"
            rc_local = "/nonexistent-rc-local"
            crontab = "crontab"

        from autostart_manager import backends
        issues = backends.global_issues(MiniCfg(), [a, b, c])
        self.assertEqual(len(issues), 1)
        self.assertIn("started 2 times", issues[0].message)
        # A disabled twin is not a double start.
        b.enabled = False
        self.assertEqual(backends.global_issues(MiniCfg(), [a, b, c]), [])


class _Pwent(object):
    """Minimal pwd entry for the human_users test."""
    def __init__(self, name, uid, home, shell):
        self.pw_name = name
        self.pw_uid = uid
        self.pw_dir = home
        self.pw_shell = shell


class RunAsTests(Base):
    """Task 2026-12-07: entries can be created "as root" or "as user"."""

    def test_human_users_filter(self):
        import pwd as pwdmod
        from autostart_manager.config import Config
        fake = [
            _Pwent("root", 0, "/root", "/bin/bash"),
            _Pwent("daemon", 1, "/usr/sbin", "/usr/sbin/nologin"),
            _Pwent("tester", 1000, "/home/tester", "/bin/bash"),
            _Pwent("other", 1200, "/home/other", "/bin/zsh"),
            _Pwent("nobody", 65534, "/nonexistent", "/usr/sbin/nologin"),
            _Pwent("svc", 1500, "/var/empty", "/bin/false"),
            _Pwent("badhome", 1600, "/", "/bin/bash"),
        ]
        with mock.patch.object(pwdmod, "getpwall", lambda: fake):
            with mock.patch.object(
                Config, "_home_of", staticmethod(lambda user: "/home/" + user)
            ):
                users = self.cfg.human_users()
        self.assertEqual(users, ["other", "tester"])

    def test_retarget_paths(self):
        from autostart_manager.config import Config
        fake_home = lambda user: os.path.join(self.tmp, "home-" + user)  # noqa: E731
        with mock.patch.object(Config, "_home_of", staticmethod(fake_home)):
            before_user = self.cfg.target_user
            self.cfg.retarget("otheruser")
            self.assertEqual(self.cfg.target_user, "otheruser")
            expected = os.path.join(self.tmp, "home-otheruser")
            self.assertEqual(self.cfg.user_autostart, os.path.join(expected, ".config", "autostart"))
            self.assertEqual(self.cfg.systemd_user, os.path.join(expected, ".config", "systemd", "user"))
            self.assertEqual(self.cfg.log_user, os.path.join(expected, ".local", "state", "autostart-manager", "logs"))
            # Back to the session view: same account, paths rebuilt.
            self.cfg.retarget(before_user)
            self.assertEqual(self.cfg.target_user, before_user)
            self.assertEqual(
                self.cfg.user_autostart,
                os.path.join(fake_home(before_user), ".config", "autostart"),
            )

    def test_perform_add_rejects_user_for_root_mechanisms(self):
        class MiniUI(object):
            def __init__(self):
                self.errors = []
            def __getattr__(self, name):
                def call(*args, **kwargs):
                    if name == "error":
                        self.errors.append(args[0] if args else "")
                return call
        # Root run (systemd available through the fake crontab/systemctl).
        self.env["AUTOSTART_EUID"] = "0"
        self.env["AUTOSTART_SUDO_USER"] = "tester"
        self.env["AUTOSTART_INVOKING_USER"] = "root"
        self.patch.stop()
        self.patch = mock.patch.dict(os.environ, self.env, clear=False)
        self.patch.start()
        cfg = Config()
        cfg.is_root = True
        application = appmod.App(cfg, MiniUI())
        code = application.perform_add(
            "Root job", ["/bin/true"], "", "systemd-system", "normal", run_user="tester"
        )
        self.assertEqual(code, 1)
        self.assertIn("always runs as root", application.ui.errors[0])
        # rc.local as user is rejected as well.
        application.ui.errors = []
        cfg.rc_local = os.path.join(self.etc, "rc.local")
        code = application.perform_add(
            "Root job", ["/bin/true"], "", "rclocal", "normal", run_user="tester"
        )
        self.assertEqual(code, 1)
        self.assertIn("always runs as root", application.ui.errors[0])
