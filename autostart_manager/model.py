# Made with Open Code (AI) for the world
"""Data model and command/path analysis."""

import hashlib
import os
import re
import shlex
import shutil

BACKEND_LABELS = {
    "xdg": "Desktop autostart",
    "systemd-system": "systemd (system)",
    "systemd-user": "systemd (user)",
    "cron": "cron @reboot",
    "rclocal": "/etc/rc.local",
    "initd": "init.d script",
}

BACKEND_ORDER = ["xdg", "systemd-system", "systemd-user", "cron", "rclocal", "initd"]

SHELLS = {
    "sh",
    "bash",
    "dash",
    "zsh",
    "ksh",
    "fish",
    "python",
    "python3",
    "perl",
    "ruby",
    "node",
    "php",
    "lua",
}


class Issue(object):
    def __init__(self, severity, message, hint=""):
        self.severity = severity
        self.message = message
        self.hint = hint

    def __repr__(self):
        return "Issue(%r, %r)" % (self.severity, self.message)


class TargetInfo(object):
    def __init__(self, command):
        self.command = command
        self.program = ""
        self.args = []
        self.path = ""
        self.found = False
        self.exists = False
        self.executable = False
        self.is_file = False
        self.is_symlink = False
        self.link_target = ""
        self.broken_link = False
        self.shebang = ""
        self.interpreter = ""
        self.script = ""
        self.relative = False
        self.error = ""

    @property
    def kind(self):
        if self.error:
            return "error"
        if self.interpreter:
            return "script"
        return "binary"


def make_id(seed):
    return hashlib.sha1(seed.encode("utf-8", "replace")).hexdigest()[:6]


def unique_id(seed, used):
    base = make_id(seed)
    candidate = base
    counter = 1
    while candidate in used:
        candidate = (base + str(counter))[:6]
        counter += 1
    used.add(candidate)
    return candidate


def slugify(name, fallback="entry"):
    text = (name or "").strip().lower()
    text = text.replace("_", "-")
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    text = re.sub(r"-{2,}", "-", text)
    return (text[:38].strip("-") or fallback)


def command_basename(command):
    tokens = split_command(command)
    if not tokens:
        return ""
    return os.path.basename(tokens[0])


def command_identity(command):
    """ A comparable identity of what a command STARTS.

    Two entries with the same identity start the same program twice
    (the classic double start: an app's own autostart entry plus one
    created here). 'flatpak run X' / 'snap run X' count as X - not as
    the flatpak/snap launcher itself - and wrapper tokens are skipped,
    so '/usr/bin/flatpak run com.rustdesk.RustDesk' and
    'flatpak run --arch=x86_64 com.rustdesk.RustDesk' match."""
    tokens = _skip_wrappers(split_command(command))
    if not tokens:
        return None
    head = os.path.basename(tokens[0]).lower()
    args = tokens[1:]
    for launcher in ("flatpak", "snap"):
        if head == launcher and "run" in args:
            for token in args[args.index("run") + 1:]:
                if not token.startswith("-") and not token.startswith("@@"):
                    return (launcher, token.lower())
    program = _resolve_in_path(tokens[0]) or tokens[0]
    return ("app", os.path.basename(program).lower())


def clean_command(command):
    """Strip logging redirections and shell plumbing for display/analysis."""
    text = (command or "").strip()
    if not text:
        return ""
    text = re.sub(r"\s*\d?>&\d+", " ", text)
    text = re.sub(r"\s*\d?>>?\s*[^\s;&|]+", " ", text)
    text = re.sub(r"\s*<\s*[^\s;&|]+", " ", text)
    text = re.sub(r"\s*&\s*$", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def split_command(command):
    command = clean_command(command)
    if not command:
        return []
    # Drop a leading "cd /path &&" helper.
    prefix = re.match(r"^cd\s+(.+?)\s*&&\s*(.+)$", command)
    if prefix:
        command = prefix.group(2)
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _skip_wrappers(tokens):
    tokens = list(tokens)
    while tokens:
        head = os.path.basename(tokens[0])
        if head in ("exec", "nohup", "setsid"):
            tokens.pop(0)
            continue
        if head == "env":
            tokens.pop(0)
            while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
                tokens.pop(0)
            continue
        break
    return tokens


def _resolve_in_path(program):
    if "/" in program or program.startswith("~"):
        return ""
    return shutil.which(program)


def analyze_command(command):
    """Resolve the executable of a command line without running anything."""
    info = TargetInfo(command)
    tokens = _skip_wrappers(split_command(command))
    if not tokens:
        info.error = "Empty command"
        return info

    program = tokens[0]
    args = tokens[1:]

    # /usr/bin/env python3 script.py -> check python3, remember the script.
    if os.path.basename(program) == "env" and args:
        while args and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", args[0]):
            args.pop(0)
        if args:
            program = args[0]
            args = args[1:]

    info.program = program
    info.args = list(args)
    expanded = os.path.expanduser(program)

    if "/" in program or program.startswith("~"):
        if not os.path.isabs(expanded):
            info.relative = True
            expanded = os.path.abspath(expanded)
        info.path = expanded
        info.found = True
        if os.path.islink(info.path):
            info.is_symlink = True
            try:
                info.link_target = os.readlink(info.path)
            except OSError:
                info.link_target = "?"
            if not os.path.exists(info.path):
                info.broken_link = True
    else:
        found = _resolve_in_path(expanded)
        if found:
            info.found = True
            info.path = found
            if os.path.islink(found):
                info.is_symlink = True
                try:
                    info.link_target = os.readlink(found)
                except OSError:
                    info.link_target = "?"

    if not info.found:
        info.error = "Program not found: %s" % program
        return info
    if info.broken_link:
        info.error = "Broken symlink: %s -> %s" % (info.path, info.link_target)
        return info
    info.exists = os.path.exists(info.path)
    if not info.exists:
        info.error = "Path does not exist: %s" % info.path
        return info
    info.is_file = os.path.isfile(info.path)
    info.executable = os.access(info.path, os.X_OK)
    if not info.is_file:
        info.error = "Not a regular file: %s" % info.path
        return info

    # If an interpreter is invoked with a script, check both.
    base = os.path.basename(info.path)
    if base in SHELLS or re.match(r"^python[0-9.]*$", base):
        info.interpreter = info.path
        if info.args:
            candidate = os.path.abspath(os.path.expanduser(info.args[0]))
            if os.path.exists(candidate):
                info.script = candidate
    if info.script:
        try:
            with open(info.script, "rb") as handle:
                first = handle.readline(160)
            if first.startswith(b"#!"):
                info.shebang = first.decode("utf-8", "replace").strip()
        except OSError:
            pass
    else:
        try:
            with open(info.path, "rb") as handle:
                first = handle.readline(160)
            if first.startswith(b"#!"):
                info.shebang = first.decode("utf-8", "replace").strip()
        except OSError:
            pass
    return info


def issues_for_command(command, target_user=None, writable=True):
    info = analyze_command(command)
    issues = []
    if info.error:
        hint = "Remove the entry or create the program at this path."
        if "Broken symlink" in info.error:
            hint = "Repair or remove the symlink, then run 'check' again."
        issues.append(Issue("error", info.error, hint))
        return issues, info
    if not info.executable:
        issues.append(
            Issue(
                "warn",
                "Is not executable: %s" % info.path,
                "Run: chmod +x %s" % shlex.quote(info.path),
            )
        )
    if info.relative:
        issues.append(
            Issue(
                "warn",
                "Relative path is used: %s" % info.program,
                "Use an absolute path so the entry also works at boot.",
            )
        )
    if not info.shebang and info.script and not info.interpreter:
        issues.append(
            Issue(
                "warn",
                "Script has no shebang line: %s" % info.script,
                "Start it through /bin/bash or add #!/bin/sh as the first line.",
            )
        )
    if not info.shebang and not info.script and not info.interpreter:
        try:
            with open(info.path, "rb") as handle:
                first = handle.readline(4)
        except OSError:
            first = b""
        if first == b"\x7fELF" or first.startswith(b"MZ"):
            pass
        elif first and not first.startswith(b"#!"):
            issues.append(
                Issue(
                    "warn",
                    "File has no shebang and no ELF header: %s" % info.path,
                    "Start it through an interpreter (for example /bin/bash).",
                )
            )
    if not os.access(info.path, os.R_OK):
        issues.append(
            Issue(
                "warn",
                "Is not readable by the current user: %s" % info.path,
                "Check permissions, otherwise the boot entry cannot start it.",
            )
        )
    return issues, info


class Entry(object):
    def __init__(self, backend, name, command, path, **kwargs):
        self.backend = backend
        self.name = name or "Unnamed entry"
        self.command = (command or "").strip()
        self.path = path or ""
        self.scope = kwargs.get("scope", "user")
        self.user = kwargs.get("user", "")
        self.enabled = kwargs.get("enabled", True)
        self.managed = kwargs.get("managed", False)
        self.raw_command = kwargs.get("raw_command") or self.command
        self.detail = kwargs.get("detail", "")
        self.line_key = kwargs.get("line_key", "")
        self.unit = kwargs.get("unit", "")
        self.external = kwargs.get("external", not self.managed)
        self.notes = kwargs.get("notes", [])
        self.target = kwargs.get("target") or self.command
        self.id = kwargs.get("id", "")
        self.issues = []

    @property
    def label(self):
        return BACKEND_LABELS.get(self.backend, self.backend)

    @property
    def state(self):
        return "enabled" if self.enabled else "disabled"

    def add_issue(self, severity, message, hint=""):
        self.issues.append(Issue(severity, message, hint))

    def health(self):
        """Return (level, label) where level is ok/warn/err/off."""
        if not self.enabled:
            return "off", "OFF"
        severities = [issue.severity for issue in self.issues]
        if "error" in severities:
            return "err", "BROKEN"
        if "warn" in severities:
            return "warn", "WARN"
        return "ok", "OK"

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "backend": self.backend,
            "mechanism": self.label,
            "scope": self.scope,
            "command": self.command,
            "target": self.target,
            "user": self.user,
            "enabled": self.enabled,
            "managed": self.managed,
            "external": self.external,
            "path": self.path,
            "health": self.health()[1].lower(),
            "issues": [
                {"severity": i.severity, "message": i.message, "hint": i.hint}
                for i in self.issues
            ],
        }

    def __repr__(self):
        return "Entry(%s, %s, %s)" % (self.id, self.backend, self.name)


def entry_sort_key(entry):
    try:
        index = BACKEND_ORDER.index(entry.backend)
    except ValueError:
        index = 99
    return (index, entry.name.lower(), entry.id)
