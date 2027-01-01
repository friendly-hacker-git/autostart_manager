# Made with Open Code (AI) for the world
"""KDE Plasma session restore ("Sitzungswiederherstellung") check and switch.

Pure standard library. Never changes a user's ksmserverrc without an explicit
user choice (interactive answer or --disable). Safe to call as root via sudo:
always operates on cfg.home (the target user's home), never on root's ambient
XDG_CONFIG_HOME, and restores file ownership after every atomic write.
"""

import glob
import os
import shutil
import stat
import sys

from . import config, ui

GROUP = "General"
KEY = "loginMode"
EMPTY_SESSION = "emptySession"
DEFAULT_MODE = "restorePreviousLogout"
BACKUP_SUFFIX = ".autostart-manager.bak"

INSTALL_NOTICE_TEXT = (
    "Recommendation: turn off KDE Plasma's session restore\n"
    "(\"Sitzungswiederherstellung\") to avoid double starts:\n"
    "System Settings > Startup and Shutdown > Desktop Session\n"
    "(\"Arbeitsflächen-Sitzung\") -> \"Start with an empty session\"\n"
    "(\"Mit leerer Sitzung starten\").\n"
    "Why: Plasma's session restore starts programs that were open at logout\n"
    "on its own. It does not recognise Autostart Manager's entries and can\n"
    "start the same program a second time.\n"
    "You can let Autostart Manager do this for you:\n"
    "  interactive TUI prompt (asks when active):  autostart session-restore\n"
    "  turn off immediately:                       autostart session-restore --disable\n"
    "Or open Autostart Manager (GTK window): it asks once on first start and\n"
    "offers a 'Session restore' button."
)

NOTICE_LINES = [
    "KDE Plasma's session restore (\"Sitzungswiederherstellung\") restarts",
    "programs that were open at logout on its own. It does NOT recognise",
    "Autostart Manager's entries (autostart-manager-*.desktop) as already",
    "started and can therefore start the same program a second time",
    "(double starts).",
    "",
    "Recommendation: turn session restore off. This sets",
    "  [General]  loginMode=emptySession   in   ksmserverrc",
    "(same setting as: System Settings > Startup and Shutdown > Desktop",
    "Session / \"Arbeitsflächen-Sitzung\" -> \"Start with an empty session\" /",
    "\"Mit leerer Sitzung starten\").",
    "",
    "Before changing anything, the previous file is backed up next to",
    "ksmserverrc as 'ksmserverrc" + BACKUP_SUFFIX + "'.",
    "You can change your choice anytime with 'autostart session-restore'.",
]


def ksmserverrc_path(cfg):
    override = os.environ.get("AUTOSTART_KSMSERVERRC")
    if override:
        return os.path.abspath(override)
    if cfg.is_root or os.environ.get("AUTOSTART_HOME"):
        return os.path.join(cfg.home, ".config", "ksmserverrc")
    return os.path.join(cfg.xdg_config_home, "ksmserverrc")


def choice_path(cfg):
    return os.path.join(
        cfg.home, ".local", "state", "autostart-manager", "session-restore-choice"
    )


def read_login_mode(cfg):
    path = ksmserverrc_path(cfg)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return DEFAULT_MODE
    group = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            group = line[1:-1].strip()
            continue
        if group != GROUP or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == KEY:
            value = value.strip().strip('"')
            if value:
                return value
    return DEFAULT_MODE


def is_session_restore_active(cfg):
    return read_login_mode(cfg) != EMPTY_SESSION


def is_plasma_available():
    forced = os.environ.get("AUTOSTART_FORCE_PLASMA_SESSION")
    if forced is not None and forced != "":
        return forced.strip().lower() in ("1", "true", "yes", "on")
    if shutil.which("ksmserver") or shutil.which("plasma-fallback-session-restore"):
        return True
    patterns = (
        "/usr/lib*/libexec/plasma-fallback-session-restore",
        "/usr/lib/*/libexec/plasma-fallback-session-restore",
        "/usr/lib/*/libexec/kf5/plasma-fallback-session-restore",
        "/usr/libexec/plasma-fallback-session-restore",
    )
    for pattern in patterns:
        for candidate in glob.glob(pattern):
            if os.path.isfile(candidate):
                return True
    return False


def session_restore_relevant(cfg):
    desktop = (getattr(cfg, "session_desktop", "") or "").lower()
    return is_plasma_available() or "kde" in desktop or "plasma" in desktop


def _replace_general_login_mode(text, value):
    lines = text.splitlines()
    new_line = "%s=%s" % (KEY, value)
    header = "[%s]" % GROUP
    start = None
    for index, raw in enumerate(lines):
        if raw.strip() == header:
            start = index
            break
    if start is None:
        if lines and lines[-1].strip() != "":
            lines.append("")
        lines.append(header)
        lines.append(new_line)
        return "\n".join(lines) + "\n"
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].strip().startswith("["):
            end = index
            break
    for index in range(start + 1, end):
        stripped = lines[index].strip()
        if not stripped or stripped.startswith("#") or stripped.startswith(";"):
            continue
        if "=" in stripped and stripped.split("=", 1)[0].strip() == KEY:
            lines[index] = new_line
            return "\n".join(lines) + "\n"
    insert_at = end
    while insert_at > start + 1 and lines[insert_at - 1].strip() == "":
        insert_at -= 1
    lines.insert(insert_at, new_line)
    return "\n".join(lines) + "\n"


def _fix_owner(cfg, path, st):
    try:
        if os.geteuid() == 0:
            if st is not None:
                os.chown(path, st.st_uid, st.st_gid)
            else:
                cfg.chown_target(path)
        elif st is not None and os.geteuid() == st.st_uid:
            pass
    except OSError:
        if cfg is not None:
            cfg.chown_target(path)


def set_login_mode(cfg, value=EMPTY_SESSION):
    path = ksmserverrc_path(cfg)
    parent = os.path.dirname(path)
    cfg.ensure_user_dir(parent)
    exists = os.path.isfile(path)
    st = os.stat(path) if exists else None
    mode = stat.S_IMODE(st.st_mode) if st else 0o644
    old_text = config.read_text(path) if exists else ""
    backup_path = ""
    if exists:
        backup_path = path + BACKUP_SUFFIX
        try:
            b_st = os.stat(backup_path)
            b_mode = stat.S_IMODE(b_st.st_mode)
        except OSError:
            b_st = None
            b_mode = mode
        config.atomic_write(backup_path, old_text, b_mode)
        _fix_owner(cfg, backup_path, st if b_st is None else b_st)
    new_text = _replace_general_login_mode(old_text, value)
    config.atomic_write(path, new_text, mode)
    _fix_owner(cfg, path, st)
    return backup_path


def disable_session_restore(cfg):
    return set_login_mode(cfg, EMPTY_SESSION)


def read_choice(cfg):
    try:
        value = config.read_text(choice_path(cfg)).strip().splitlines()[0].strip().lower()
    except (OSError, IndexError):
        return None
    return value or None


def write_choice(cfg, value):
    path = choice_path(cfg)
    cfg.ensure_user_dir(os.path.dirname(path))
    st = os.stat(path) if os.path.exists(path) else None
    config.atomic_write(path, str(value).strip() + "\n", 0o644)
    _fix_owner(cfg, path, st)


def should_auto_prompt(cfg):
    if os.environ.get("AUTOSTART_HOME") or os.environ.get("AUTOSTART_SKIP_SESSION_PROMPT"):
        return False
    if cfg.is_root and cfg.target_user == "root" and not cfg.sudo_user:
        return False
    return (
        session_restore_relevant(cfg)
        and is_session_restore_active(cfg)
        and read_choice(cfg) is None
    )


def _apply_disable(cfg, ui_obj):
    backup = disable_session_restore(cfg)
    write_choice(cfg, "disabled")
    ui_obj.ok("Session restore turned off (loginMode=emptySession).")
    if backup:
        ui_obj.info("Backup of the previous configuration: %s" % backup)
    ui_obj.info("To turn it back on later: autostart session-restore --enable")


def _apply_keep(cfg, ui_obj):
    write_choice(cfg, "keep")
    if is_session_restore_active(cfg):
        ui_obj.warn("Session restore kept enabled - double starts can still occur.")
    else:
        ui_obj.info("Session restore stays off.")
    ui_obj.info("Change later anytime with: autostart session-restore")


def _apply_enable(cfg, ui_obj):
    backup = set_login_mode(cfg, DEFAULT_MODE)
    write_choice(cfg, "keep")
    ui_obj.ok(
        "Session restore re-enabled to Plasma default (loginMode=%s). "
        "Double starts can occur again." % DEFAULT_MODE
    )
    if backup:
        ui_obj.info("Backup of the previous configuration: %s" % backup)


def run_tui(cfg, ui_obj, disable=False, enable=False, keep=False, status_only=False,
            install_mode=False, interactive=None):
    ui_obj.blank()
    mode = read_login_mode(cfg)
    lines = list(NOTICE_LINES) + [""]
    if mode == EMPTY_SESSION:
        lines.append("Current state: OFF (loginMode=emptySession).")
    else:
        lines.append("Current state: ACTIVE (loginMode=%s)." % mode)
    if not session_restore_relevant(cfg):
        lines.append("Note: KDE Plasma's session restore component was not detected on this system.")
    if install_mode:
        lines.append("Shown during installation of Autostart Manager.")
    ui_obj.box("KDE Plasma session restore", lines)
    ui_obj.blank()

    if disable:
        _apply_disable(cfg, ui_obj)
        return 0
    if enable:
        _apply_enable(cfg, ui_obj)
        return 0
    if keep:
        _apply_keep(cfg, ui_obj)
        return 0
    if status_only:
        if mode == EMPTY_SESSION:
            ui_obj.info("Session restore is already off. To re-enable it: autostart session-restore --enable")
        else:
            ui_obj.info("Turn off automatically:  autostart session-restore --disable")
        ui_obj.info("Interactive prompt:       autostart session-restore")
        return 0

    if interactive is None:
        can_ask = bool(getattr(ui_obj, "out_is_tty", False) and sys.stdin.isatty())
    else:
        can_ask = bool(interactive)

    if is_session_restore_active(cfg) and can_ask:
        ui_obj.write("  1) Turn off session restore automatically (recommended)")
        ui_obj.write("  2) Keep session restore enabled (accept possible double starts)")
        ui_obj.blank()
        try:
            choice = ui_obj.choose(
                "Your choice (1 or 2)",
                [("1", "Turn off session restore", True), ("2", "Keep session restore", True)],
                default="1",
            )
        except ui.ExitRequested:
            ui_obj.info("Input ended - no change made.")
            return 0
        if choice == "1":
            _apply_disable(cfg, ui_obj)
        else:
            _apply_keep(cfg, ui_obj)
        return 0

    if mode == EMPTY_SESSION:
        ui_obj.info("Nothing to change. To re-enable it: autostart session-restore --enable")
    else:
        ui_obj.warn("Session restore is active; no interactive terminal here - nothing was changed.")
        ui_obj.info("Turn it off automatically:  autostart session-restore --disable")
        ui_obj.info("Or run the interactive prompt:  autostart session-restore")
    return 0


def maybe_first_run_tui(cfg, ui_obj):
    if not should_auto_prompt(cfg):
        return
    if not (getattr(ui_obj, "out_is_tty", False) and sys.stdin.isatty()):
        return
    try:
        run_tui(cfg, ui_obj)
    except (ui.ExitRequested, KeyboardInterrupt):
        ui_obj.blank()
        ui_obj.info("Session restore left unchanged.")
