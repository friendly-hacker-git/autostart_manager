# Made with Open Code (AI) for the world
"""Autostart mechanisms.

Supported sources
-----------------
xdg            ~/.config/autostart/*.desktop (KDE / GNOME / XFCE login autostart)
systemd-system /etc/systemd/system/*.service (boot, headless servers)
systemd-user   ~/.config/systemd/user/*.service (login, needs lingering for boot)
cron           @reboot lines in the user crontab
rclocal        /etc/rc.local (classic Raspberry Pi method)
initd          /etc/init.d + update-rc.d (legacy SysV method)

Every write path is explicit, every external entry stays marked as external so
the program never silently deletes a file it did not create.
"""

import glob
import os
import re
import shlex
import stat
import time

from . import config as cfgmod
from . import model
from .config import ConfigError, atomic_write, read_text, run

MARKER = cfgmod.MARKER
UNIT_PREFIX = cfgmod.UNIT_PREFIX
CRON_MARKER = "# autostart-manager:"
CRON_OFF = "#AM-OFF# "
RC_BEGIN = "# BEGIN autostart-manager:"
RC_END = "# END autostart-manager:"
INIT_MARKER = "# Managed by Autostart Manager"
FIELD_CODE = re.compile(r"%[fFuUdDnNickvm]")


class BackendError(Exception):
    pass


class AddSpec(object):
    def __init__(self, name, argv, workdir=None, description="", mode="normal"):
        self.name = name
        self.argv = list(argv)
        self.workdir = workdir or ""
        self.description = description or ""
        # Start mode (task 9): "normal", "minimized" or "headless" -
        # only meaningful for desktop (XDG) entries, see add_xdg().
        self.mode = mode if mode in cfgmod.LAUNCHER_MODES else "normal"
        self.command = join_command(self.argv)


def join_command(tokens):
    return " ".join(shlex.quote(str(token)) for token in tokens)


def _say(ui, message):
    if ui is not None:
        ui.step(message)


def _ok(ui, message):
    if ui is not None:
        ui.ok(message)


def _warn(ui, message):
    if ui is not None:
        ui.warn(message)


# --------------------------------------------------------------------- quoting
def desktop_quote(token):
    token = str(token).replace("\n", " ").replace("\r", " ")
    token = token.replace("\\", "\\\\").replace('"', '\\"')
    token = token.replace("`", "\\`").replace("$", "\\$")
    token = token.replace("%", "%%")
    return '"' + token + '"'


def desktop_exec(tokens):
    return " ".join(desktop_quote(token) for token in tokens)


def systemd_quote(token):
    token = str(token).replace("\n", " ").replace("\r", " ")
    if re.match(r"^[A-Za-z0-9_./:@+-]+$", token):
        return token.replace("%", "%%")
    token = token.replace("\\", "\\\\").replace('"', '\\"')
    token = token.replace("$", "$$").replace("%", "%%")
    return '"' + token + '"'


def cron_command(tokens):
    text = join_command(tokens)
    return text.replace("%", "\\%")


def shell_quote(text):
    return shlex.quote(str(text))


# ------------------------------------------------------------------ generic io
def _read_optional(path):
    try:
        return read_text(path)
    except OSError:
        return ""


def _unique_slug(existing, base):
    candidate = base or "entry"
    if candidate not in existing:
        return candidate
    index = 2
    while "%s-%d" % (candidate, index) in existing:
        index += 1
    return "%s-%d" % (candidate, index)


def _mode(path):
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except OSError:
        return 0o644


def _marker_present(text):
    return (
        "X-Autostart-Manager=" in text
        or MARKER in text
        or INIT_MARKER in text
    )


# ------------------------------------------------------------------- xdg files
def _desktop_unescape(value):
    return (
        value.replace("\\\\", "\0")
        .replace("\\s", " ")
        .replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace("\\r", "\r")
        .replace("\0", "\\")
    )


def parse_desktop_file(path):
    data = {}
    section = ""
    try:
        text = read_text(path)
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if section != "Desktop Entry" or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = _desktop_unescape(value.strip())
    if not data:
        return None
    if data.get("Type", "Application") not in ("Application", ""):
        return None
    return data


def _desktop_entry(path, scope, cfg):
    data = parse_desktop_file(path)
    if data is None:
        return None
    raw_exec = FIELD_CODE.sub("", data.get("Exec", "")).replace("%%", "%").strip()
    if not raw_exec:
        raw_exec = FIELD_CODE.sub("", data.get("TryExec", "")).replace("%%", "%").strip()
    exec_tokens = model.split_command(raw_exec)
    # Entries of the Autostart Manager with a START MODE wrap their real
    # command inside the launch helper ("... --mode X -- real command").
    # The manager unwraps them again so every analysis, edit and display
    # keeps working with the REAL command.
    mode = data.get("X-Autostart-Manager-Mode", "").strip().lower()
    if exec_tokens and exec_tokens[0] == cfgmod.LAUNCHER_PATH:
        inner = exec_tokens
        if "--" in inner:
            inner = inner[inner.index("--") + 1:]
        else:
            inner = inner[1:]
        if inner:
            exec_tokens = inner
            if not mode:
                # older entries carried the mode inside the command only
                for offset, token in enumerate(exec_tokens):
                    if token == "--mode" and offset + 1 < len(exec_tokens):
                        mode = exec_tokens[offset + 1].strip().lower()
                        break
    if mode not in cfgmod.LAUNCHER_MODES:
        mode = ""
    exec_line = join_command(exec_tokens) if exec_tokens else raw_exec
    name = data.get("Name") or os.path.basename(path)
    managed = data.get("X-Autostart-Manager", "").lower() in ("1", "true", "yes")
    hidden = data.get("Hidden", "").lower() == "true"
    gnome_off = data.get("X-GNOME-Autostart-enabled", "").lower() == "false"
    enabled = not hidden and not gnome_off
    notes = []
    if hidden:
        notes.append("Hidden=true")
    if gnome_off:
        notes.append("X-GNOME-Autostart-enabled=false")
    seed = "xdg|%s|%s" % (scope, os.path.realpath(path))
    entry = model.Entry(
        "xdg",
        name,
        exec_line,
        path,
        scope=scope,
        user=(cfg.target_user if scope == "user" else "root"),
        enabled=enabled,
        managed=managed,
        raw_command=data.get("Exec", ""),
        detail="Desktop entry" + (" (system wide)" if scope == "system" else ""),
        notes=notes + (["start mode: %s" % mode] if mode else []),
        target=exec_line,
    )
    entry.mode = mode or "normal"
    entry._seed = seed
    return entry


def _defuse_disabled_backups(directory):
    """Repairs backups from older versions: renamed-away external
    entries (".disabled-by-autostart-manager-*") still started at login
    on systemd systems, because the xdg-autostart generator and Plasma's
    ksmserver ignore the missing ".desktop" suffix. Every such file gets
    Hidden=true written into it - exactly the state the user chose when
    removing the entry. Files that cannot be written (permissions) are
    left untouched."""
    try:
        names = os.listdir(directory)
    except OSError:
        return
    for name in names:
        if ".disabled-by-autostart-manager-" not in name:
            continue
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        try:
            if 'Hidden=true' in read_text(path):
                continue
            set_desktop_enabled(path, False)
        except OSError:
            continue


def scan_xdg(cfg, include_external=False):
    entries = []
    for directory, scope in (
        (cfg.user_autostart, "user"),
        (cfg.system_autostart, "system"),
    ):
        if not os.path.isdir(directory):
            continue
        _defuse_disabled_backups(directory)
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            if not name.endswith(".desktop"):
                continue
            path = os.path.join(directory, name)
            if not os.path.isfile(path):
                continue
            entry = _desktop_entry(path, scope, cfg)
            if entry is None:
                continue
            if scope == "system" and not entry.managed and not include_external:
                # System-wide third party autostart entries are noise; the
                # default view lists the user's own entries plus ours.
                continue
            entries.append(entry)
    return entries


def set_desktop_enabled(path, enabled):
    """Enable or disable a desktop entry without touching anything else."""
    text = read_text(path)
    lines = text.splitlines()
    value = "true" if enabled else "false"
    hidden_value = "false" if enabled else "true"
    has_group = any(line.strip().lower() == "[desktop entry]" for line in lines)
    has_gnome_key = any(
        line.strip().lower().startswith("x-gnome-autostart-enabled=")
        for line in lines
    )
    out = []
    section = ""
    in_entry = False
    hidden_done = False
    gnome_done = False

    def flush_missing():
        if in_entry and not hidden_done:
            out.append("Hidden=" + hidden_value)
        if in_entry and has_gnome_key and not gnome_done:
            out.append("X-GNOME-Autostart-enabled=" + value)

    if not has_group:
        out.extend(
            [
                "[Desktop Entry]",
                "Hidden=" + hidden_value,
                "X-GNOME-Autostart-enabled=" + value,
                "",
            ]
        )
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_entry:
                flush_missing()
            section = stripped[1:-1].strip()
            in_entry = section == "Desktop Entry"
            hidden_done = False
            gnome_done = False
            out.append(line)
            continue
        if in_entry:
            lowered = stripped.lower()
            if lowered.startswith("hidden="):
                out.append("Hidden=" + hidden_value)
                hidden_done = True
                continue
            if lowered.startswith("x-gnome-autostart-enabled="):
                out.append("X-GNOME-Autostart-enabled=" + value)
                gnome_done = True
                continue
        out.append(line)
    if in_entry:
        flush_missing()
    atomic_write(path, "\n".join(out).rstrip("\n") + "\n", _mode(path))


def add_xdg(cfg, spec, ui=None):
    cfg.ensure_user_dir(cfg.user_autostart, 0o755)
    existing = set()
    try:
        for name in os.listdir(cfg.user_autostart):
            if name.endswith(".desktop"):
                existing.add(name[:-8])
    except OSError:
        pass
    slug = _unique_slug(existing, cfgmod.SERVICE_PREFIX + model.slugify(spec.name))
    path = os.path.join(cfg.user_autostart, slug + ".desktop")
    _say(ui, "Creating desktop entry: %s" % path)
    exec_tokens = list(spec.argv)
    if spec.mode != "normal":
        # Start mode active: the Exec line calls our launch helper with
        # the mode flag, the real command travels behind "--". A manual
        # start of the same app by the user stays completely untouched.
        exec_tokens = [cfgmod.LAUNCHER_PATH, "--mode", spec.mode, "--"] + exec_tokens
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Name=" + spec.name,
        "Comment=Added by Autostart Manager",
        "Exec=" + desktop_exec(exec_tokens),
    ]
    if spec.mode != "normal":
        lines.append("X-Autostart-Manager-Mode=" + spec.mode)
    if spec.workdir:
        lines.append("Path=" + spec.workdir)
    lines += [
        "Terminal=false",
        "X-GNOME-Autostart-enabled=true",
        "X-KDE-autostart-after=panel",
        "X-Autostart-Manager=true",
        "",
    ]
    atomic_write(path, "\n".join(lines), 0o644)
    cfg.chown_target(path)
    _ok(ui, "Desktop entry written")
    return path, slug


def remove_xdg(cfg, entry, ui=None):
    path = entry.path
    if not os.path.exists(path):
        raise BackendError("Entry file no longer exists: %s" % path)
    if entry.scope == "system" and not cfg.is_root:
        raise BackendError(
            "This is a system-wide entry. Run the program with sudo to remove it."
        )
    if not cfg.writable_path(path):
        raise BackendError("No permission to remove %s" % path)
    if not entry.managed:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = path + ".disabled-by-autostart-manager-" + stamp
        _say(ui, "External entry: moving it out of the autostart folder")
        try:
            os.replace(path, backup)
        except OSError as exc:
            raise BackendError("Cannot move %s: %s" % (path, exc))
        # Renaming alone does NOT defuse the entry: the systemd
        # xdg-autostart-generator and Plasma's ksmserver started such
        # renamed files anyway (proven on Ubuntu 26.04 / Plasma 6 - a
        # "removed" RustDesk entry kept starting at every login and even
        # double-started). Hidden=true switches the file off for BOTH
        # starters; the backup stays for manual restoration (rename it
        # back, the entry then shows up as disabled and can be enabled
        # again from the manager).
        try:
            set_desktop_enabled(backup, False)
        except OSError:
            pass
        _ok(ui, "External desktop entry disabled (kept at %s)" % backup)
        return
    _say(ui, "Deleting %s" % path)
    os.unlink(path)
    _ok(ui, "Desktop entry removed")


def enable_xdg(cfg, entry, enabled, ui=None):
    if entry.scope == "system" and not cfg.is_root:
        raise BackendError("System-wide entry: run with sudo to change it.")
    if not cfg.writable_path(entry.path):
        raise BackendError("No permission to edit %s" % entry.path)
    _say(ui, "%s desktop entry" % ("Enabling" if enabled else "Disabling"))
    set_desktop_enabled(entry.path, enabled)
    _ok(ui, "Desktop entry %s" % ("enabled" if enabled else "disabled"))


# ------------------------------------------------------------------- systemd
def _unit_dir(cfg, scope):
    return cfg.systemd_system if scope == "system" else cfg.systemd_user


def _wants_units(cfg, scope):
    unit_dir = _unit_dir(cfg, scope)
    result = {}
    if not os.path.isdir(unit_dir):
        return result
    for wants in glob.glob(os.path.join(unit_dir, "*.wants")):
        for link in glob.glob(os.path.join(wants, "*.service")):
            name = os.path.basename(link)
            real = os.path.realpath(link)
            result.setdefault(name, real)
    return result


def _parse_unit(path):
    text = _read_optional(path)
    data = {}
    key = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            key = ""
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            if k in ("ExecStart", "Description", "User", "WorkingDirectory"):
                data.setdefault(k, v.strip())
    data["_text"] = text
    return data


def _unit_exec(command):
    parts = command.strip().split(None, 1)
    head = parts[0]
    rest = parts[1] if len(parts) > 1 else ""
    head = head.lstrip("@-+!:")
    if "/" in head:
        return head + ((" " + rest) if rest else "")
    return command.strip()


def _systemd_entry(path, scope, enabled, unit_name):
    data = _parse_unit(path)
    exec_line = _unit_exec(data.get("ExecStart", ""))
    name = data.get("Description") or os.path.basename(path)
    for prefix in ("Autostart: ", "autostart: "):
        if name.startswith(prefix):
            name = name[len(prefix):]
    text = data.get("_text", "")
    managed = "X-Autostart-Manager=1" in text or MARKER in text
    entry = model.Entry(
        "systemd-" + scope,
        name,
        exec_line,
        path,
        scope=scope,
        user=data.get("User", ""),
        enabled=enabled,
        managed=managed,
        raw_command=data.get("ExecStart", ""),
        detail="Unit file " + os.path.basename(path),
        unit=unit_name,
        target=exec_line,
    )
    entry._seed = "systemd|%s|%s" % (scope, os.path.realpath(path))
    return entry


def scan_systemd(cfg, scope, include_external=False):
    unit_dir = _unit_dir(cfg, scope)
    enabled_units = _wants_units(cfg, scope)
    entries = []
    seen = set()
    if os.path.isdir(unit_dir):
        try:
            names = sorted(os.listdir(unit_dir))
        except OSError:
            names = []
        for name in names:
            if not name.endswith(".service"):
                continue
            path = os.path.join(unit_dir, name)
            if not os.path.exists(path):
                continue
            text = _read_optional(path)
            managed = "X-Autostart-Manager=1" in text or MARKER in text
            if not managed and not include_external:
                continue
            if not managed and name not in enabled_units:
                continue
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            enabled = name in enabled_units or real in enabled_units.values()
            entries.append(_systemd_entry(path, scope, enabled, name))
    if include_external:
        for unit_name, path in sorted(enabled_units.items()):
            real = os.path.realpath(path)
            if real in seen or not os.path.exists(real):
                continue
            seen.add(real)
            entries.append(_systemd_entry(real, scope, True, unit_name))
    return entries


def _unit_path(cfg, scope, slug):
    return os.path.join(_unit_dir(cfg, scope), UNIT_PREFIX + slug + ".service")


def _systemctl(cfg, scope, args, timeout=45):
    if not cfg.systemctl:
        raise BackendError("systemctl was not found on this system.")
    cmd = [cfg.systemctl]
    if scope == "user":
        cmd.append("--user")
    cmd.extend(args)
    rc, out, err = run(cmd, timeout=timeout)
    return rc, out, err


def _user_direct(cfg, scope):
    """Root writing another user's unit: edit the wants link directly.

    Calling ``systemctl --user`` as root would talk to root's user manager,
    not the target user's.  At the next login systemd reads the link itself.
    """
    return scope == "user" and cfg.is_root and cfg.target_user != "root"


def _user_wants_link(cfg, unit_name):
    return os.path.join(cfg.systemd_user, "default.target.wants", unit_name)


def _enable_user_link(cfg, unit_name, ui=None):
    link = _user_wants_link(cfg, unit_name)
    cfg.ensure_user_dir(os.path.dirname(link), 0o755)
    try:
        if os.path.lexists(link):
            os.unlink(link)
        os.symlink(os.path.join("..", unit_name), link)
    except OSError as exc:
        raise BackendError("Cannot create %s: %s" % (link, exc))
    _ok(ui, "Service enabled for the next login")


def _disable_user_link(cfg, unit_name, ui=None):
    link = _user_wants_link(cfg, unit_name)
    try:
        if os.path.lexists(link):
            os.unlink(link)
    except OSError as exc:
        raise BackendError("Cannot remove %s: %s" % (link, exc))
    _ok(ui, "Service disabled")


def _daemon_reload(cfg, scope, ui=None):
    _say(ui, "Reloading the %s systemd manager" % scope)
    rc, out, err = _systemctl(cfg, scope, ["daemon-reload"])
    if rc != 0:
        raise BackendError(
            "systemctl daemon-reload failed: %s" % (err.strip() or out.strip())
        )


def add_systemd(cfg, scope, spec, ui=None):
    if scope == "system" and not cfg.is_root:
        raise BackendError(
            "A system service needs administrator rights. Run the program "
            "with sudo, or choose cron / desktop autostart instead."
        )
    if not cfg.systemctl:
        raise BackendError("systemd is not available (systemctl missing).")
    unit_dir = _unit_dir(cfg, scope)
    if scope == "user":
        cfg.ensure_user_dir(unit_dir, 0o755)
    else:
        cfg.ensure_dir(unit_dir, 0o755)
    existing = set()
    if os.path.isdir(unit_dir):
        for name in os.listdir(unit_dir):
            if name.startswith(UNIT_PREFIX) and name.endswith(".service"):
                existing.add(name[len(UNIT_PREFIX):-8])
    slug = _unique_slug(existing, model.slugify(spec.name))
    path = _unit_path(cfg, scope, slug)
    unit_name = UNIT_PREFIX + slug + ".service"

    lines = [
        "[Unit]",
        "Description=Autostart: " + spec.name.replace("\n", " ").replace("\r", " "),
    ]
    if scope == "system":
        lines.append("After=network.target")
    lines += [
        "# X-Autostart-Manager=1",
        "",
        "[Service]",
        "Type=simple",
    ]
    if scope == "system":
        if cfg.target_user and cfg.target_user != "root":
            lines.append("User=" + cfg.target_user)
        lines.append("Environment=HOME=" + systemd_quote(cfg.home))
        lines.append(
            "Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        )
    if spec.workdir:
        lines.append("WorkingDirectory=" + systemd_quote(spec.workdir))
    lines += [
        "ExecStart=" + " ".join(systemd_quote(t) for t in spec.argv),
        "Restart=no",
        "StandardOutput=journal",
        "StandardError=journal",
        "",
        "[Install]",
        "WantedBy=default.target" if scope == "user" else "WantedBy=multi-user.target",
        "",
    ]
    _say(ui, "Writing unit file: %s" % path)
    atomic_write(path, "\n".join(lines), 0o644)
    if scope == "user":
        cfg.chown_target(path)
    _ok(ui, "Unit file written")
    if _user_direct(cfg, scope):
        _say(ui, "Creating the autostart link for %s" % cfg.target_user)
        _enable_user_link(cfg, unit_name, ui)
    else:
        _daemon_reload(cfg, scope, ui)
        _say(ui, "Enabling %s" % unit_name)
        rc, out, err = _systemctl(cfg, scope, ["enable", unit_name])
        if rc != 0:
            raise BackendError(
                "systemctl enable failed: %s" % (err.strip() or out.strip())
            )
        _ok(ui, "Service enabled for the next boot")

    if scope == "user":
        linger = user_linger(cfg)
        if linger is False:
            _warn(
                ui,
                "User services only start at boot when lingering is enabled. "
                "Run: sudo loginctl enable-linger %s" % cfg.target_user,
            )
    return path, unit_name


def remove_systemd(cfg, entry, ui=None):
    scope = entry.scope
    if scope == "system" and not cfg.is_root:
        raise BackendError("System service: run the program with sudo to remove it.")
    _say(ui, "Disabling %s" % entry.unit)
    if _user_direct(cfg, scope):
        _disable_user_link(cfg, entry.unit, ui)
    else:
        rc, out, err = _systemctl(cfg, scope, ["disable", entry.unit])
        if rc != 0:
            _warn(ui, "systemctl disable reported: %s" % (err.strip() or out.strip()))
        else:
            _ok(ui, "Service disabled")
    path = entry.path
    unit_dir = os.path.realpath(_unit_dir(cfg, scope))
    real = os.path.realpath(path)
    if entry.managed and real.startswith(unit_dir + os.sep):
        _say(ui, "Deleting unit file: %s" % path)
        try:
            os.unlink(path)
        except OSError as exc:
            raise BackendError("Cannot delete %s: %s" % (path, exc))
        _ok(ui, "Unit file removed")
    else:
        _warn(ui, "Unit file was not created by this tool and is left in place.")
    if not _user_direct(cfg, scope):
        _daemon_reload(cfg, scope, ui)


def enable_systemd(cfg, entry, enabled, ui=None):
    if entry.scope == "system" and not cfg.is_root:
        raise BackendError("System service: run the program with sudo to change it.")
    if _user_direct(cfg, entry.scope):
        if enabled:
            _say(ui, "Enabling %s" % entry.unit)
            _enable_user_link(cfg, entry.unit, ui)
        else:
            _say(ui, "Disabling %s" % entry.unit)
            _disable_user_link(cfg, entry.unit, ui)
        return
    action = "enable" if enabled else "disable"
    _say(ui, "%s %s" % (action.capitalize() + "ing", entry.unit))
    rc, out, err = _systemctl(cfg, entry.scope, [action, entry.unit])
    if rc != 0:
        raise BackendError(
            "systemctl %s failed: %s" % (action, err.strip() or out.strip())
        )
    _ok(ui, "Service %s" % ("enabled" if enabled else "disabled"))


def user_linger(cfg):
    if not cfg.loginctl:
        return None
    rc, out, err = run([cfg.loginctl, "show-user", cfg.target_user, "-p", "Linger"])
    if rc != 0:
        return None
    return "Linger=yes" in out


def user_linger_hint(cfg):
    if cfg.is_root:
        return "Run: loginctl enable-linger %s" % cfg.target_user
    return "Run: sudo loginctl enable-linger %s" % cfg.target_user


# ---------------------------------------------------------------------- cron
def _cron_call(cfg, args, input_text=None):
    if not cfg.crontab:
        raise BackendError("crontab was not found. Install cron or choose systemd.")
    prefix = list(cfg.user_prefix())
    if cfg.is_root and cfg.target_user != "root" and not prefix:
        raise BackendError(
            "Cannot edit the crontab of %s as root without sudo or runuser."
            % cfg.target_user
        )
    cmd = prefix + [cfg.crontab] + list(args)
    rc, out, err = run(cmd, input_text=input_text)
    return rc, out, err


def _cron_read(cfg):
    rc, out, err = _cron_call(cfg, ["-l"])
    if rc == 0:
        return out
    combined = (out + " " + err).lower()
    if rc == 1 and ("no crontab" in combined or not err.strip()):
        return ""
    raise BackendError("Cannot read the crontab: %s" % (err.strip() or out.strip()))


def _cron_write(cfg, text):
    if text and not text.endswith("\n"):
        text += "\n"
    rc, out, err = _cron_call(cfg, ["-"], input_text=text)
    if rc != 0:
        raise BackendError("Cannot write the crontab: %s" % (err.strip() or out.strip()))


def _cron_parse_line(cfg, line, index):
    enabled = True
    working = line
    if working.startswith(CRON_OFF):
        enabled = False
        working = working[len(CRON_OFF):]
    marker = re.search(re.escape(CRON_MARKER) + r"([^\s]+)(?:\s+(.*))?$", working)
    slug = ""
    name = ""
    command_part = working
    if marker:
        slug = marker.group(1)
        name = (marker.group(2) or "").strip()
        command_part = working[: marker.start()].strip()
    if not re.match(r"^@reboot\b", command_part):
        if not marker:
            return None
    command = re.sub(r"^@reboot\s+", "", command_part, count=1).strip()
    if not command:
        return None
    display = model.clean_command(command)
    if not name:
        tokens = model.split_command(display)
        name = os.path.basename(tokens[0]) if tokens else "cron entry"
        if name.startswith("cd"):
            name = "cron entry"
    managed = bool(marker)
    seed = (
        "cron|%s|%s" % ("managed", slug)
        if managed
        else "cron|%s|%s" % ("external", model.make_id(working))
    )
    return model.Entry(
        "cron",
        name,
        display,
        "crontab",
        scope="user",
        user=cfg.target_user,
        enabled=enabled,
        managed=managed,
        raw_command=command,
        detail="crontab @reboot line",
        line_key=slug if managed else model.make_id(working),
        target=display,
    ), seed


def scan_cron(cfg, include_external=False):
    try:
        text = _cron_read(cfg)
    except BackendError:
        return []
    entries = []
    for index, line in enumerate(text.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        parsed = _cron_parse_line(cfg, stripped, index)
        if not parsed:
            continue
        entry, seed = parsed
        if not entry.managed and not include_external:
            # @reboot lines are rare and clearly part of the autostart, so we
            # show them by default.  The flag is kept for future filtering.
            pass
        entry._seed = seed
        entries.append(entry)
    return entries


def add_cron(cfg, spec, ui=None):
    if not cfg.crontab:
        raise BackendError("crontab was not found. Install cron or choose systemd.")
    current = _cron_read(cfg)
    existing = set()
    for line in current.splitlines():
        match = re.search(re.escape(CRON_MARKER) + r"([^\s]+)", line)
        if match:
            existing.add(match.group(1))
    slug = _unique_slug(existing, model.slugify(spec.name))
    command = cron_command(spec.argv)
    if spec.workdir and spec.workdir != cfg.home:
        command = "cd %s && %s" % (
            shell_quote(spec.workdir).replace("%", "\\%"),
            command,
        )
    log_dir = cfg.log_user
    try:
        cfg.ensure_user_dir(log_dir, 0o755)
        command += " >> %s 2>&1" % shell_quote(
            os.path.join(log_dir, slug + ".log")
        ).replace("%", "\\%")
    except (ConfigError, OSError):
        pass
    line = "@reboot %s %s%s %s" % (command, CRON_MARKER, slug, spec.name.replace("\n", " "))
    _say(ui, "Appending @reboot line to the crontab")
    text = current
    if text and not text.endswith("\n"):
        text += "\n"
    text += line + "\n"
    _cron_write(cfg, text)
    _ok(ui, "crontab saved")
    parsed = _cron_parse_line(cfg, line, 0)
    entry = parsed[0] if parsed else None
    if entry:
        entry._seed = "cron|managed|%s" % slug
    return entry


def _cron_rewrite(cfg, matcher, transform, ui=None):
    current = _cron_read(cfg)
    out = []
    changed = False
    for line in current.splitlines():
        stripped = line.strip()
        parsed = _cron_parse_line(cfg, stripped, 0) if stripped else None
        if parsed and matcher(parsed[0]):
            new_line = transform(line)
            if new_line is None:
                changed = True
                continue
            if new_line != line:
                changed = True
            out.append(new_line)
        else:
            out.append(line)
    if not changed:
        raise BackendError("The crontab entry was not found (it may have changed).")
    _cron_write(cfg, "\n".join(out) + ("\n" if out else ""))
    _ok(ui, "crontab saved")


def remove_cron(cfg, entry, ui=None):
    def matcher(candidate):
        return candidate.line_key == entry.line_key and candidate.managed == entry.managed

    if entry.managed:
        _say(ui, "Removing the @reboot line from the crontab")
        _cron_rewrite(cfg, matcher, lambda line: None, ui)
        return

    def comment_out(line):
        return "# Removed by Autostart Manager: " + line.strip()

    _say(ui, "Commenting out the external @reboot line")
    _cron_rewrite(cfg, matcher, comment_out, ui)


def enable_cron(cfg, entry, enabled, ui=None):
    def matcher(candidate):
        return candidate.line_key == entry.line_key and candidate.managed == entry.managed

    def transform(line):
        plain = line.strip()
        indent = line[: len(line) - len(line.lstrip())]
        if enabled:
            if plain.startswith(CRON_OFF):
                plain = plain[len(CRON_OFF):]
        elif not plain.startswith(CRON_OFF):
            plain = CRON_OFF + plain
        return indent + plain

    _say(ui, "%s crontab entry" % ("Enabling" if enabled else "Disabling"))
    _cron_rewrite(cfg, matcher, transform, ui)


# ------------------------------------------------------------------- rc.local
def _parse_rclocal(cfg, text):
    """Return entries for every managed block."""
    lines = text.splitlines()
    entries = []
    index = 0
    while index < len(lines):
        line = lines[index]
        match = re.match(re.escape(RC_BEGIN) + r"([^\s]+)(?:\s+(.*))?$", line.strip())
        if not match:
            index += 1
            continue
        slug = match.group(1)
        name = (match.group(2) or "").strip()
        start = index
        command = ""
        enabled = True
        cursor = index + 1
        while cursor < len(lines) and not lines[cursor].strip().startswith(RC_END):
            body = lines[cursor].strip()
            if body.startswith(CRON_OFF):
                enabled = False
                command = body[len(CRON_OFF):].strip()
            elif body and not body.startswith("#"):
                enabled = True
                command = body
            cursor += 1
        if not name:
            tokens = model.split_command(command)
            name = os.path.basename(tokens[0]) if tokens else slug
        display = model.clean_command(command)
        entry = model.Entry(
            "rclocal",
            name,
            display,
            cfg.rc_local,
            scope="system",
            user="root",
            enabled=enabled,
            managed=True,
            raw_command=command,
            detail="/etc/rc.local block",
            line_key=slug,
            target=display,
        )
        entry._seed = "rclocal|%s" % slug
        entry._start = start
        entry._end = cursor
        entries.append(entry)
        index = cursor + 1
    return entries


def scan_rclocal(cfg, include_external=False):
    if not os.path.exists(cfg.rc_local):
        return []
    try:
        text = read_text(cfg.rc_local)
    except OSError:
        return []
    entries = _parse_rclocal(cfg, text)
    if include_external:
        managed_lines = set()
        for entry in entries:
            managed_lines.update(range(entry._start, entry._end + 1))
        for index, line in enumerate(text.splitlines()):
            if index in managed_lines:
                continue
            stripped = line.strip()
            if not stripped:
                continue
            enabled = True
            body = stripped
            if body.startswith(CRON_OFF):
                enabled = False
                body = body[len(CRON_OFF):].strip()
            elif body.startswith("#") or body.startswith("exit") or body.startswith("#!/"):
                continue
            if not body:
                continue
            display = model.clean_command(body)
            tokens = model.split_command(display)
            name = os.path.basename(tokens[0]) if tokens else "rc.local line"
            entry = model.Entry(
                "rclocal",
                name,
                display,
                cfg.rc_local,
                scope="system",
                user="root",
                enabled=enabled,
                managed=False,
                raw_command=body,
                detail="external rc.local line",
                line_key="external-%s" % model.make_id(body),
                target=display,
            )
            entry._line = body
            entry._seed = "rclocal|external|%s" % model.make_id(body)
            entries.append(entry)
    return entries


def _rclocal_template():
    return (
        "#!/bin/sh -e\n"
        "#\n"
        "# rc.local - executed at the end of each multiuser runlevel.\n"
        "# Managed blocks are added by Autostart Manager.\n"
        "#\n"
        "exit 0\n"
    )


def add_rclocal(cfg, spec, ui=None):
    if not cfg.is_root:
        raise BackendError(
            "/etc/rc.local needs administrator rights. Run with sudo or choose cron."
        )
    if os.path.exists(cfg.rc_local):
        text = read_text(cfg.rc_local)
        mode = _mode(cfg.rc_local)
    else:
        text = _rclocal_template()
        mode = 0o755
    entries = _parse_rclocal(cfg, text)
    existing = set(entry.line_key for entry in entries)
    slug = _unique_slug(existing, model.slugify(spec.name))
    cfg.ensure_dir(cfg.log_system, 0o755)
    command = join_command(spec.argv)
    if spec.workdir and spec.workdir != cfg.home:
        command = "cd %s && %s" % (shell_quote(spec.workdir), command)
    command += " >> %s 2>&1 &" % shell_quote(
        os.path.join(cfg.log_system, slug + ".log")
    )
    block = [
        "%s%s %s" % (RC_BEGIN, slug, spec.name.replace("\n", " ")),
        command,
        "%s%s" % (RC_END, slug),
    ]
    lines = text.splitlines()
    insert_at = len(lines)
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].strip() == "exit 0":
            insert_at = index
            break
    lines[insert_at:insert_at] = block
    new_text = "\n".join(lines).rstrip("\n") + "\n"
    _say(ui, "Writing %s" % cfg.rc_local)
    atomic_write(cfg.rc_local, new_text, mode | 0o755)
    _ok(ui, "rc.local updated")
    return slug


def remove_rclocal(cfg, entry, ui=None):
    if not cfg.is_root:
        raise BackendError("/etc/rc.local needs administrator rights (sudo).")
    text = read_text(cfg.rc_local)
    if not entry.managed:
        wanted = getattr(entry, "_line", entry.raw_command)
        lines = text.splitlines()
        changed = False
        for index, line in enumerate(lines):
            body = line.strip()
            if body.startswith(CRON_OFF):
                body = body[len(CRON_OFF):].strip()
            if body == wanted:
                lines[index] = "# Removed by Autostart Manager: " + line.strip()
                changed = True
                break
        if not changed:
            raise BackendError("The rc.local line was not found (it may have changed).")
        _say(ui, "Commenting out the external rc.local line")
        atomic_write(cfg.rc_local, "\n".join(lines) + "\n", _mode(cfg.rc_local))
        _ok(ui, "rc.local updated")
        return
    lines = text.splitlines()
    out = []
    index = 0
    removed = False
    while index < len(lines):
        line = lines[index]
        match = re.match(re.escape(RC_BEGIN) + r"([^\s]+)", line.strip())
        if match and match.group(1) == entry.line_key:
            while index < len(lines) and not lines[index].strip().startswith(RC_END):
                index += 1
            if index < len(lines):
                index += 1
            removed = True
            continue
        out.append(line)
        index += 1
    if not removed:
        raise BackendError("The rc.local block was not found.")
    _say(ui, "Deleting the managed block from %s" % cfg.rc_local)
    atomic_write(cfg.rc_local, "\n".join(out).rstrip("\n") + "\n", _mode(cfg.rc_local))
    _ok(ui, "rc.local updated")


def enable_rclocal(cfg, entry, enabled, ui=None):
    if not cfg.is_root:
        raise BackendError("/etc/rc.local needs administrator rights (sudo).")
    text = read_text(cfg.rc_local)
    lines = text.splitlines()
    changed = False
    if not entry.managed:
        wanted = getattr(entry, "_line", entry.raw_command)
        for index, line in enumerate(lines):
            body = line.strip()
            if body.startswith(CRON_OFF):
                body = body[len(CRON_OFF):].strip()
            if body == wanted:
                indent = line[: len(line) - len(line.lstrip())]
                lines[index] = indent + (
                    wanted if enabled else CRON_OFF + wanted
                )
                changed = True
                break
    else:
        inside = False
        for index, line in enumerate(lines):
            stripped = line.strip()
            match = re.match(re.escape(RC_BEGIN) + r"([^\s]+)", stripped)
            if match:
                inside = match.group(1) == entry.line_key
                continue
            if inside and stripped.startswith(RC_END):
                inside = False
                continue
            if inside and stripped and (
                not stripped.startswith("#") or stripped.startswith(CRON_OFF)
            ):
                if enabled and stripped.startswith(CRON_OFF):
                    lines[index] = stripped[len(CRON_OFF):]
                    changed = True
                elif not enabled and not stripped.startswith(CRON_OFF):
                    lines[index] = CRON_OFF + stripped
                    changed = True
    if not changed:
        raise BackendError("Nothing changed; the block may already be in that state.")
    _say(ui, "%s rc.local %s" % ("Enabling" if enabled else "Disabling",
                                 "entry" if entry.managed else "line"))
    atomic_write(cfg.rc_local, "\n".join(lines) + "\n", _mode(cfg.rc_local))
    _ok(ui, "rc.local updated")


# ---------------------------------------------------------------------- initd
def _initd_script(cfg, slug, name, spec):
    command = join_command(spec.argv)
    workdir = spec.workdir or cfg.home
    log = os.path.join(cfg.log_system, slug + ".log")
    shell_name = (
        name.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
    )
    return """#!/bin/sh
### BEGIN INIT INFO
# Provides:          {unit}
# Required-Start:    $local_fs $network
# Required-Stop:     $local_fs
# Default-Start:     2 3 4 5
# Default-Stop:      0 1 6
# Short-Description: {name} (Autostart Manager)
### END INIT INFO
# Made with Open Code (AI) for the world
{marker}
# Name: {name}
# Target: {target}

PIDFILE=/run/{unit}.pid

case "$1" in
  start)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
      exit 0
    fi
    cd {workdir} || exit 1
    setsid {command} >> {log} 2>&1 &
    echo $! > "$PIDFILE"
    ;;
  stop)
    if [ -f "$PIDFILE" ]; then
      kill "$(cat "$PIDFILE")" 2>/dev/null || true
      rm -f "$PIDFILE"
    fi
    ;;
  status)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
      echo "{shell_name} is running"
      exit 0
    fi
    echo "{shell_name} is not running"
    exit 3
    ;;
  restart)
    "$0" stop
    "$0" start
    ;;
  *)
    echo "Usage: $0 {{start|stop|restart|status}}"
    exit 1
    ;;
esac
exit 0
""".format(
        unit=UNIT_PREFIX + slug,
        name=name,
        shell_name=shell_name,
        marker=INIT_MARKER,
        target=command,
        workdir=shell_quote(workdir),
        command=command,
        log=shell_quote(log),
    )


def scan_initd(cfg, include_external=False):
    if not os.path.isdir(cfg.initd):
        return []
    entries = []
    for path in sorted(glob.glob(os.path.join(cfg.initd, UNIT_PREFIX + "*"))):
        if not os.path.isfile(path):
            continue
        try:
            text = read_text(path)
        except OSError:
            continue
        if INIT_MARKER not in text and MARKER not in text:
            continue
        name_match = re.search(r"^# Name:\s*(.+)$", text, re.M)
        target_match = re.search(r"^# Target:\s*(.+)$", text, re.M)
        base = os.path.basename(path)
        enabled = bool(glob.glob(os.path.join(cfg.etc, "rc[2-5].d", "S*" + base)))
        display = (target_match.group(1).strip() if target_match else "")
        entry = model.Entry(
            "initd",
            (name_match.group(1).strip() if name_match else base),
            display,
            path,
            scope="system",
            user="root",
            enabled=enabled,
            managed=True,
            raw_command=display,
            detail="init.d script",
            unit=base,
            line_key=base,
            target=display,
        )
        entry._seed = "initd|%s" % path
        entries.append(entry)
    if include_external:
        # Only add enabled legacy scripts, never every installed init script.
        seen = set(os.path.realpath(entry.path) for entry in entries)
        for link in sorted(glob.glob(os.path.join(cfg.etc, "rc2.d", "S*"))):
            path = os.path.realpath(link)
            if path in seen or not os.path.isfile(path):
                continue
            base = os.path.basename(path)
            entry = model.Entry(
                "initd",
                base,
                "",
                path,
                scope="system",
                user="root",
                enabled=True,
                managed=False,
                detail="legacy init.d script",
                unit=base,
                line_key=base,
            )
            entry._seed = "initd|%s" % path
            entries.append(entry)
    return entries


def add_initd(cfg, spec, ui=None):
    if not cfg.is_root:
        raise BackendError(
            "init.d scripts need administrator rights. Run with sudo or choose cron."
        )
    if not cfg.update_rcd:
        raise BackendError("update-rc.d was not found (is sysvinit installed?).")
    cfg.ensure_dir(cfg.initd, 0o755)
    cfg.ensure_dir(cfg.log_system, 0o755)
    existing = set()
    for path in glob.glob(os.path.join(cfg.initd, UNIT_PREFIX + "*")):
        existing.add(os.path.basename(path)[len(UNIT_PREFIX):])
    slug = _unique_slug(existing, model.slugify(spec.name))
    script = _initd_script(cfg, slug, spec.name.replace("\n", " "), spec)
    path = os.path.join(cfg.initd, UNIT_PREFIX + slug)
    _say(ui, "Writing init.d script: %s" % path)
    atomic_write(path, script, 0o755)
    _ok(ui, "init.d script written")
    _say(ui, "Registering runlevels with update-rc.d")
    rc, out, err = run([cfg.update_rcd, UNIT_PREFIX + slug, "defaults"])
    if rc != 0:
        raise BackendError("update-rc.d failed: %s" % (err.strip() or out.strip()))
    _ok(ui, "Runlevels registered")
    return path, slug


def remove_initd(cfg, entry, ui=None):
    if not cfg.is_root:
        raise BackendError("init.d scripts need administrator rights (sudo).")
    if not entry.managed:
        raise BackendError(
            "This init.d script was not created by Autostart Manager; "
            "it will not be deleted. Use update-rc.d manually."
        )
    if cfg.update_rcd:
        _say(ui, "Removing runlevel links")
        run([cfg.update_rcd, "-f", entry.unit, "remove"])
    _say(ui, "Deleting %s" % entry.path)
    try:
        os.unlink(entry.path)
    except OSError as exc:
        raise BackendError("Cannot delete %s: %s" % (entry.path, exc))
    _ok(ui, "init.d script removed")


def enable_initd(cfg, entry, enabled, ui=None):
    if not cfg.is_root:
        raise BackendError("init.d scripts need administrator rights (sudo).")
    if not cfg.update_rcd:
        raise BackendError("update-rc.d was not found.")
    action = "defaults" if enabled else "disable"
    _say(ui, "%s %s" % ("Enabling" if enabled else "Disabling", entry.unit))
    rc, out, err = run([cfg.update_rcd, entry.unit, action])
    if rc != 0:
        raise BackendError("update-rc.d failed: %s" % (err.strip() or out.strip()))
    _ok(ui, "Runlevels updated")


# ---------------------------------------------------------------- dispatch
def scan_all(cfg, include_external=False, on_step=None):
    entries = []
    errors = []
    steps = [
        ("Desktop autostart (user + system)", lambda: scan_xdg(cfg, include_external)),
        ("systemd system services", lambda: scan_systemd(cfg, "system", include_external)),
        ("systemd user services", lambda: scan_systemd(cfg, "user", include_external)),
        ("cron @reboot entries", lambda: scan_cron(cfg, include_external)),
        ("/etc/rc.local", lambda: scan_rclocal(cfg, include_external)),
        ("init.d scripts", lambda: scan_initd(cfg, include_external)),
    ]
    for label, function in steps:
        if on_step:
            on_step(label)
        try:
            entries.extend(function())
        except (BackendError, OSError, ConfigError) as exc:
            if cfg.debug:
                raise
            errors.append((label, str(exc)))
    cfg.scan_errors = errors
    used = set()
    for entry in entries:
        entry.id = model.unique_id(getattr(entry, "_seed", entry.path or entry.name), used)
    entries.sort(key=model.entry_sort_key)
    return entries


def check_entries(cfg, entries):
    for entry in entries:
        entry.issues = []
        if entry.backend == "cron" and entry.managed and not cfg.crontab:
            entry.add_issue("warn", "cron is not installed", "Install cron or use systemd.")
        if entry.command:
            issues, _info = model.issues_for_command(
                entry.command, target_user=cfg.target_user
            )
            entry.issues.extend(issues)
        elif entry.backend not in ("initd",):
            entry.add_issue("warn", "No executable command found in this entry")
        if entry.backend == "xdg" and entry.scope == "system" and not cfg.is_root:
            pass
        if not entry.enabled:
            entry.add_issue("info", "Entry is disabled", "Use 'enable <id>' to turn it on.")
        if entry.backend == "systemd-user":
            linger = user_linger(cfg)
            if linger is False:
                entry.add_issue(
                    "warn",
                    "User service without lingering",
                    user_linger_hint(cfg),
                )
        if entry.backend == "rclocal":
            if not os.path.exists(cfg.rc_local):
                entry.add_issue("error", "/etc/rc.local no longer exists")
            elif not os.access(cfg.rc_local, os.X_OK):
                entry.add_issue(
                    "warn",
                    "/etc/rc.local is not executable",
                    "Run: sudo chmod +x /etc/rc.local",
                )
        if entry.backend.startswith("systemd") and entry.path:
            if not os.path.exists(entry.path):
                entry.add_issue("error", "Unit file is missing: %s" % entry.path)
        if entry.backend == "xdg" and entry.path and not os.path.exists(entry.path):
            entry.add_issue("error", "Desktop file is missing: %s" % entry.path)

    # Duplicate targets across mechanisms.
    groups = {}
    for entry in entries:
        if not entry.command:
            continue
        info = model.analyze_command(entry.command)
        key = info.script or info.path or entry.command
        groups.setdefault(key, []).append(entry)
    for key, group in groups.items():
        if len(group) < 2:
            continue
        names = ", ".join(sorted(entry.name for entry in group))
        for entry in group:
            entry.add_issue(
                "warn",
                "Same target is registered %d times (%s)" % (len(group), names),
                "Keep only one mechanism to avoid starting it twice.",
            )
    return entries


def global_issues(cfg, entries):
    issues = []
    for label, message in getattr(cfg, "scan_errors", []):
        issues.append(
            model.Issue(
                "warn",
                "Could not scan %s: %s" % (label, message),
                "Run with AUTOSTART_DEBUG=1 to see the full error.",
            )
        )
    if not cfg.has_systemd() and not cfg.has_crontab() and not os.path.isdir(
        cfg.user_autostart
    ):
        issues.append(
            model.Issue(
                "warn",
                "No supported autostart mechanism was detected",
                "Install systemd or cron, or create ~/.config/autostart manually.",
            )
        )
    if os.path.exists(cfg.rc_local) and not os.access(cfg.rc_local, os.X_OK):
        issues.append(
            model.Issue(
                "warn",
                "/etc/rc.local exists but is not executable",
                "Run: sudo chmod +x /etc/rc.local",
            )
        )
    if not cfg.crontab and any(entry.backend == "cron" for entry in entries):
        issues.append(
            model.Issue(
                "warn",
                "cron entries exist but the crontab command is missing",
                "Install the cron package.",
            )
        )
    # Double starts: two ENABLED entries that start the same program
    # (e.g. an app's own autostart entry plus one created here).
    groups = {}
    for entry in entries:
        if not entry.enabled:
            continue
        identity = model.command_identity(entry.command)
        if identity:
            groups.setdefault(identity, []).append(entry)
    for same in groups.values():
        if len(same) > 1:
            names = ", ".join("'%s' (%s)" % (e.name, "external" if e.external else e.backend)
                              for e in same)
            issues.append(
                model.Issue(
                    "warn",
                    "One program is started %d times: %s" % (len(same), names),
                    "Disable or remove one of these entries - the program "
                    "would otherwise start twice on every boot/login.",
                )
            )
    return issues
