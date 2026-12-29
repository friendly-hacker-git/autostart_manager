# Made with Open Code (AI) for the world
"""Discovery of installed programs for the interactive picker.

Three sources are merged:

* desktop applications (the programs a KDE/GNOME menu would show),
* executable commands in the usual PATH directories,
* Flatpak and Snap applications.

Nothing is started or modified here.
"""

import glob
import os
import re

from . import backends
from . import model
from .config import run

FIELD_CODE = re.compile(r"%[fFuUdDnNickvm]")


class Program(object):
    def __init__(self, name, argv, source, description="", needs_display=False):
        self.name = name
        self.argv = list(argv)
        self.source = source
        self.description = description or ""
        self.needs_display = needs_display

    @property
    def command(self):
        return backends.join_command(self.argv)

    def __repr__(self):
        return "Program(%r, %r)" % (self.name, self.argv)


def _desktop_dirs(cfg):
    dirs = [os.path.join(cfg.xdg_data_home, "applications")]
    for extra in os.environ.get("XDG_DATA_DIRS", "").split(":"):
        extra = extra.strip()
        if extra:
            dirs.append(os.path.join(extra, "applications"))
    for extra in ("/usr/local/share/applications", "/usr/share/applications"):
        dirs.append(extra)
    result = []
    seen = set()
    for directory in dirs:
        if directory not in seen:
            seen.add(directory)
            result.append(directory)
    return result


def _from_desktop(cfg):
    programs = []
    for directory in _desktop_dirs(cfg):
        if not os.path.isdir(directory):
            continue
        for path in sorted(glob.glob(os.path.join(directory, "*.desktop"))):
            data = backends.parse_desktop_file(path)
            if not data:
                continue
            if data.get("Type", "Application") != "Application":
                continue
            if data.get("NoDisplay", "").lower() == "true":
                continue
            exec_line = FIELD_CODE.sub("", data.get("Exec", "")).replace("%%", "%").strip()
            if not exec_line:
                continue
            try:
                tokens = model.split_command(exec_line)
            except ValueError:
                continue
            if not tokens:
                continue
            name = data.get("Name") or os.path.basename(path)[:-8]
            comment = data.get("Comment", "")
            programs.append(
                Program(name, tokens, "Desktop app", comment, needs_display=True)
            )
    return programs


def _path_dirs(cfg):
    dirs = [
        os.path.join(cfg.home, "bin"),
        os.path.join(cfg.home, ".local", "bin"),
        "/usr/local/sbin",
        "/usr/local/bin",
        "/usr/sbin",
        "/usr/bin",
        "/sbin",
        "/bin",
    ]
    for extra in os.environ.get("PATH", "").split(":"):
        extra = extra.strip()
        if extra and extra not in dirs:
            dirs.append(extra)
    for extra in ("/snap/bin",):
        if extra not in dirs:
            dirs.append(extra)
    for extra in glob.glob("/opt/*/bin"):
        if extra not in dirs:
            dirs.append(extra)
    return dirs


def _from_path(cfg):
    programs = []
    seen = set()
    for directory in _path_dirs(cfg):
        if not os.path.isdir(directory):
            continue
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            path = os.path.join(directory, name)
            if not os.path.isfile(path) or not os.access(path, os.X_OK):
                continue
            if name.startswith("."):
                continue
            try:
                real = os.path.realpath(path)
            except OSError:
                real = path
            if real in seen:
                continue
            seen.add(real)
            programs.append(Program(name, [path], "Command"))
    return programs


def _from_flatpak(cfg):
    programs = []
    if not cfg.flatpak:
        return programs
    rc, out, err = run(
        [cfg.flatpak, "list", "--app", "--columns=application,name"], timeout=30
    )
    if rc != 0:
        return programs
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"\t+|\s{2,}", line, 1)
        app = parts[0].strip()
        name = parts[1].strip() if len(parts) > 1 else app
        if not app:
            continue
        programs.append(
            Program(
                name,
                [cfg.flatpak, "run", app],
                "Flatpak",
                "Flatpak application " + app,
                needs_display=True,
            )
        )
    return programs


def _from_snap(cfg):
    programs = []
    directory = "/snap/bin"
    if not os.path.isdir(directory):
        return programs
    for path in sorted(glob.glob(os.path.join(directory, "*"))):
        if not os.path.isfile(path) or not os.access(path, os.X_OK):
            continue
        name = os.path.basename(path)
        programs.append(
            Program(name, [path], "Snap", "Snap command", needs_display=False)
        )
    return programs


def _dedupe(programs):
    result = []
    index = {}
    priority = {"Desktop app": 0, "Flatpak": 1, "Snap": 2, "Command": 3}
    for program in programs:
        if not program.argv:
            continue
        key = program.command
        info = model.analyze_command(program.command)
        if program.source != "Flatpak" and info.path:
            key = os.path.realpath(info.path)
        if key in index:
            existing = result[index[key]]
            if priority.get(program.source, 9) < priority.get(existing.source, 9):
                result[index[key]] = program
            continue
        index[key] = len(result)
        result.append(program)
    result.sort(key=lambda item: (item.name.lower(), item.source))
    return result


def discover(cfg, on_step=None):
    programs = []
    steps = [
        ("Desktop applications", lambda: _from_desktop(cfg)),
        ("Flatpak applications", lambda: _from_flatpak(cfg)),
        ("Snap commands", lambda: _from_snap(cfg)),
        ("Commands in PATH", lambda: _from_path(cfg)),
    ]
    for label, function in steps:
        if on_step:
            on_step(label)
        programs.extend(function())
    return _dedupe(programs)


def filter_programs(programs, query):
    if not query:
        return programs
    needle = query.lower()
    result = []
    for program in programs:
        haystack = " ".join(
            [program.name, program.command, program.description, program.source]
        ).lower()
        if needle in haystack:
            result.append(program)
    return result
