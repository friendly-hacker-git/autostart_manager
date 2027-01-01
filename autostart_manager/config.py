# Made with Open Code (AI) for the world
"""Configuration, paths and small process helpers.

The module is deliberately dependency free so the program runs on a plain
Raspberry Pi OS / Debian installation without extra packages.  All paths can be
overridden through environment variables; the test suite uses that to work in a
temporary directory.
"""

import getpass
import os
import pwd
import shutil
import subprocess
import sys

APP_NAME = "Autostart Manager"
APP_COMMAND = "autostart"
APP_VERSION = "1.6.2"
APP_TAGLINE = "Boot and login autostart control for Debian and Raspberry Pi OS"
LICENSE_NAME = "CC0 1.0 Universal"
BRANDING = "Made with Open Code (AI) for the world"
AUTHOR = "Open Code (AI) with @FriendlyHacker"

MARKER = "autostart-manager"
UNIT_PREFIX = "autostart-"
SERVICE_PREFIX = "autostart-manager-"


class ConfigError(Exception):
    """Raised when the environment cannot be prepared."""


def _env(name, default=None):
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value


def _env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _find(command, env_name):
    override = _env(env_name)
    if override:
        return override
    return shutil.which(command)


class Config(object):
    """Resolved runtime configuration (paths, user, available tools)."""

    def __init__(self):
        self.euid = int(_env("AUTOSTART_EUID", str(os.geteuid())))
        self.is_root = self.euid == 0

        self.sudo_user = _env("AUTOSTART_SUDO_USER", os.environ.get("SUDO_USER"))
        self.invoking_user = _env("AUTOSTART_INVOKING_USER", getpass.getuser())

        forced_user = _env("AUTOSTART_USER")
        if forced_user:
            self.target_user = forced_user
        elif self.is_root and self.sudo_user and self.sudo_user != "root":
            self.target_user = self.sudo_user
        else:
            self.target_user = self.invoking_user

        self.etc = os.path.abspath(_env("AUTOSTART_ETC", "/etc"))
        self.var = os.path.abspath(_env("AUTOSTART_VAR", "/var"))
        self.home = os.path.abspath(
            _env("AUTOSTART_HOME", self._home_of(self.target_user))
        )
        self.xdg_config_home = os.path.abspath(
            _env("XDG_CONFIG_HOME", os.path.join(self.home, ".config"))
        )
        self.xdg_data_home = os.path.abspath(
            _env("XDG_DATA_HOME", os.path.join(self.home, ".local", "share"))
        )
        self.xdg_state_home = os.path.abspath(
            _env("XDG_STATE_HOME", os.path.join(self.home, ".local", "state"))
        )

        self.user_autostart = os.path.join(self.xdg_config_home, "autostart")
        self.system_autostart = os.path.join(self.etc, "xdg", "autostart")
        self.systemd_system = os.path.join(self.etc, "systemd", "system")
        self.systemd_user = os.path.join(self.xdg_config_home, "systemd", "user")
        self.rc_local = os.path.join(self.etc, "rc.local")
        self.initd = os.path.join(self.etc, "init.d")
        self.log_user = os.path.join(self.xdg_state_home, "autostart-manager", "logs")
        self.log_system = os.path.join(self.var, "log", "autostart-manager")
        self.run_dir = os.path.join(self.var, "run")

        self.crontab = _find("crontab", "AUTOSTART_CRONTAB")
        self.systemctl = _find("systemctl", "AUTOSTART_SYSTEMCTL")
        self.loginctl = _find("loginctl", "AUTOSTART_LOGINCTL")
        self.update_rcd = _find("update-rc.d", "AUTOSTART_RCD")
        self.sudo = _find("sudo", "AUTOSTART_SUDO")
        self.runuser = _find("runuser", "AUTOSTART_RUNUSER")
        self.flatpak = _find("flatpak", "AUTOSTART_FLATPAK")
        self.snap = _find("snap", "AUTOSTART_SNAP")
        self.service = _find("service", "AUTOSTART_SERVICE")

        self.no_anim = _env_bool("AUTOSTART_NO_ANIM", False)
        self.debug = _env_bool("AUTOSTART_DEBUG", False)
        self.session_desktop = self._desktop_session()

    # ------------------------------------------------------------------ users
    @staticmethod
    def _home_of(user):
        try:
            return pwd.getpwnam(user).pw_dir
        except (KeyError, OSError):
            return os.path.expanduser("~")

    def human_users(self):
        """Login accounts that can own autostart entries: uid >= 1000,
        below the nobody range, with a real shell and a home directory.

        Used by the add flow to offer "run as root or as user" when the
        program itself runs with root permissions.
        """
        try:
            entries = pwd.getpwall()
        except OSError:
            return []
        dead_shells = ("nologin", "/bin/false", "/sbin/false", "/usr/bin/false")
        found = []
        for entry in entries:
            if entry.pw_uid < 1000 or entry.pw_uid >= 60000:
                continue
            if entry.pw_name in ("nobody", "nogroup"):
                continue
            shell = (entry.pw_shell or "").lower()
            if not shell or shell.endswith(dead_shells):
                continue
            if not entry.pw_dir or entry.pw_dir in ("/", "/nonexistent"):
                continue
            if entry.pw_name in found:
                continue
            found.append(entry.pw_name)
        found.sort()
        return found

    def retarget(self, user):
        """Point the user-scoped paths (desktop autostart, systemd user
        units, cron, per-user logs) at another account.

        Root creating an entry "as user X" calls this before the backend
        writes anything. The environment overrides of the invoking
        session are deliberately IGNORED here - they belong to whoever
        started the program, not to the target account.
        """
        self.target_user = user
        self.home = os.path.abspath(self._home_of(user))
        self.xdg_config_home = os.path.join(self.home, ".config")
        self.xdg_data_home = os.path.join(self.home, ".local", "share")
        self.xdg_state_home = os.path.join(self.home, ".local", "state")
        self.user_autostart = os.path.join(self.xdg_config_home, "autostart")
        self.systemd_user = os.path.join(self.xdg_config_home, "systemd", "user")
        self.log_user = os.path.join(self.xdg_state_home, "autostart-manager", "logs")

    def user_prefix(self):
        """Command prefix to act as the target user (used for crontab)."""
        if not self.is_root or self.target_user in ("root", self.invoking_user):
            return []
        if self.sudo:
            return [self.sudo, "-u", self.target_user, "--"]
        if self.runuser:
            return [self.runuser, "-u", self.target_user, "--"]
        return []

    def system_cron_user(self):
        return self.target_user

    # -------------------------------------------------------------- detection
    @staticmethod
    def _desktop_session():
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
        if desktop:
            return desktop
        if os.environ.get("WAYLAND_DISPLAY"):
            return "Wayland"
        if os.environ.get("DISPLAY"):
            return "X11"
        return ""

    def has_systemd(self):
        forced = _env("AUTOSTART_SYSTEMD")
        if forced is not None:
            return forced.strip().lower() in ("1", "true", "yes", "on")
        return bool(self.systemctl) and os.path.isdir("/run/systemd/system")

    def has_crontab(self):
        return bool(self.crontab)

    def has_user_systemd(self):
        return bool(self.systemctl) and self.has_systemd()

    # ----------------------------------------------------------- file helpers
    def target_uid_gid(self):
        try:
            record = pwd.getpwnam(self.target_user)
            return record.pw_uid, record.pw_gid
        except KeyError:
            return None

    def chown_target(self, path):
        if not self.is_root or self.target_user == "root":
            return
        ids = self.target_uid_gid()
        if not ids:
            return
        try:
            os.chown(path, ids[0], ids[1])
        except OSError:
            pass

    def ensure_user_dir(self, path, mode=0o755):
        """Create a directory inside the target user's home with its owner."""
        created = []
        probe = path
        while probe and not os.path.exists(probe) and probe.startswith(self.home):
            created.append(probe)
            probe = os.path.dirname(probe)
        made = self.ensure_dir(path, mode)
        if made or created:
            for item in reversed(created):
                self.chown_target(item)
        return made

    def ensure_dir(self, path, mode=0o755):
        if os.path.isdir(path):
            return False
        try:
            os.makedirs(path, mode)
            os.chmod(path, mode)
        except OSError as exc:
            raise ConfigError("Cannot create '%s': %s" % (path, exc))
        return True

    def log_dir_for_scope(self, scope):
        return self.log_system if scope == "system" else self.log_user

    def writable_path(self, path):
        """Best effort check whether this process may write to path/dir."""
        if os.path.exists(path):
            return os.access(path, os.W_OK)
        parent = os.path.dirname(path)
        while parent and not os.path.exists(parent):
            parent = os.path.dirname(parent)
        return bool(parent) and os.access(parent, os.W_OK)

    def describe(self):
        return {
            "target_user": self.target_user,
            "home": self.home,
            "is_root": self.is_root,
            "sudo_user": self.sudo_user or "",
            "desktop": self.session_desktop,
            "systemd": self.has_systemd(),
        }


def run(cmd, input_text=None, timeout=45):
    """Run a command and return (returncode, stdout, stderr)."""
    env = os.environ.copy()
    env.setdefault("LC_ALL", "C")
    env.setdefault("LANG", "C")
    try:
        proc = subprocess.run(
            cmd,
            input=input_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=timeout,
            env=env,
        )
    except FileNotFoundError:
        return 127, "", "command not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "command timed out: %s" % " ".join(cmd)
    except OSError as exc:
        return 126, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def atomic_write(path, text, mode=0o644):
    """Write a file atomically; raises OSError on failure."""
    directory = os.path.dirname(path) or "."
    if not os.path.isdir(directory):
        os.makedirs(directory, 0o755)
    tmp = os.path.join(directory, ".%s.tmp.%d" % (os.path.basename(path), os.getpid()))
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:
            pass
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)
    return path


def read_text(path):
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


# ---------------------------------------------------------------------------
#  START MODES (task 9, 2026-11-28)
# ---------------------------------------------------------------------------
#  Desktop entries of the Autostart Manager can start a GUI app
#  "normal", "minimized" or "headless" (no window). The Exec line then
#  calls THIS helper. The path can be overridden for tests or source
#  runs via AUTOSTART_MANAGER_LAUNCHER.
def _launcher_path():
    """Absolute path of the start-mode helper.

    Order: environment override, the installed standard paths (/usr and
    /usr/local packages) and finally the copy next to this package
    (source runs). If nothing exists the standard path is still returned
    - a freshly installed system will have it there."""
    override = os.environ.get("AUTOSTART_MANAGER_LAUNCHER")
    if override:
        return override
    beside = os.path.join(os.path.dirname(os.path.abspath(__file__)), "launch")
    for candidate in (
        "/usr/lib/autostart-manager/launch",
        "/usr/local/lib/autostart-manager/launch",
        beside,
    ):
        if os.path.isfile(candidate):
            return candidate
    return "/usr/lib/autostart-manager/launch"

LAUNCHER_PATH = _launcher_path()
LAUNCHER_MODES = ("normal", "minimized", "headless")
