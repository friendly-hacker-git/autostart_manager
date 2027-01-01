# Made with Open Code (AI) for the world
"""Tests for the KDE Plasma session restore recommendation and switch.

Covers ksmserverrc parsing/editing, backups, ownership handling, TUI flows,
App command wiring, install.sh (staging, non-TTY, real sudo PTY) and the
GTK dialog logic (with fake dialogs, no real windows).
"""

import errno
import getpass
import io
import os
import pty
import select
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.dirname(os.path.abspath(__file__))
for _path in (ROOT, TESTS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from autostart_manager import app as appmod  # noqa: E402
from autostart_manager import plasma_session  # noqa: E402
from autostart_manager import ui as uimod  # noqa: E402
from autostart_manager.config import Config  # noqa: E402
from test_core import Base  # noqa: E402

try:
    from autostart_manager import gui  # noqa: E402
    GUI_IMPORT_OK = True
except Exception:  # pragma: no cover - headless/minimal systems without GTK
    gui = None
    GUI_IMPORT_OK = False

INSTALL_SH = os.path.join(ROOT, "install.sh")

SUDO_OK = False
if os.geteuid() == 0:
    SUDO_OK = True
elif shutil.which("sudo"):
    try:
        SUDO_OK = subprocess.run(
            ["sudo", "-n", "true"], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10
        ).returncode == 0
    except Exception:  # pragma: no cover
        SUDO_OK = False

SUDO_PREFIX = ["sudo", "-n"] if os.geteuid() != 0 else []


def make_ui():
    buf = io.StringIO()
    return uimod.UI(color=False, animate=False, stream=buf, width=100), buf


class PlasmaSessionCoreTests(Base):
    def setUp(self):
        super().setUp()
        self.kpath = os.path.join(self.home, ".config", "ksmserverrc")
        self.patch_env = mock.patch.dict(
            os.environ,
            {"AUTOSTART_FORCE_PLASMA_SESSION": "1"},
            clear=False,
        )
        self.patch_env.start()
        self.cfg = Config()
        self.cfg.xdg_config_home = os.path.join(self.home, ".config")

    def tearDown(self):
        self.patch_env.stop()
        super().tearDown()

    def write_ksmserverrc(self, text):
        os.makedirs(os.path.dirname(self.kpath), exist_ok=True)
        with open(self.kpath, "w", encoding="utf-8") as handle:
            handle.write(text)

    def read_ksmserverrc(self):
        with open(self.kpath, "r", encoding="utf-8") as handle:
            return handle.read()

    def test_default_mode_is_active_when_missing(self):
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "restorePreviousLogout")
        self.assertTrue(plasma_session.is_session_restore_active(self.cfg))

    def test_read_login_mode_ignores_other_sections_and_comments(self):
        self.write_ksmserverrc(
            "# loginMode=emptySession\n"
            "[OtherGroup]\nloginMode=emptySession\n"
            "[General]\n#loginMode=restoreSavedSession\n"
            "loginMode = restoreSavedSession\n"
        )
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "restoreSavedSession")
        self.assertTrue(plasma_session.is_session_restore_active(self.cfg))

    def test_disable_sets_empty_session_and_keeps_other_groups(self):
        original = (
            "[General]\nloginMode=restorePreviousLogout\n\n"
            "[ScreenSaver]\nTimeout=600\n\n"
            "[LegacySession]\ncount=1\ncommand1=rustdesk\n"
        )
        self.write_ksmserverrc(original)
        backup = plasma_session.disable_session_restore(self.cfg)
        self.assertTrue(os.path.isfile(backup))
        self.assertTrue(backup.endswith(plasma_session.BACKUP_SUFFIX))
        with open(backup, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), original)
        text = self.read_ksmserverrc()
        self.assertEqual(text.count("loginMode="), 1)
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "emptySession")
        self.assertFalse(plasma_session.is_session_restore_active(self.cfg))
        self.assertIn("[ScreenSaver]\nTimeout=600\n", text)
        self.assertIn("[LegacySession]\ncount=1\ncommand1=rustdesk\n", text)

    def test_disable_without_loginmode_inserts_inside_general(self):
        self.write_ksmserverrc("[General]\nfoo=bar\n\n[Other]\nloginMode=x\n")
        plasma_session.disable_session_restore(self.cfg)
        text = self.read_ksmserverrc()
        self.assertIn("[General]\nfoo=bar\nloginMode=emptySession\n\n[Other]\nloginMode=x\n", text)
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "emptySession")

    def test_disable_without_general_appends_section(self):
        self.write_ksmserverrc("[LegacySession]\ncount=2\n")
        plasma_session.disable_session_restore(self.cfg)
        text = self.read_ksmserverrc()
        self.assertTrue(text.endswith("[General]\nloginMode=emptySession\n"))
        self.assertIn("[LegacySession]\ncount=2", text)
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "emptySession")

    def test_disable_missing_file_creates_it_without_backup(self):
        backup = plasma_session.disable_session_restore(self.cfg)
        self.assertEqual(backup, "")
        self.assertFalse(os.path.exists(self.kpath + plasma_session.BACKUP_SUFFIX))
        self.assertEqual(self.read_ksmserverrc(), "[General]\nloginMode=emptySession\n")
        self.assertFalse(plasma_session.is_session_restore_active(self.cfg))

    def test_enable_restores_plasma_default(self):
        plasma_session.disable_session_restore(self.cfg)
        plasma_session.set_login_mode(self.cfg, plasma_session.DEFAULT_MODE)
        self.assertTrue(plasma_session.is_session_restore_active(self.cfg))
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "restorePreviousLogout")

    def test_root_never_uses_ambient_root_xdg_config_home(self):
        root_xdg = os.path.join(self.tmp, "root-xdg")
        target_home = os.path.join(self.tmp, "admin-home")
        with mock.patch.dict(
            os.environ,
            {
                "AUTOSTART_EUID": "0",
                "SUDO_USER": "admin",
                "AUTOSTART_SUDO_USER": "admin",
                "AUTOSTART_USER": "",
                "AUTOSTART_HOME": "",
                "XDG_CONFIG_HOME": root_xdg,
                "SUDO_USER": "admin",
            },
            clear=False,
        ), mock.patch(
            "autostart_manager.config.Config._home_of", return_value=target_home
        ):
            cfg = Config()
        cfg.home = target_home
        path = plasma_session.ksmserverrc_path(cfg)
        self.assertEqual(path, os.path.join(target_home, ".config", "ksmserverrc"))
        self.assertFalse(path.startswith(root_xdg))

    def test_root_write_preserves_existing_owner(self):
        self.write_ksmserverrc("[General]\nloginMode=restoreSavedSession\n")
        st = os.stat(self.kpath)
        cfg = Config()
        cfg.is_root = True
        cfg.target_user = "admin"
        cfg.home = self.home
        cfg.xdg_config_home = os.path.join(self.home, ".config")
        chowns = []
        with mock.patch("os.geteuid", return_value=0), mock.patch(
            "os.chown", side_effect=lambda p, u, g: chowns.append((p, u, g))
        ):
            backup = plasma_session.disable_session_restore(cfg)
        self.assertIn((self.kpath, st.st_uid, st.st_gid), chowns)
        self.assertIn((backup, st.st_uid, st.st_gid), chowns)

    def test_new_file_as_root_chowns_to_target_user(self):
        cfg = Config()
        cfg.is_root = True
        cfg.target_user = "admin"
        cfg.home = self.home
        cfg.xdg_config_home = os.path.join(self.home, ".config")
        target_ids = (4242, 4243)
        with mock.patch("os.geteuid", return_value=0), mock.patch(
            "os.chown"
        ) as raw_chown, mock.patch.object(cfg, "target_uid_gid", return_value=target_ids):
            plasma_session.disable_session_restore(cfg)
        self.assertIn(target_ids, [call_args[0][1:] for call_args in raw_chown.call_args_list])

    def test_should_auto_prompt_conditions(self):
        self.write_ksmserverrc("[General]\nloginMode=restorePreviousLogout\n")
        self.assertFalse(plasma_session.should_auto_prompt(self.cfg), "AUTOSTART_HOME guard")
        env = {
            k: v for k, v in os.environ.items() if k not in ("AUTOSTART_HOME",)
        }
        env["AUTOSTART_FORCE_PLASMA_SESSION"] = "1"
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(plasma_session.should_auto_prompt(self.cfg))
            plasma_session.write_choice(self.cfg, "keep")
            self.assertFalse(plasma_session.should_auto_prompt(self.cfg))
            os.unlink(plasma_session.choice_path(self.cfg))
            self.cfg.target_user = "root"
            self.cfg.is_root = True
            self.cfg.sudo_user = ""
            self.assertFalse(plasma_session.should_auto_prompt(self.cfg))
            self.cfg.sudo_user = "admin"
            self.assertTrue(plasma_session.should_auto_prompt(self.cfg))

    def test_session_restore_relevance_non_kde_without_plasma_binaries(self):
        self.cfg.session_desktop = "GNOME"
        with mock.patch.dict(os.environ, {"AUTOSTART_FORCE_PLASMA_SESSION": "0"}, clear=False):
            self.assertFalse(plasma_session.session_restore_relevant(self.cfg))
        self.cfg.session_desktop = "KDE"
        self.assertTrue(plasma_session.session_restore_relevant(self.cfg))

    def test_non_interactive_tui_never_changes_config(self):
        self.write_ksmserverrc("[General]\nloginMode=restorePreviousLogout\n")
        ui_obj, buf = make_ui()
        rc = plasma_session.run_tui(self.cfg, ui_obj, interactive=False)
        self.assertEqual(rc, 0)
        self.assertTrue(plasma_session.is_session_restore_active(self.cfg))
        self.assertIsNone(plasma_session.read_choice(self.cfg))
        out = uimod.strip_ansi(buf.getvalue())
        self.assertIn("Recommendation", out)
        self.assertIn("nothing was changed", out)
        self.assertNotIn("Your choice", out)

    def test_tui_choose_turn_off_and_keep(self):
        self.write_ksmserverrc("[General]\nloginMode=restorePreviousLogout\n")
        ui_obj, buf = make_ui()
        with mock.patch("builtins.input", side_effect=["1"]):
            plasma_session.run_tui(self.cfg, ui_obj, interactive=True)
        self.assertFalse(plasma_session.is_session_restore_active(self.cfg))
        self.assertEqual(plasma_session.read_choice(self.cfg), "disabled")
        self.assertIn("Session restore turned off", uimod.strip_ansi(buf.getvalue()))

        # Reset active, then keep.
        self.write_ksmserverrc("[General]\nloginMode=restoreSavedSession\n")
        if os.path.exists(plasma_session.choice_path(self.cfg)):
            os.unlink(plasma_session.choice_path(self.cfg))
        ui_obj2, buf2 = make_ui()
        with mock.patch("builtins.input", side_effect=["2"]):
            plasma_session.run_tui(self.cfg, ui_obj2, interactive=True)
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "restoreSavedSession")
        self.assertEqual(plasma_session.read_choice(self.cfg), "keep")
        self.assertIn("Session restore kept enabled", uimod.strip_ansi(buf2.getvalue()))

    def test_tui_eof_during_choice_leaves_settings_unchanged(self):
        self.write_ksmserverrc("[General]\nloginMode=restorePreviousLogout\n")
        ui_obj, buf = make_ui()
        with mock.patch("builtins.input", side_effect=EOFError()):
            rc = plasma_session.run_tui(self.cfg, ui_obj, interactive=True)
        self.assertEqual(rc, 0)
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "restorePreviousLogout")
        self.assertIsNone(plasma_session.read_choice(self.cfg))

    def test_app_command_and_help(self):
        self.write_ksmserverrc("[General]\nloginMode=restorePreviousLogout\n")
        ui_obj, _buf = make_ui()
        app = appmod.App(self.cfg, ui_obj)
        self.assertEqual(app.execute(["session-restore", "--status"]), 0)
        self.assertEqual(app.execute(["session-restore", "--disable"]), 0)
        self.assertFalse(plasma_session.is_session_restore_active(self.cfg))
        self.assertEqual(app.execute(["session_restore", "--enable"]), 0)
        self.assertTrue(plasma_session.is_session_restore_active(self.cfg))
        with self.assertRaises(appmod.UsageError):
            app.execute(["session-restore", "--disable", "--enable"])
        with self.assertRaises(appmod.UsageError):
            app.execute(["session-restore", "--bogus"])
        with self.assertRaises(appmod.UsageError):
            app.execute(["session-restore", "extra"])
        help_ui, help_buf = make_ui()
        appmod.cli_help(help_ui)
        self.assertIn("session-restore", uimod.strip_ansi(help_buf.getvalue()))


class FakeGtkDialog(object):
    responses = []
    instances = []

    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs
        self.secondary = ""
        self.buttons = []
        self.default = None
        self.destroyed = False
        FakeGtkDialog.instances.append(self)

    def format_secondary_text(self, text):
        self.secondary = text

    def add_button(self, label, response):
        self.buttons.append((label, response))

    def set_default_response(self, response):
        self.default = response

    def run(self):
        return FakeGtkDialog.responses.pop(0)

    def destroy(self):
        self.destroyed = True


class FakeParent(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.messages = []

    def show_message(self, text, secondary="", kind=None):
        self.messages.append((text, secondary, kind))


@unittest.skipUnless(GUI_IMPORT_OK, "GTK 3 not available")
class PlasmaSessionGuiLogicTests(Base):
    def setUp(self):
        super().setUp()
        self.kpath = os.path.join(self.home, ".config", "ksmserverrc")
        self.cfg = Config()
        self.cfg.xdg_config_home = os.path.join(self.home, ".config")
        FakeGtkDialog.responses = []
        FakeGtkDialog.instances = []
        self.patcher = mock.patch.object(gui.Gtk, "MessageDialog", FakeGtkDialog)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        super().tearDown()

    def write_ksmserverrc(self, text):
        os.makedirs(os.path.dirname(self.kpath), exist_ok=True)
        with open(self.kpath, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_gui_turn_off_dialog_flow(self):
        self.write_ksmserverrc("[General]\nloginMode=restorePreviousLogout\n")
        FakeGtkDialog.responses = [gui.Gtk.ResponseType.OK]
        parent = FakeParent(self.cfg)
        changed = gui.prompt_session_restore(parent, self.cfg)
        self.assertTrue(changed)
        first = FakeGtkDialog.instances[0]
        self.assertTrue(first.destroyed)
        labels = [label for label, _resp in first.buttons]
        self.assertIn("Keep session restore", labels)
        self.assertIn("Turn off automatically (recommended)", labels)
        self.assertEqual(first.default, gui.Gtk.ResponseType.OK)
        self.assertIn("double starts", first.secondary)
        self.assertFalse(plasma_session.is_session_restore_active(self.cfg))
        self.assertEqual(plasma_session.read_choice(self.cfg), "disabled")
        self.assertEqual(parent.messages[0][0], "Session restore turned off")
        self.assertTrue(all(d.destroyed for d in FakeGtkDialog.instances))

    def test_gui_keep_dialog_records_choice_and_leaves_config(self):
        self.write_ksmserverrc("[General]\nloginMode=restoreSavedSession\n")
        FakeGtkDialog.responses = [gui.Gtk.ResponseType.CANCEL]
        parent = FakeParent(self.cfg)
        changed = gui.prompt_session_restore(parent, self.cfg)
        self.assertFalse(changed)
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "restoreSavedSession")
        self.assertEqual(plasma_session.read_choice(self.cfg), "keep")
        self.assertEqual(len(FakeGtkDialog.instances), 1, "no follow-up nag dialog on keep")
        self.assertTrue(FakeGtkDialog.instances[0].destroyed)

    def test_gui_reenable_when_already_off(self):
        self.write_ksmserverrc("[General]\nloginMode=emptySession\n")
        FakeGtkDialog.responses = [gui.Gtk.ResponseType.YES]
        parent = FakeParent(self.cfg)
        changed = gui.prompt_session_restore(parent, self.cfg)
        self.assertTrue(changed)
        self.assertEqual(plasma_session.read_login_mode(self.cfg), "restorePreviousLogout")
        self.assertIn("Plasma default", FakeGtkDialog.instances[0].buttons[1][0])

    def test_gui_write_failure_shows_error_and_keeps_choice_unset(self):
        self.write_ksmserverrc("[General]\nloginMode=restorePreviousLogout\n")
        FakeGtkDialog.responses = [gui.Gtk.ResponseType.OK]
        parent = FakeParent(self.cfg)
        with mock.patch.object(
            gui.plasma_session, "disable_session_restore", side_effect=OSError("disk full")
        ):
            changed = gui.prompt_session_restore(parent, self.cfg)
        self.assertFalse(changed)
        self.assertIsNone(plasma_session.read_choice(self.cfg))
        self.assertIn("Could not change session restore", parent.messages[0][0])
        self.assertEqual(parent.messages[0][2], gui.Gtk.MessageType.ERROR)

    def test_first_run_idle_helper_respects_root_mode_and_prompt_guard(self):
        window = FakeParent(self.cfg)
        window.cfg = self.cfg
        with mock.patch.object(gui.plasma_session, "should_auto_prompt", return_value=True), \
                mock.patch.object(gui, "prompt_session_restore", return_value=True) as prompt:
            self.assertFalse(gui._first_run_session_restore(window, True))
            prompt.assert_not_called()
            self.assertFalse(gui._first_run_session_restore(window, False))
            prompt.assert_called_once_with(window, self.cfg)


class InstallScriptTests(Base):
    def run_staging(self):
        dest = os.path.join(self.tmp, "stage")
        prefix = "/usr"
        env = dict(os.environ)
        env["PREFIX"] = prefix
        env["DESTDIR"] = dest
        proc = subprocess.run(
            ["bash", INSTALL_SH], cwd=ROOT, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True, timeout=60,
        )
        return proc, dest, prefix

    def test_staging_install_skips_prompt_and_never_touches_ksmserverrc(self):
        kpath = os.path.join(self.home, ".config", "ksmserverrc")
        os.makedirs(os.path.dirname(kpath), exist_ok=True)
        with open(kpath, "w", encoding="utf-8") as handle:
            handle.write("[General]\nloginMode=restorePreviousLogout\n")
        proc, dest, prefix = self.run_staging()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.isfile(os.path.join(dest, prefix.lstrip("/"), "bin", "autostart")))
        module_dir = os.path.join(dest, prefix.lstrip("/"), "lib", "autostart-manager", "autostart_manager")
        self.assertTrue(os.path.isfile(os.path.join(module_dir, "plasma_session.py")))
        self.assertTrue(os.access(os.path.join(module_dir, "launch"), os.X_OK))
        self.assertNotIn("Your choice", proc.stdout)
        self.assertNotIn("Recommendation:", proc.stdout)
        with open(kpath, encoding="utf-8") as handle:
            self.assertIn("loginMode=restorePreviousLogout", handle.read())
        self.assertIsNone(plasma_session.read_choice(self.cfg))

    def _run_pty_install(self, sandbox_home, answer_text, timeout=30):
        prefix = os.path.join(self.tmp, "prefix-" + str(int(time.time() * 1000)))
        env_pairs = {
            "PREFIX": prefix,
            "DESTDIR": "",
            "SUDO_USER": "root" if os.geteuid() == 0 else getpass.getuser(),
            "AUTOSTART_HOME": sandbox_home,
            "AUTOSTART_USER": "",
            "XDG_CONFIG_HOME": os.path.join(sandbox_home, ".config"),
            "XDG_STATE_HOME": os.path.join(sandbox_home, ".local", "state"),
            "AUTOSTART_FORCE_PLASMA_SESSION": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        env = dict(os.environ)
        env.update(env_pairs)
        cmd = list(SUDO_PREFIX) + ["/usr/bin/env"] + [
            "%s=%s" % (key, value) for key, value in env_pairs.items()
        ] + ["bash", INSTALL_SH]
        master, slave = pty.openpty()
        output = []
        sent = False
        proc = None
        try:
            proc = subprocess.Popen(
                cmd, cwd=ROOT, env=env, stdin=slave, stdout=slave, stderr=slave,
                close_fds=True, start_new_session=True,
            )
            os.close(slave)
            slave = -1
            deadline = time.time() + timeout
            while time.time() < deadline:
                ready, _w, _x = select.select([master], [], [], 0.2)
                if ready:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError as exc:
                        if exc.errno == errno.EIO:
                            break
                        raise
                    if not chunk:
                        break
                    output.append(chunk.decode("utf-8", errors="replace"))
                text_so_far = "".join(output)
                if not sent and "Your choice (1 or 2)" in text_so_far:
                    os.write(master, answer_text.encode("utf-8"))
                    sent = True
                if proc.poll() is not None and not ready:
                    break
            if proc.poll() is None and sent:
                try:
                    proc.wait(timeout=max(1, deadline - time.time()))
                except subprocess.TimeoutExpired:
                    proc.kill()
            while True:
                ready, _w, _x = select.select([master], [], [], 0.2)
                if not ready:
                    break
                try:
                    chunk = os.read(master, 65536)
                except OSError as exc:
                    if exc.errno == errno.EIO:
                        break
                    raise
                if not chunk:
                    break
                output.append(chunk.decode("utf-8", errors="replace"))
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
        finally:
            try:
                os.close(master)
            except OSError:
                pass
            if slave >= 0:
                try:
                    os.close(slave)
                except OSError:
                    pass
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        return proc.returncode, "".join(output), prefix, sent

    @unittest.skipUnless(SUDO_OK, "passwordless sudo not available")
    def test_non_tty_real_install_prints_notice_and_never_changes_config(self):
        kpath = os.path.join(self.home, ".config", "ksmserverrc")
        os.makedirs(os.path.dirname(kpath), exist_ok=True)
        with open(kpath, "w", encoding="utf-8") as handle:
            handle.write("[General]\nloginMode=restorePreviousLogout\n")
        prefix = os.path.join(self.tmp, "prefix-non-tty")
        env_pairs = [
            "PREFIX=" + prefix,
            "DESTDIR=",
            "SUDO_USER=" + ("root" if os.geteuid() == 0 else getpass.getuser()),
            "AUTOSTART_HOME=" + self.home,
            "AUTOSTART_USER=",
            "XDG_CONFIG_HOME=" + os.path.join(self.home, ".config"),
            "AUTOSTART_FORCE_PLASMA_SESSION=1",
        ]
        cmd = list(SUDO_PREFIX) + ["/usr/bin/env"] + env_pairs + ["bash", INSTALL_SH]
        proc = subprocess.run(
            cmd, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, universal_newlines=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Installed autostart-manager", proc.stdout)
        self.assertIn("Recommendation: turn off KDE Plasma's session restore", proc.stdout)
        self.assertIn("autostart session-restore", proc.stdout)
        self.assertNotIn("Your choice", proc.stdout)
        with open(kpath, encoding="utf-8") as handle:
            self.assertIn("loginMode=restorePreviousLogout", handle.read())
        self.assertIsNone(plasma_session.read_choice(self.cfg))
        self.assertTrue(os.path.isfile(os.path.join(prefix, "bin", "autostart")))

    @unittest.skipUnless(SUDO_OK, "passwordless sudo not available")
    def test_pty_install_keep_choice_preserves_setting(self):
        sandbox_home = os.path.join(self.tmp, "pty-keep-home")
        kdir = os.path.join(sandbox_home, ".config")
        os.makedirs(kdir, exist_ok=True)
        kpath = os.path.join(kdir, "ksmserverrc")
        with open(kpath, "w", encoding="utf-8") as handle:
            handle.write("[General]\nloginMode=restorePreviousLogout\n[LegacySession]\ncommand1=foo\n")
        rc, out, prefix, sent = self._run_pty_install(sandbox_home, "2\n")
        self.assertTrue(sent, "TUI prompt did not appear; output:\n" + out)
        self.assertEqual(rc, 0, "install.sh exited %d:\n%s" % (rc, out))
        self.assertIn("Session restore kept enabled", out)
        with open(kpath, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("loginMode=restorePreviousLogout", text)
        self.assertIn("command1=foo", text)
        with open(plasma_session.choice_path(
            type("C", (), {"home": sandbox_home})()
        ), encoding="utf-8") as handle:
            self.assertEqual(handle.read().strip(), "keep")
        self.assertTrue(os.path.isfile(os.path.join(prefix, "bin", "autostart")))

    @unittest.skipUnless(SUDO_OK, "passwordless sudo not available")
    def test_pty_install_default_disables_and_backs_up(self):
        sandbox_home = os.path.join(self.tmp, "pty-off-home")
        kdir = os.path.join(sandbox_home, ".config")
        os.makedirs(kdir, exist_ok=True)
        kpath = os.path.join(kdir, "ksmserverrc")
        original = "[General]\nloginMode=restoreSavedSession\n[LegacySession]\ncommand1=bar\n"
        with open(kpath, "w", encoding="utf-8") as handle:
            handle.write(original)
        rc, out, _prefix, sent = self._run_pty_install(sandbox_home, "\n")
        self.assertTrue(sent, "TUI prompt did not appear; output:\n" + out)
        self.assertEqual(rc, 0, "install.sh exited %d:\n%s" % (rc, out))
        self.assertIn("Session restore turned off", out)
        with open(kpath, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("loginMode=emptySession", text)
        self.assertIn("command1=bar", text)
        st = os.stat(kpath)
        self.assertEqual(st.st_uid, os.geteuid(), "ksmserverrc must stay owned by the user, not root")
        backup = kpath + plasma_session.BACKUP_SUFFIX
        with open(backup, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), original)
        with open(plasma_session.choice_path(
            type("C", (), {"home": sandbox_home})()
        ), encoding="utf-8") as handle:
            self.assertEqual(handle.read().strip(), "disabled")


if __name__ == "__main__":
    unittest.main()
