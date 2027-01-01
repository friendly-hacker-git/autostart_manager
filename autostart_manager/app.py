# Made with Open Code (AI) for the world
"""Command line application and interactive shell."""

import json
import os
import pwd
import shutil
import shlex
import sys

from . import backends
from . import config
from . import model
from . import plasma_session
from . import programs
from . import sysinfo
from . import ui
from .config import ConfigError
from .ui import Cancelled, ExitRequested

SHORT_LABELS = {
    "xdg": "desktop",
    "systemd-system": "systemd",
    "systemd-user": "systemd user",
    "cron": "cron",
    "rclocal": "rc.local",
    "initd": "init.d",
}

MECHANISMS = [
    ("xdg", "Desktop autostart (.desktop)", "KDE, GNOME, XFCE login session"),
    ("systemd-system", "systemd system service", "starts at boot, needs root"),
    ("systemd-user", "systemd user service", "starts at login, lingering for boot"),
    ("cron", "cron @reboot", "starts at boot, no graphical session needed"),
    ("rclocal", "/etc/rc.local", "classic Raspberry Pi method, needs root"),
    ("initd", "init.d script", "legacy SysV method, needs root"),
]


def run_as_choices(cfg):
    """The selectable account list for "run as": root first, then every
    human login account on the machine (the GUI uses the same list)."""
    choices = [("root", "administrator rights, starts at boot")]
    for user in cfg.human_users():
        if user == "root":
            continue
        choices.append((user, "normal rights, starts at login"))
    return choices

MECHANISM_ALIASES = {
    "1": "xdg",
    "desktop": "xdg",
    "xdg": "xdg",
    "2": "systemd-system",
    "systemd": "systemd-system",
    "system": "systemd-system",
    "systemd-system": "systemd-system",
    "3": "systemd-user",
    "user": "systemd-user",
    "systemd-user": "systemd-user",
    "4": "cron",
    "cron": "cron",
    "5": "rclocal",
    "rc": "rclocal",
    "rclocal": "rclocal",
    "rc.local": "rclocal",
    "6": "initd",
    "init": "initd",
    "initd": "initd",
    "init.d": "initd",
}

COMMANDS = [
    ("gui", "Open the GTK desktop interface (new, 1.4.0)"),
    ("list", "Show all autostart entries"),
    ("add [PATH]", "Add a program or script to the autostart"),
    ("edit [ID]", "Edit an entry: name, arguments, start mode (new, 1.6.0)"),
    ("pick", "Choose a program from the installed programs"),
    ("remove [ID]", "Remove an entry after confirmation"),
    ("show ID", "Show every detail of one entry"),
    ("enable ID", "Turn an autostart entry on"),
    ("disable ID", "Turn an autostart entry off"),
    ("check", "Check targets, links and duplicates again"),
    ("programs [FILTER]", "List installed programs"),
    ("about", "Version, license and project information"),
    ("session-restore", "KDE Plasma session restore: recommendation, check or turn off"),
    ("clear", "Clear the screen"),
    ("help", "Show this command list"),
    ("quit", "Leave the program"),
]


class UsageError(Exception):
    pass


class Prepared(object):
    def __init__(self):
        self.argv = []
        self.default_name = ""
        self.workdir = ""
        self.notes = []
        self.path = ""


class App(object):
    def __init__(self, cfg, ui_obj, include_external=False, assume_yes=False):
        self.cfg = cfg
        self.ui = ui_obj
        self.include_external = include_external
        self.assume_yes = assume_yes
        self.entries = []
        self.info = sysinfo.summary(cfg)

    # ------------------------------------------------------------------ state
    def reload(self, animated=True, verbose=False):
        total = 6
        progress = None
        if animated and self.ui.out_is_tty:
            progress = self.ui.progress("Scanning autostart sources", total)
        elif verbose and not self.ui.out_is_tty:
            self.ui.step("Scanning autostart sources")

        def on_step(label):
            if progress is not None:
                progress.advance(label)
            elif verbose and not self.ui.out_is_tty:
                self.ui.step(label)

        entries = backends.scan_all(
            self.cfg,
            include_external=self.include_external,
            on_step=on_step,
        )
        backends.check_entries(self.cfg, entries)
        if progress is not None:
            progress.close("done")
        self.entries = entries
        return entries

    def problems(self):
        items = []
        for entry in self.entries:
            for issue in entry.issues:
                if issue.severity in ("error", "warn"):
                    items.append((entry, issue))
        for issue in backends.global_issues(self.cfg, self.entries):
            if issue.severity in ("error", "warn"):
                items.append((None, issue))
        order = {"error": 0, "warn": 1}
        items.sort(key=lambda pair: (order.get(pair[1].severity, 2), pair[1].message))
        return items

    def counts(self):
        result = {"ok": 0, "warn": 0, "err": 0, "off": 0}
        for entry in self.entries:
            result[entry.health()[0]] += 1
        return result

    # --------------------------------------------------------------- startup
    def startup(self):
        self.ui.banner()
        self.ui.blank()
        self.print_environment()
        self.ui.section("Startup check", "looking for every autostart source")
        self.reload(animated=True)
        self.print_summary()
        self.print_health()
        self.print_commands()
        self.ui.blank()
        self.ui.info(
            "Type a command and press Enter. 'help' shows everything, 'quit' leaves."
        )

    def print_environment(self):
        info = self.info
        role = "administrator (root)" if self.cfg.is_root else "normal user"
        if self.cfg.is_root and self.cfg.sudo_user:
            role = "administrator for " + self.cfg.target_user
        desktop = info["desktop"] if info["desktop"] != "none" else "none (headless)"
        lines = [
            self.ui.c("Host    ", ui.MUTED) + info["host"] + "   "
            + self.ui.c(info["distro"], ui.TEXT),
            self.ui.c("Init    ", ui.MUTED) + info["init"] + "   "
            + self.ui.c("Session ", ui.MUTED) + desktop + "   "
            + self.ui.c("Python ", ui.MUTED) + info["python"],
            self.ui.c("User    ", ui.MUTED) + info["user"] + "   "
            + self.ui.c("Target ", ui.MUTED) + self.cfg.target_user + "   "
            + self.ui.c("Rights ", ui.MUTED) + role,
        ]
        self.ui.box("SYSTEM", lines, accent=ui.ACCENT)

    def print_summary(self):
        counts = self.counts()
        total = len(self.entries)
        pieces = [
            self.ui.c("%d entries" % total, ui.WHITE, 1),
            self.ui.chip("OK %d" % counts["ok"], "ok"),
            self.ui.chip("WARN %d" % counts["warn"], "warn"),
            self.ui.chip("BROKEN %d" % counts["err"], "err"),
            self.ui.chip("OFF %d" % counts["off"], "off"),
        ]
        self.ui.blank()
        self.ui.write("  " + "   ".join(pieces))

    def print_health(self, limit=8, verbose=False):
        items = self.problems()
        self.ui.section("Health check", "missing programs, wrong links and duplicates")
        if not items:
            self.ui.ok("All autostart targets and links look good.")
            return
        errors = sum(1 for _entry, issue in items if issue.severity == "error")
        warnings = len(items) - errors
        summary = []
        if errors:
            summary.append(self.ui.chip("%d broken" % errors, "err"))
        if warnings:
            summary.append(self.ui.chip("%d warning(s)" % warnings, "warn"))
        self.ui.write("  " + "  ".join(summary))
        self.ui.blank()
        shown = items if verbose else items[:limit]
        for entry, issue in shown:
            icon = "\u2717" if issue.severity == "error" else "!"
            color = ui.ERR if issue.severity == "error" else ui.WARN
            if entry is not None:
                label = entry.name + "  " + self.ui.c(
                    "[" + entry.label + "]", ui.MUTED
                )
            else:
                label = self.ui.c("system", ui.MUTED)
            self.ui.write(
                "  " + self.ui.c(icon, color, 1) + "  " + label + "  "
                + issue.message
            )
            if issue.hint:
                self.ui.write(
                    "      " + self.ui.c("fix: " + issue.hint, ui.MUTED)
                )
        if not verbose and len(items) > limit:
            self.ui.info(
                "%d more problem(s). Run 'check' for the complete list."
                % (len(items) - limit)
            )

    def print_commands(self):
        self.ui.section("Commands", "everything can be typed at the prompt")
        rows = []
        for name, description in COMMANDS:
            rows.append([self.ui.c(name, ui.ACCENT, 1), description])
        self.ui.table(["COMMAND", "WHAT IT DOES"], rows, widths=[20, 80])

    def redraw(self):
        self.ui.clear()
        self.ui.banner()
        self.ui.blank()
        self.print_environment()
        self.ui.section("Main screen", "type 'help' for all commands")
        self.print_summary()
        self.print_health(limit=4)

    # ----------------------------------------------------------------- shell
    def shell(self):
        self.startup()
        plasma_session.maybe_first_run_tui(self.cfg, self.ui)
        while True:
            self.ui.blank()
            try:
                line = self.ui.ask("autostart \u203a")
            except ExitRequested:
                break
            except KeyboardInterrupt:
                self.ui.blank()
                self.ui.info("Interrupted. Type 'quit' to leave.")
                continue
            if not line.strip():
                continue
            try:
                tokens = shlex.split(line)
            except ValueError as exc:
                self.ui.error("Cannot parse the command: %s" % exc)
                continue
            try:
                self.execute(tokens)
            except ExitRequested:
                break
            except Cancelled:
                self.ui.info("Cancelled.")
            except UsageError as exc:
                self.ui.error(str(exc))
                self.ui.info("Type 'help' to see the commands.")
            except (backends.BackendError, ConfigError) as exc:
                self.ui.error(str(exc))
            except KeyboardInterrupt:
                self.ui.blank()
                self.ui.info("Cancelled.")
            except Exception as exc:  # pragma: no cover - defensive
                if self.cfg.debug:
                    raise
                self.ui.error("Unexpected error: %s" % exc)
                self.ui.info("Set AUTOSTART_DEBUG=1 for a traceback.")
        self.ui.blank()
        self.ui.write("  " + self.ui.c("Goodbye.", ui.BRAND, 1))

    # -------------------------------------------------------------- dispatch
    def execute(self, tokens):
        if not tokens:
            return 0
        command = tokens[0].lower()
        args = tokens[1:]
        aliases = {
            "ls": "list",
            "show": "show",
            "rm": "remove",
            "del": "remove",
            "delete": "remove",
            "uninstall": "remove",
            "modify": "edit",
            "change": "edit",
            "q": "quit",
            "exit": "quit",
            "?": "help",
            "programs": "programs",
            "installed": "programs",
            "pick": "pick",
            "check": "check",
            "refresh": "check",
            "scan": "check",
            "session_restore": "session-restore",
        }
        command = aliases.get(command, command)
        handlers = {
            "list": self.cmd_list,
            "add": self.cmd_add,
            "edit": self.cmd_edit,
            "pick": self.cmd_pick,
            "remove": self.cmd_remove,
            "show": self.cmd_show,
            "enable": self.cmd_enable,
            "disable": self.cmd_disable,
            "check": self.cmd_check,
            "programs": self.cmd_programs,
            "about": self.cmd_about,
            "session-restore": self.cmd_session_restore,
            "clear": self.cmd_clear,
            "help": self.cmd_help,
            "quit": self.cmd_quit,
            "version": self.cmd_version,
        }
        handler = handlers.get(command)
        if handler is None:
            raise UsageError("Unknown command: %s" % tokens[0])
        return handler(args) or 0

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _parse(args, value_flags=None, bool_flags=None, positional=True):
        value_flags = value_flags or {}
        bool_flags = bool_flags or {}
        options = {}
        positionals = []
        index = 0
        while index < len(args):
            item = args[index]
            if item == "--":
                positionals.extend(args[index + 1:])
                break
            if item.startswith("--") and "=" in item:
                name, value = item.split("=", 1)
                if name in value_flags:
                    options[value_flags[name]] = value
                elif name in bool_flags:
                    raise UsageError("%s does not take a value" % name)
                else:
                    raise UsageError("Unknown option: %s" % name)
            elif item in value_flags:
                if index + 1 >= len(args):
                    raise UsageError("%s needs a value" % item)
                options[value_flags[item]] = args[index + 1]
                index += 1
            elif item in bool_flags:
                options[bool_flags[item]] = True
            elif item.startswith("-") and item != "-":
                raise UsageError("Unknown option: %s" % item)
            else:
                positionals.append(item)
            index += 1
        if positionals and not positional:
            raise UsageError("Unexpected argument: %s" % positionals[0])
        return options, positionals

    def find_entry(self, token):
        token = str(token).strip()
        if not token:
            return None
        lowered = token.lower()
        exact = [entry for entry in self.entries if entry.id.lower() == lowered]
        if exact:
            return exact[0]
        if token.isdigit():
            index = int(token) - 1
            if 0 <= index < len(self.entries):
                return self.entries[index]
        matches = [entry for entry in self.entries if entry.id.lower().startswith(lowered)]
        if len(matches) == 1:
            return matches[0]
        return None

    def _entry_for_add(self, backend, marker):
        for entry in self.entries:
            if entry.backend != backend:
                continue
            if backend in ("systemd-system", "systemd-user"):
                if entry.unit == marker or os.path.realpath(entry.path) == os.path.realpath(marker):
                    return entry
            elif backend == "cron":
                if entry.managed and entry.line_key == marker:
                    return entry
            elif backend == "rclocal":
                if entry.line_key == marker:
                    return entry
            elif backend == "initd":
                if entry.line_key == marker or os.path.realpath(entry.path) == os.path.realpath(marker):
                    return entry
            else:
                if os.path.realpath(entry.path) == os.path.realpath(marker):
                    return entry
        return None

    def _ask_entry(self, prompt="Entry ID or number"):
        value = self.ui.ask(prompt)
        if not value:
            raise Cancelled()
        entry = self.find_entry(value)
        if entry is None:
            self.ui.error("No entry matches '%s'." % value)
            return None
        return entry

    def _show_entries_table(self):
        if not self.entries:
            self.ui.info("No autostart entries found.")
            return False
        rows = []
        for index, entry in enumerate(self.entries, 1):
            level, label = entry.health()
            name = entry.name
            if entry.external:
                name += " ~"
            rows.append(
                [
                    str(index),
                    entry.id,
                    SHORT_LABELS.get(entry.backend, entry.backend),
                    self.ui.chip(label, level),
                    name,
                    entry.target or entry.command,
                ]
            )
        self.ui.table(
            ["#", "ID", "MECHANISM", "STATE", "NAME", "TARGET"],
            rows,
            widths=[3, 6, 13, 9, 24, 48],
        )
        if any(entry.external for entry in self.entries):
            self.ui.info("~ not created by Autostart Manager (files stay on removal).")
        return True

    def _print_entry_issues(self, entry):
        for issue in entry.issues:
            if issue.severity == "info":
                continue
            if issue.severity == "error":
                self.ui.error(issue.message)
            else:
                self.ui.warn(issue.message)
            if issue.hint:
                self.ui.write("      " + self.ui.c("fix: " + issue.hint, ui.MUTED))

    # --------------------------------------------------------------- commands
    def cmd_help(self, args):
        self.print_commands()
        self.ui.blank()
        self.ui.info(
            "Options: list --all | list --json | remove --yes | edit --name/--args/"
            "--mode/--mechanism/--yes | add --name/--args/--mechanism/--run-as/--yes"
        )
        self.ui.info(
            "Start modes (XDG only): add/edit --mode normal|minimized|headless - "
            "minimized enforces a minimized window (KDE/KWin natively on X11 and "
            "Wayland, otherwise xdotool/wmctrl/kdotool), headless runs WITHOUT a "
            "window (Xvfb)."
        )
        self.ui.info(
            "Run as (root tool): add/pick --run-as root|user|<name> - the entry "
            "then belongs to that account; user entries start at login."
        )
        return 0

    def cmd_version(self, args):
        self.ui.write("%s %s" % (config.APP_NAME, config.APP_VERSION))
        return 0

    def cmd_about(self, args):
        lines = [
            self.ui.c(config.APP_NAME, ui.BRAND, 1)
            + "  " + self.ui.c("v" + config.APP_VERSION, ui.MUTED),
            config.APP_TAGLINE,
            "",
            self.ui.c("License  ", ui.MUTED) + config.LICENSE_NAME
            + self.ui.c("  (public domain)", ui.MUTED),
            self.ui.c("Author   ", ui.MUTED) + config.AUTHOR,
            self.ui.c("Branding ", ui.MUTED) + config.BRANDING,
            "",
            "A terminal rebuild of the KDE Plasma autostart settings for",
            "headless Debian, Raspberry Pi OS, Proxmox and other Linux systems.",
        ]
        self.ui.box("ABOUT", lines)
        self.ui.blank()
        self.ui.write(
            "  " + self.ui.c("Made with Open Code (AI) for the world", ui.BRAND)
        )
        return 0

    def cmd_session_restore(self, args):
        options, _pos = self._parse(
            args,
            bool_flags={
                "--disable": "disable",
                "--enable": "enable",
                "--keep": "keep",
                "--status": "status_only",
                "--install": "install_mode",
            },
            positional=False,
        )
        flags = ("disable", "enable", "keep")
        if sum(1 for name in flags if options.get(name)) > 1:
            raise UsageError("--disable, --enable and --keep cannot be combined.")
        return plasma_session.run_tui(self.cfg, self.ui, **options)

    def cmd_clear(self, args):
        self.redraw()
        return 0

    def cmd_quit(self, args):
        raise ExitRequested()

    def cmd_list(self, args):
        opts, _pos = self._parse(
            args, bool_flags={"--all": "all", "-a": "all", "--json": "json"}
        )
        self.include_external = bool(opts.get("all"))
        self.reload(animated=True)
        if opts.get("json"):
            payload = {
                "app": config.APP_NAME,
                "version": config.APP_VERSION,
                "host": self.info["host"],
                "user": self.cfg.target_user,
                "entries": [entry.to_dict() for entry in self.entries],
            }
            self.ui.write(json.dumps(payload, indent=2))
            return 0
        counts = self.counts()
        self.ui.blank()
        self.ui.write(
            "  " + self.ui.c("AUTOSTART ENTRIES", ui.BRAND, 1)
            + "   " + self.ui.c(self.info["host"], ui.MUTED)
            + "   " + self.ui.c("%d total" % len(self.entries), ui.MUTED)
            + "   " + self.ui.chip("%d enabled" % (len(self.entries) - counts["off"]), "ok")
            + " " + self.ui.chip("%d disabled" % counts["off"], "off")
        )
        self.ui.blank()
        if not self._show_entries_table():
            self.ui.blank()
            self.ui.info("Use 'add' or 'pick' to create the first entry.")
            return 0
        items = self.problems()
        if items:
            self.ui.blank()
            self.ui.info(
                "%d entry/entries need attention. Run 'check' for details."
                % len(items)
            )
        return 0

    def cmd_check(self, args):
        opts, _pos = self._parse(args, bool_flags={"--json": "json", "--all": "all"})
        self.include_external = bool(opts.get("all"))
        self.reload(animated=True)
        if opts.get("json"):
            payload = {
                "app": config.APP_NAME,
                "version": config.APP_VERSION,
                "checked": True,
                "entries": [entry.to_dict() for entry in self.entries],
                "issues": [
                    {
                        "entry": entry.name if entry else "system",
                        "entry_id": entry.id if entry else "",
                        "severity": issue.severity,
                        "message": issue.message,
                        "hint": issue.hint,
                    }
                    for entry, issue in self.problems()
                ],
            }
            self.ui.write(json.dumps(payload, indent=2))
        else:
            self.print_health(limit=9999, verbose=True)
            self.ui.blank()
            self.ui.write(
                "  " + self.ui.c("Checked %d entries." % len(self.entries), ui.MUTED)
            )
        return 1 if any(item[1].severity == "error" for item in self.problems()) else 0

    def cmd_show(self, args):
        opts, positionals = self._parse(args, bool_flags={"--json": "json"})
        if not positionals:
            raise UsageError("Usage: show <ID>")
        self.reload(animated=False)
        entry = self.find_entry(positionals[0])
        if entry is None:
            self.include_external = True
            self.reload(animated=False)
            entry = self.find_entry(positionals[0])
        if entry is None:
            self.ui.error("No entry matches '%s'." % positionals[0])
            return 1
        if opts.get("json"):
            self.ui.write(json.dumps(entry.to_dict(), indent=2))
            return 0
        level, label = entry.health()
        lines = [
            self.ui.c("Name       ", ui.MUTED) + entry.name,
            self.ui.c("ID         ", ui.MUTED) + entry.id,
            self.ui.c("Mechanism  ", ui.MUTED) + entry.label,
            self.ui.c("Scope      ", ui.MUTED) + entry.scope,
            self.ui.c("State      ", ui.MUTED) + self.ui.chip(label, level)
            + ("  " + self.ui.c(entry.state, ui.MUTED)),
            self.ui.c("Runs as    ", ui.MUTED) + (entry.user or "current user"),
            self.ui.c("Command    ", ui.MUTED) + (entry.command or "(not detected)"),
        ]
        if entry.unit:
            lines.append(self.ui.c("Unit       ", ui.MUTED) + entry.unit)
        if entry.path and entry.path != "crontab":
            lines.append(self.ui.c("File       ", ui.MUTED) + entry.path)
        lines.append(
            self.ui.c("Origin     ", ui.MUTED)
            + ("created by Autostart Manager" if entry.managed else "external entry")
        )
        self.ui.box("ENTRY " + entry.id, lines, accent=ui.ACCENT)
        visible = [i for i in entry.issues if i.severity != "info"]
        if visible:
            self.ui.blank()
            self.ui.section("Issues")
            self._print_entry_issues(entry)
        elif entry.enabled:
            self.ui.blank()
            self.ui.ok("No problems found for this entry.")
        return 0

    def cmd_enable(self, args):
        if not args:
            raise UsageError("Usage: enable <ID>")
        self.reload(animated=False)
        entry = self.find_entry(args[0])
        if entry is None:
            self.include_external = True
            self.reload(animated=False)
            entry = self.find_entry(args[0])
        if entry is None:
            self.ui.error("No entry matches '%s'." % args[0])
            return 1
        self._set_enabled(entry, True)
        return 0

    def cmd_disable(self, args):
        if not args:
            raise UsageError("Usage: disable <ID>")
        self.reload(animated=False)
        entry = self.find_entry(args[0])
        if entry is None:
            self.include_external = True
            self.reload(animated=False)
            entry = self.find_entry(args[0])
        if entry is None:
            self.ui.error("No entry matches '%s'." % args[0])
            return 1
        self._set_enabled(entry, False)
        return 0

    def _set_enabled(self, entry, enabled):
        backend = entry.backend
        self.ui.blank()
        self.ui.step(
            "%s '%s' (%s)" % ("Enabling" if enabled else "Disabling", entry.name, entry.label)
        )
        if backend == "xdg":
            backends.enable_xdg(self.cfg, entry, enabled, self.ui)
        elif backend in ("systemd-system", "systemd-user"):
            backends.enable_systemd(self.cfg, entry, enabled, self.ui)
        elif backend == "cron":
            backends.enable_cron(self.cfg, entry, enabled, self.ui)
        elif backend == "rclocal":
            backends.enable_rclocal(self.cfg, entry, enabled, self.ui)
        elif backend == "initd":
            backends.enable_initd(self.cfg, entry, enabled, self.ui)
        else:
            raise backends.BackendError("This mechanism cannot be toggled.")
        self.reload(animated=False)
        self.ui.blank()
        self.ui.ok(
            "%s is now %s." % (entry.name, "enabled" if enabled else "disabled")
        )

    # ---------------------------------------------------------------- remove
    def cmd_remove(self, args):
        opts, positionals = self._parse(
            args, bool_flags={"--yes": "yes", "-y": "yes", "--all": "all"}
        )
        self.include_external = bool(opts.get("all"))
        self.reload(animated=False)
        entry = None
        if positionals:
            entry = self.find_entry(positionals[0])
            if entry is None and not self.include_external:
                self.include_external = True
                self.reload(animated=False)
                entry = self.find_entry(positionals[0])
            if entry is None:
                self.ui.error("No entry matches '%s'." % positionals[0])
                return 1
        else:
            if not self._show_entries_table():
                return 1
            self.ui.blank()
            entry = self._ask_entry()
            if entry is None:
                return 1
        self.ui.blank()
        lines = [
            self.ui.c("Name       ", ui.MUTED) + entry.name,
            self.ui.c("Mechanism  ", ui.MUTED) + entry.label,
            self.ui.c("Command    ", ui.MUTED) + (entry.command or "(not detected)"),
            self.ui.c("File       ", ui.MUTED)
            + (entry.path if entry.path != "crontab" else "user crontab"),
        ]
        self.ui.box("REMOVE " + entry.id, lines, accent=ui.WARN)
        confirmed = opts.get("yes") or self.assume_yes
        if not confirmed:
            if not self.ui.out_is_tty:
                self.ui.error("Confirmation required. Add --yes to remove an entry.")
                return 1
            if not self.ui.confirm("Remove this entry from the autostart?", default=False):
                self.ui.info("Nothing was changed.")
                return 0
        self.ui.blank()
        try:
            if entry.backend == "xdg":
                backends.remove_xdg(self.cfg, entry, self.ui)
            elif entry.backend in ("systemd-system", "systemd-user"):
                backends.remove_systemd(self.cfg, entry, self.ui)
            elif entry.backend == "cron":
                backends.remove_cron(self.cfg, entry, self.ui)
            elif entry.backend == "rclocal":
                backends.remove_rclocal(self.cfg, entry, self.ui)
            elif entry.backend == "initd":
                backends.remove_initd(self.cfg, entry, self.ui)
            else:
                raise backends.BackendError("Unknown mechanism.")
        except (backends.BackendError, ConfigError, OSError) as exc:
            self.ui.error(str(exc))
            return 1
        self.reload(animated=False)
        self.ui.blank()
        self.ui.ok("'%s' was removed from the autostart." % entry.name)
        return 0

    # ------------------------------------------------------------------ edit
    def cmd_edit(self, args):
        """Rewrites an existing entry (new, 1.6.0): name, arguments,
        start mode and mechanism can change. Implemented as remove +
        recreate - the entry keeps its position in the list logic, and a
        previously disabled entry stays disabled."""
        opts, positionals = self._parse(
            args,
            value_flags={
                "--name": "name", "-n": "name",
                "--args": "args",
                "--workdir": "workdir", "-w": "workdir",
                "--mechanism": "mechanism", "-m": "mechanism",
                "--mode": "mode",
            },
            bool_flags={"--yes": "yes", "-y": "yes"},
        )
        self.reload(animated=False)
        entry = None
        if positionals:
            entry = self.find_entry(positionals[0])
            if entry is None:
                self.include_external = True
                self.reload(animated=False)
                entry = self.find_entry(positionals[0])
            if entry is None:
                self.ui.error("No entry matches '%s'." % positionals[0])
                return 1
        else:
            if not self._show_entries_table():
                return 1
            self.ui.blank()
            entry = self._ask_entry()
            if entry is None:
                return 1
        if entry.external:
            self.ui.error(
                "Only entries created by the Autostart Manager can be edited. "
                "'%s' is an external entry - it can be enabled, disabled or "
                "removed, but not rewritten." % entry.name)
            return 1

        try:
            current_argv = model.split_command(entry.command)
        except Exception:  # noqa: BLE001 - broken commands fall through
            current_argv = []
        if not current_argv:
            self.ui.error("The command of this entry could not be read: %r" % entry.command)
            return 1
        current_mode = getattr(entry, "mode", "normal") or "normal"
        if current_mode not in config.LAUNCHER_MODES:
            current_mode = "normal"
        current = {
            "name": entry.name,
            "argv": current_argv,
            "mode": current_mode,
            "mechanism": entry.backend,
            "workdir": "",
        }

        new = dict(current)
        if opts.get("name"):
            new["name"] = opts["name"]
        if opts.get("args"):
            try:
                extra = shlex.split(opts["args"])
            except ValueError as exc:
                self.ui.error("Cannot parse --args: %s" % exc)
                return 1
            new["argv"] = current_argv[:1] + extra
        if opts.get("workdir"):
            new["workdir"] = opts["workdir"]
        if opts.get("mode"):
            new["mode"] = opts["mode"]
        if new["mode"] not in config.LAUNCHER_MODES:
            self.ui.error("Unknown start mode: %s (normal, minimized or headless)" % new["mode"])
            return 1
        if opts.get("mechanism"):
            new["mechanism"] = self._normalize_mechanism(opts["mechanism"])
        if new["mode"] != "normal" and new["mechanism"] != "xdg":
            self.ui.error(
                "Start modes only work with the desktop (XDG) mechanism - "
                "login-time GUI entries.")
            return 1
        if not self.mechanism_available(new["mechanism"]):
            self.ui.error("The mechanism '%s' is not available here."
                          % model.BACKEND_LABELS.get(new["mechanism"], new["mechanism"]))
            return 1

        if (new["name"] == current["name"] and new["argv"] == current["argv"]
                and new["mode"] == current["mode"]
                and new["mechanism"] == current["mechanism"]
                and new["workdir"] == current["workdir"]):
            self.ui.info("Nothing changed. Flags: --name, --args, --mode, "
                         "--mechanism, --workdir.")
            return 0

        new_command = " ".join(str(part) for part in new["argv"])
        lines = [
            self.ui.c("Name       ", ui.MUTED) + entry.name,
            self.ui.c("Mechanism  ", ui.MUTED) + entry.label,
            self.ui.c("Command    ", ui.MUTED) + (entry.command or "(not detected)"),
        ]
        if current["mode"] != "normal" or new["mode"] != "normal":
            lines.append(self.ui.c("Start mode ", ui.MUTED) + current["mode"])
        lines += [
            self.ui.c("new name   ", ui.ACCENT) + new["name"],
            self.ui.c("new command", ui.ACCENT) + new_command,
            self.ui.c("new mode   ", ui.ACCENT) + new["mode"],
            self.ui.c("new mech.  ", ui.ACCENT)
            + model.BACKEND_LABELS.get(new["mechanism"], new["mechanism"]),
        ]
        self.ui.blank()
        self.ui.box("EDIT " + entry.id, lines, accent=ui.WARN)
        confirmed = opts.get("yes") or self.assume_yes
        if not confirmed:
            if not self.ui.out_is_tty:
                self.ui.error("Confirmation required. Add --yes to edit an entry.")
                return 1
            if not self.ui.confirm("Rewrite the entry with the new values?", default=False):
                self.ui.info("Nothing was changed.")
                return 0

        was_enabled = entry.enabled
        self.ui.blank()
        try:
            if entry.backend == "xdg":
                backends.remove_xdg(self.cfg, entry, self.ui)
            elif entry.backend in ("systemd-system", "systemd-user"):
                backends.remove_systemd(self.cfg, entry, self.ui)
            elif entry.backend == "cron":
                backends.remove_cron(self.cfg, entry, self.ui)
            elif entry.backend == "rclocal":
                backends.remove_rclocal(self.cfg, entry, self.ui)
            elif entry.backend == "initd":
                backends.remove_initd(self.cfg, entry, self.ui)
            else:
                raise backends.BackendError("Unknown mechanism.")
        except (backends.BackendError, ConfigError, OSError) as exc:
            self.ui.error(str(exc))
            return 1
        result = self._perform_add_as(
            new["name"], new["argv"], new["workdir"], new["mechanism"], new["mode"])
        if not was_enabled and result == 0:
            # a previously disabled entry stays disabled after the rewrite
            self.reload(animated=False)
            for fresh in self.entries:
                if (fresh.backend == new["mechanism"]
                        and fresh.name == new["name"]
                        and (fresh.command or "").strip() == new_command.strip()):
                    self._set_enabled(fresh, False)
                    self.ui.info("The entry was disabled before - it stays disabled.")
                    break
        return result

    # ---------------------------------------------------------------- programs
    def _discover_programs(self):
        total = 4
        progress = None
        if self.ui.out_is_tty:
            progress = self.ui.progress("Collecting installed programs", total)

        def on_step(label):
            if progress is not None:
                progress.advance(label)

        found = programs.discover(self.cfg, on_step=on_step)
        if progress is not None:
            progress.close("done")
        return found

    def cmd_programs(self, args):
        opts, positionals = self._parse(
            args, bool_flags={"--json": "json"}, value_flags={"--limit": "limit"}
        )
        query = " ".join(positionals)
        found = self._discover_programs()
        matches = programs.filter_programs(found, query)
        limit = int(opts.get("limit", 0) or 0)
        if limit > 0:
            matches = matches[:limit]
        if opts.get("json"):
            self.ui.write(
                json.dumps(
                    [
                        {
                            "name": program.name,
                            "command": program.command,
                            "source": program.source,
                            "description": program.description,
                        }
                        for program in matches
                    ],
                    indent=2,
                )
            )
            return 0
        self.ui.blank()
        self.ui.write(
            "  " + self.ui.c("INSTALLED PROGRAMS", ui.BRAND, 1)
            + "   " + self.ui.c("%d match(es)" % len(matches), ui.MUTED)
        )
        self.ui.blank()
        rows = []
        for index, program in enumerate(matches, 1):
            rows.append(
                [
                    str(index),
                    program.name,
                    program.source,
                    program.command,
                ]
            )
        self.ui.table(
            ["#", "NAME", "SOURCE", "COMMAND"], rows, widths=[5, 28, 12, 55]
        )
        if not matches:
            self.ui.info("No program matches '%s'." % query)
        else:
            self.ui.blank()
            self.ui.info(
                "Use 'add <path>' for a script, or 'pick' to choose one of these programs."
            )
        return 0

    # ------------------------------------------------------------------- add
    def cmd_add(self, args):
        opts, positionals = self._parse(
            args,
            value_flags={
                "--name": "name",
                "-n": "name",
                "--args": "args",
                "--workdir": "workdir",
                "-w": "workdir",
                "--mechanism": "mechanism",
                "-m": "mechanism",
                "--mode": "mode",
                "--run-as": "run_as",
            },
            bool_flags={"--yes": "yes", "-y": "yes"},
        )
        mode = opts.get("mode") or "normal"
        if mode not in config.LAUNCHER_MODES:
            self.ui.error("Unknown start mode: %s (normal, minimized or headless)" % mode)
            return 1
        if mode != "normal" and (opts.get("mechanism") or self.auto_mechanism()) != "xdg":
            self.ui.error(
                "Start modes only work with the desktop (XDG) mechanism - "
                "login-time GUI entries. Choose --mechanism xdg or leave the mode at normal."
            )
            return 1
        if opts.get("yes"):
            self.assume_yes = True
        if opts.get("mechanism"):
            mechanism = self._normalize_mechanism(opts["mechanism"])
        else:
            mechanism = None
        if positionals:
            raw_path = positionals[0]
            extra = positionals[1:]
            prepared = self.prepare_path(
                raw_path, interactive=not self.assume_yes and self.ui.out_is_tty
            )
            if prepared is None:
                return 1
            name = opts.get("name") or prepared.default_name
            if opts.get("args"):
                try:
                    extra_args = shlex.split(opts["args"])
                except ValueError as exc:
                    self.ui.error("Cannot parse --args: %s" % exc)
                    return 1
            else:
                extra_args = extra
            workdir = opts.get("workdir") or prepared.workdir
            run_user = None
            run_as_flag, flag_error = self._resolve_run_as_flag(opts.get("run_as"))
            if flag_error:
                self.ui.error(flag_error)
                return 1
            if mechanism is not None:
                mech = mechanism
                if run_as_flag:
                    run_user = run_as_flag
            elif run_as_flag:
                run_user = run_as_flag
                mech = self._user_mechanism()
            elif (
                self.cfg.is_root and self.ui.out_is_tty and not self.assume_yes
                and self.cfg.human_users()
            ):
                answer, chosen_user = self._ask_run_as()
                if answer is None:
                    self.ui.info("Nothing was changed.")
                    return 0
                if answer == "user":
                    run_user = chosen_user
                    mech = self._user_mechanism()
                else:
                    mech = self.auto_mechanism()
            else:
                mech = self.auto_mechanism()
            if mode != "normal" and mech != "xdg":
                self.ui.error(
                    "Start modes only work with the desktop (XDG) mechanism - "
                    "login-time GUI entries."
                )
                return 1
            self.show_add_summary(name, prepared.argv + extra_args, workdir, mech, mode=mode, run_user=run_user)
            if self.ui.out_is_tty and not self.assume_yes:
                if not self.ui.confirm("Create this autostart entry?", default=True):
                    self.ui.info("Nothing was changed.")
                    return 0
            return self.perform_add(name, prepared.argv + extra_args, workdir, mech, mode=mode, run_user=run_user)
        return self.guided_add(mechanism, mode=mode)

    def cmd_pick(self, args):
        opts, _pos = self._parse(
            args,
            value_flags={
                "--name": "name", "-n": "name",
                "--mechanism": "mechanism", "-m": "mechanism",
                "--mode": "mode",
                "--run-as": "run_as",
            },
            bool_flags={"--yes": "yes", "-y": "yes"},
        )
        if opts.get("yes"):
            self.assume_yes = True
        found = self._discover_programs()
        selected = self.pick_program(found)
        if selected is None:
            return 0
        run_user = None
        run_as_flag, flag_error = self._resolve_run_as_flag(opts.get("run_as"))
        if flag_error:
            self.ui.error(flag_error)
            return 1
        if opts.get("mechanism"):
            mechanism = self._normalize_mechanism(opts["mechanism"])
            if run_as_flag:
                run_user = run_as_flag
        elif run_as_flag:
            run_user = run_as_flag
            mechanism = self._user_mechanism()
        elif (
            self.cfg.is_root and self.ui.out_is_tty and not self.assume_yes
            and self.cfg.human_users()
        ):
            answer, chosen_user = self._ask_run_as()
            if answer is None:
                self.ui.info("Nothing was changed.")
                return 0
            if answer == "user":
                run_user = chosen_user
                mechanism = self._user_mechanism()
            else:
                mechanism = self.auto_mechanism()
        else:
            mechanism = self.auto_mechanism()
        name = opts.get("name") or selected.name
        workdir = self.cfg._home_of(run_user) if run_user else self.cfg.home
        if selected.needs_display and not self.cfg.session_desktop:
            self.ui.blank()
            self.ui.warn(
                "This is a graphical program but no desktop session is running."
            )
            if self.ui.out_is_tty and not self.ui.confirm(
                "Add it anyway?", default=False
            ):
                self.ui.info("Nothing was changed.")
                return 0
        mode = opts.get("mode") or "normal"
        if mode not in config.LAUNCHER_MODES:
            self.ui.error("Unknown start mode: %s" % mode)
            return 1
        if mode != "normal" and mechanism != "xdg":
            self.ui.error("Start modes only work with the desktop (XDG) mechanism.")
            return 1
        self.show_add_summary(name, selected.argv, workdir, mechanism, mode=mode, run_user=run_user)
        if self.ui.out_is_tty and not self.assume_yes:
            if not self.ui.confirm("Create this autostart entry?", default=True):
                self.ui.info("Nothing was changed.")
                return 0
        return self.perform_add(name, selected.argv, workdir, mechanism, mode=mode, run_user=run_user)

    def _normalize_mechanism(self, value):
        key = MECHANISM_ALIASES.get(str(value).strip().lower())
        if not key:
            raise UsageError("Unknown mechanism: %s" % value)
        return key

    def mechanism_available(self, key):
        if key == "xdg":
            return True
        if key == "systemd-system":
            return self.cfg.is_root and self.cfg.has_systemd() and bool(self.cfg.systemctl)
        if key == "systemd-user":
            return self.cfg.has_systemd() and bool(self.cfg.systemctl)
        if key == "cron":
            return bool(self.cfg.crontab)
        if key == "rclocal":
            return self.cfg.is_root
        if key == "initd":
            return self.cfg.is_root and bool(self.cfg.update_rcd)
        return False

    def auto_mechanism(self):
        if self.cfg.is_root and self.cfg.has_systemd() and self.cfg.systemctl:
            return "systemd-system"
        if self.cfg.session_desktop:
            return "xdg"
        if self.cfg.crontab:
            return "cron"
        if self.cfg.has_systemd() and self.cfg.systemctl:
            return "systemd-user"
        if self.cfg.is_root and os.path.exists(self.cfg.rc_local):
            return "rclocal"
        if self.cfg.is_root and self.cfg.update_rcd:
            return "initd"
        return "xdg"

    def mechanism_reason(self, key):
        reasons = {
            "systemd-system": "root session with systemd - starts at boot",
            "xdg": "graphical session - login autostart",
            "cron": "headless system with cron - starts at boot",
            "systemd-user": "systemd user manager - starts at login",
            "rclocal": "rc.local fallback",
            "initd": "SysV fallback",
        }
        if key == "xdg" and not self.cfg.session_desktop:
            return "no desktop session detected - entry starts at login"
        return reasons.get(key, "")

    def _user_mechanism(self):
        """Default mechanism for a user-owned entry (login time)."""
        return "xdg" if self.cfg.session_desktop else "systemd-user"

    def _ask_run_as(self):
        """Root flow: which account should run the new entry?

        The choice is a LIST of the known accounts on this machine
        (root first, then every human login account). Returns
        ("root", None) or ("user", name); (None, None) means the
        user cancelled. Without any human login account the question
        is skipped and root is used.
        """
        users = self.cfg.human_users()
        if not users:
            return "root", None
        choices = run_as_choices(self.cfg)
        lines = ["Who should run the new entry?", ""]
        for index, (name, description) in enumerate(choices, 1):
            lines.append(
                self.ui.c(str(index), ui.ACCENT, 1)
                + "  " + self.ui.c(name, ui.ACCENT, 1)
                + (" - " + description if description else "")
            )
        lines.append(self.ui.c("or", ui.MUTED) + "  type any other user name")
        lines.append(self.ui.c("q", ui.MUTED) + "  Cancel")
        self.ui.blank()
        self.ui.box("RUN AS", lines, accent=ui.ACCENT)
        by_number = {str(index): name for index, (name, _d) in enumerate(choices, 1)}
        by_name = {name for name, _d in choices}
        while True:
            answer = self.ui.ask("Run as", default="1")
            if answer.lower() in ("q", "quit", "cancel"):
                return None, None
            if answer in by_number:
                name = by_number[answer]
                return ("root", None) if name == "root" else ("user", name)
            name = answer.strip()
            if name in by_name:
                return ("root", None) if name == "root" else ("user", name)
            try:
                pwd.getpwnam(name)
            except KeyError:
                self.ui.error("There is no user account '%s'." % name)
                continue
            return "user", name

    def _resolve_run_as_flag(self, value):
        """Turns the --run-as flag into (run_user_or_None, error_text)."""
        value = (value or "").strip()
        if not value:
            return None, ""
        if value == "root":
            return None, ""
        if value == "user":
            if not self.cfg.human_users():
                return None, "No user account exists on this machine - use --run-as root."
            return self.cfg.target_user, ""
        try:
            pwd.getpwnam(value)
        except KeyError:
            return None, "Unknown user: %s" % value
        return value, ""

    def show_add_summary(self, name, argv, workdir, mechanism, mode="normal", run_user=None):
        lines = [
            self.ui.c("Name       ", ui.MUTED) + name,
            self.ui.c("Command    ", ui.MUTED) + backends.join_command(argv),
        ]
        if self.cfg.is_root:
            lines.append(self.ui.c("Run as     ", ui.MUTED) + (run_user or "root"))
        lines.extend([
            self.ui.c("Mechanism  ", ui.MUTED) + model.BACKEND_LABELS.get(mechanism, mechanism),
            self.ui.c("Reason     ", ui.MUTED) + self.mechanism_reason(mechanism),
        ])
        if mechanism == "xdg":
            lines.append(self.ui.c("Start mode ", ui.MUTED) + mode)
        if workdir:
            lines.append(self.ui.c("Directory  ", ui.MUTED) + workdir)
        self.ui.blank()
        self.ui.box("NEW AUTOSTART ENTRY", lines, accent=ui.ACCENT)

    def guided_add(self, forced_mechanism=None, forced_mode=None):
        self.ui.blank()
        self.ui.box(
            "ADD AUTOSTART ENTRY",
            [
                "Add a program or script that should start automatically.",
                "",
                self.ui.c("1", ui.ACCENT, 1) + "  Program or script by path",
                self.ui.c("2", ui.ACCENT, 1) + "  Choose from installed programs",
                self.ui.c("q", ui.MUTED) + "  Cancel",
            ],
            accent=ui.ACCENT,
        )
        choice = self.ui.ask("Source", default="1")
        if choice.lower() in ("q", "quit", "cancel"):
            raise Cancelled()
        prepared = None
        picked = None
        if choice == "2":
            found = self._discover_programs()
            picked = self.pick_program(found)
            if picked is None:
                raise Cancelled()
        else:
            path = self.ui.ask("Path to program or script (absolute or ~)")
            if not path:
                raise Cancelled()
            prepared = self.prepare_path(path, interactive=True)
            if prepared is None:
                return 1

        self.ui.blank()
        if picked is not None:
            default_name = picked.name
            argv = list(picked.argv)
            workdir = self.cfg.home
        else:
            default_name = prepared.default_name
            argv = list(prepared.argv)
            workdir = prepared.workdir
        name = self.ui.ask("Display name", default=default_name)
        args_text = self.ui.ask(
            "Extra arguments (optional)", default="", allow_empty=True
        )
        if args_text:
            try:
                argv += shlex.split(args_text)
            except ValueError as exc:
                self.ui.error("Cannot parse the arguments: %s" % exc)
                return 1
        if picked is not None and picked.needs_display and not self.cfg.session_desktop:
            self.ui.warn("This program probably needs a graphical desktop session.")
            if not self.ui.confirm("Continue anyway?", default=False):
                raise Cancelled()

        # Run as (root or a normal user): root creating an entry can
        # decide whether it belongs to the system (root, boot) or to a
        # login account (user, login). The choice picks the matching
        # default mechanism; it can still be changed below.
        run_user = None
        mechanism = forced_mechanism
        if mechanism is None:
            mechanism = self.auto_mechanism()
            if self.cfg.is_root:
                answer, chosen_user = self._ask_run_as()
                if answer is None:
                    raise Cancelled()
                if answer == "user":
                    run_user = chosen_user
                    mechanism = self._user_mechanism()
        if run_user and picked is not None:
            # A picked program runs in the TARGET account's home, not in
            # the home of whoever started this tool.
            workdir = self.cfg._home_of(run_user)

        self.ui.blank()
        self.ui.write(
            "  " + self.ui.c("Mechanism", ui.MUTED) + "  "
            + self.ui.c(model.BACKEND_LABELS.get(mechanism, mechanism), ui.ACCENT)
            + "  " + self.ui.c("(" + self.mechanism_reason(mechanism) + ")", ui.MUTED)
        )
        if self.ui.confirm("Change the mechanism?", default=False):
            mechanism = self.choose_mechanism(mechanism)
            if mechanism is None:
                raise Cancelled()

        # Start mode (task 9): normal / minimized / headless. The question
        # comes AFTER the mechanism is final, so switching to the desktop
        # (XDG) mechanism reveals it (it was unreachable for root users
        # whose default mechanism is systemd - the box never showed).
        # Modes only work for XDG login entries; every other mechanism
        # gets a visible note instead, so the feature stays discoverable.
        mode = forced_mode or "normal"
        if mechanism == "xdg" and not forced_mode:
            self.ui.blank()
            self.ui.box(
                "START MODE",
                [
                    "How should the application start (autostart only - a",
                    "manual start by you is never touched)?",
                    "",
                    self.ui.c("1", ui.ACCENT, 1) + "  Normal - as always",
                    self.ui.c("2", ui.ACCENT, 1) + "  Minimized - window opens minimized",
                    self.ui.c("3", ui.ACCENT, 1) + "  Headless - runs WITHOUT a window",
                ],
                accent=ui.ACCENT,
            )
            mode_answer = self.ui.ask("Mode", default="1")
            mode = {"1": "normal", "2": "minimized", "3": "headless"}.get(mode_answer, "normal")
        elif mechanism != "xdg" and not forced_mode:
            self.ui.blank()
            self.ui.write(
                "  " + self.ui.c(
                    "Start modes (normal / minimized / headless) apply to desktop "
                    "autostart entries only - they need the login session.",
                    ui.MUTED,
                )
            )
        self.ui.blank()
        self.show_add_summary(name, argv, workdir, mechanism, mode=mode, run_user=run_user)
        if not self.ui.confirm("Create this autostart entry?", default=True):
            self.ui.info("Nothing was changed.")
            return 0
        return self.perform_add(name, argv, workdir, mechanism, mode=mode, run_user=run_user)

    def choose_mechanism(self, current):
        self.ui.blank()
        self.ui.section("Choose mechanism", "the automatic suggestion is marked")
        choices = []
        for index, (key, label, note) in enumerate(MECHANISMS, 1):
            available = self.mechanism_available(key)
            marker = self.ui.c("*", ui.OK, 1) if key == current else " "
            if not available:
                state = self.ui.c("unavailable", ui.MUTED)
            elif key == current:
                state = self.ui.c("suggested", ui.OK)
            else:
                state = self.ui.c("available", ui.MUTED)
            self.ui.write(
                "  %s %s  %-32s %-28s %s"
                % (marker, str(index), label, note, state)
            )
            choices.append((str(index), label, available))
        self.ui.blank()
        value = self.ui.ask("Number", default="")
        if not value:
            return current
        key = MECHANISM_ALIASES.get(value.lower())
        if not key:
            self.ui.error("Unknown number: %s" % value)
            return current
        if not self.mechanism_available(key):
            self.ui.error("That mechanism is not available on this system.")
            return current
        return key

    def prepare_path(self, raw, interactive=True):
        self.ui.blank()
        self.ui.step("Resolving the path")
        value = raw.strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        value = os.path.expandvars(value)
        if value == "~" or value.startswith("~/"):
            value = self.cfg.home + value[1:]
        else:
            value = os.path.expanduser(value)
        explicit = "/" in value
        if not os.path.isabs(value):
            if not explicit and shutil.which(value):
                path = shutil.which(value)
            else:
                path = os.path.abspath(value)
        else:
            path = os.path.abspath(value)

        self.ui.step("Checking the file")
        if os.path.islink(path) and not os.path.exists(path):
            try:
                target = os.readlink(path)
            except OSError:
                target = "?"
            self.ui.error("Broken symlink: %s -> %s" % (path, target))
            self.ui.info("Repair the link or choose the real file.")
            return None
        if not os.path.exists(path):
            self.ui.error("Path not found: %s" % path)
            if not explicit:
                self.ui.info("Use 'pick' to choose an installed program.")
            return None
        if os.path.isdir(path):
            self.ui.error("This is a directory, not a program or script: %s" % path)
            return None
        if not os.path.isfile(path):
            self.ui.error("Not a regular file: %s" % path)
            return None

        try:
            with open(path, "rb") as handle:
                head = handle.read(4096)
        except OSError as exc:
            self.ui.error("Cannot read the file: %s" % exc)
            return None
        binary = b"\x00" in head
        first_line = ""
        if head.startswith(b"#!"):
            end = head.find(b"\n")
            first_line = head[: end if end >= 0 else len(head)].decode(
                "utf-8", "replace"
            )
        executable = os.access(path, os.X_OK)
        notes = []
        argv = [path]

        if binary:
            if not executable:
                if interactive and self.ui.confirm(
                    "The program is not executable. Set the executable bit?",
                    default=True,
                ):
                    try:
                        os.chmod(path, os.stat(path).st_mode | 0o111)
                        executable = True
                        self.ui.ok("Executable bit set.")
                    except OSError as exc:
                        self.ui.error("chmod failed: %s" % exc)
                        return None
                if not executable:
                    self.ui.error("The program is not executable: %s" % path)
                    return None
            self.ui.step("Binary program detected")
        else:
            self.ui.step("Text file detected")
            if first_line:
                if executable:
                    self.ui.step("Executable script with shebang - starting directly")
                else:
                    self.ui.step("Not executable - starting through its interpreter")
                    try:
                        shebang = shlex.split(first_line[2:].strip())
                    except ValueError:
                        shebang = first_line[2:].strip().split()
                    if not shebang:
                        self.ui.error("The shebang line is empty.")
                        return None
                    interpreter = shebang[0]
                    if os.path.basename(interpreter) == "env":
                        probe = []
                        for part in shebang[1:]:
                            if part == "-S" or part.startswith("-") or "=" in part:
                                continue
                            probe.append(part)
                            break
                        if not probe:
                            self.ui.error("Cannot find an interpreter in the shebang.")
                            return None
                        if not self._interpreter_ok(probe[0]):
                            return None
                    elif not self._interpreter_ok(interpreter):
                        return None
                    argv = shebang + [path]
                    notes.append("started through " + " ".join(shebang))
            else:
                self.ui.step("No shebang line")
                extension = os.path.splitext(path)[1].lower()
                interpreters = {
                    ".py": "python3",
                    ".pl": "perl",
                    ".rb": "ruby",
                    ".js": "node",
                    ".php": "php",
                    ".lua": "lua",
                    ".sh": "/bin/bash",
                    ".bash": "/bin/bash",
                }
                interpreter = interpreters.get(extension, "/bin/bash")
                if not self._interpreter_ok(interpreter):
                    return None
                argv = [interpreter, path]
                notes.append("started through " + interpreter)
                if not executable:
                    notes.append("the executable bit is not set (not needed this way)")

        default_name = os.path.basename(path)
        stem, ext = os.path.splitext(default_name)
        if ext.lower() in (".sh", ".py", ".pl", ".rb", ".js", ".bash"):
            default_name = stem
        workdir = os.path.dirname(path) if explicit else self.cfg.home
        prepared = Prepared()
        prepared.argv = argv
        prepared.default_name = default_name
        prepared.workdir = workdir
        prepared.notes = notes
        prepared.path = path
        self.ui.ok("Target is usable: %s" % path)
        for note in notes:
            self.ui.info(note)
        return prepared

    def _interpreter_ok(self, interpreter):
        if "/" in interpreter:
            if os.path.exists(interpreter):
                return True
        elif shutil.which(interpreter):
            return True
        self.ui.error("Interpreter not found: %s" % interpreter)
        self.ui.info("Install it or start the file through /bin/bash.")
        return False

    def perform_add(self, name, argv, workdir, mechanism, mode="normal", run_user=None):
        if mechanism not in ("xdg", "systemd-system", "systemd-user", "cron", "rclocal", "initd"):
            self.ui.error("Unknown mechanism: %s" % mechanism)
            return 1
        if mode not in config.LAUNCHER_MODES:
            mode = "normal"
        if mode != "normal" and mechanism != "xdg":
            self.ui.error("Start modes only work with the desktop (XDG) mechanism.")
            return 1
        if run_user and mechanism in ("systemd-system", "rclocal", "initd"):
            self.ui.error(
                "The mechanism '%s' always runs as root - choose a user "
                "mechanism (desktop autostart, systemd user or cron) instead."
                % model.BACKEND_LABELS.get(mechanism, mechanism)
            )
            return 1
        if not self.mechanism_available(mechanism):
            self.ui.error(
                "The mechanism '%s' is not available here."
                % model.BACKEND_LABELS.get(mechanism, mechanism)
            )
            if mechanism in ("systemd-system", "rclocal", "initd") and not self.cfg.is_root:
                self.ui.info("Run the program with sudo, or use cron / desktop autostart.")
            return 1
        original_user = self.cfg.target_user
        retargeted = False
        if run_user and run_user != self.cfg.target_user:
            if not self.cfg.is_root:
                self.ui.error("Only root can create an entry for another user.")
                return 1
            self.cfg.retarget(run_user)
            retargeted = True
        try:
            return self._perform_add_as(name, argv, workdir, mechanism, mode)
        finally:
            if retargeted:
                # Back to the session view: 'list' keeps showing the
                # invoking account's entries afterwards.
                self.cfg.retarget(original_user)

    def _perform_add_as(self, name, argv, workdir, mechanism, mode):
        spec = backends.AddSpec(name, argv, workdir, mode=mode)
        marker = None
        backend = mechanism
        self.ui.blank()
        self.ui.section("Adding the entry", "every step is reported below")
        try:
            if mechanism == "xdg":
                marker, slug = backends.add_xdg(self.cfg, spec, self.ui)
            elif mechanism in ("systemd-system", "systemd-user"):
                marker, unit = backends.add_systemd(
                    self.cfg, "system" if mechanism == "systemd-system" else "user", spec, self.ui
                )
                marker = unit
            elif mechanism == "cron":
                created = backends.add_cron(self.cfg, spec, self.ui)
                marker = created.line_key if created else None
            elif mechanism == "rclocal":
                marker = backends.add_rclocal(self.cfg, spec, self.ui)
            elif mechanism == "initd":
                marker, slug = backends.add_initd(self.cfg, spec, self.ui)
        except (backends.BackendError, ConfigError, OSError) as exc:
            self.ui.blank()
            self.ui.error(str(exc))
            return 1

        self.ui.step("Verifying the new entry")
        self.reload(animated=False)
        entry = self._entry_for_add(backend, marker) if marker else None
        self.ui.blank()
        if entry is None:
            self.ui.ok("The entry was written, but it was not found in the rescan.")
            self.ui.info("Run 'list' or 'check' to look at the current state.")
            return 0
        lines = [
            self.ui.c("ID         ", ui.MUTED) + self.ui.c(entry.id, ui.ACCENT, 1),
            self.ui.c("Name       ", ui.MUTED) + entry.name,
            self.ui.c("Mechanism  ", ui.MUTED) + entry.label,
            self.ui.c("Command    ", ui.MUTED) + entry.command,
        ]
        if entry.path and entry.path != "crontab":
            lines.append(self.ui.c("File       ", ui.MUTED) + entry.path)
        self.ui.box("ENTRY CREATED", lines, accent=ui.OK)
        if entry.issues:
            self.ui.blank()
            self._print_entry_issues(entry)
        else:
            self.ui.ok("It will be started automatically at the next boot or login.")
        return 0

    # -------------------------------------------------------------- programs
    def pick_program(self, found):
        if not found:
            self.ui.warn("No installed programs were found.")
            return None
        query = ""
        page = 0
        page_size = 20
        while True:
            matches = programs.filter_programs(found, query)
            if not matches:
                self.ui.warn("No program matches '%s'." % query)
                query = ""
                page = 0
                continue
            pages = (len(matches) + page_size - 1) // page_size
            page = max(0, min(page, pages - 1))
            start = page * page_size
            chunk = matches[start:start + page_size]
            self.ui.blank()
            title = "INSTALLED PROGRAMS"
            self.ui.write(
                "  " + self.ui.c(title, ui.BRAND, 1)
                + "   " + self.ui.c("%d match(es)" % len(matches), ui.MUTED)
                + "   " + self.ui.c("page %d/%d" % (page + 1, pages), ui.MUTED)
            )
            rows = []
            for offset, program in enumerate(chunk):
                rows.append(
                    [
                        str(start + offset + 1),
                        program.name,
                        program.source,
                        program.command,
                    ]
                )
            self.ui.table(
                ["#", "NAME", "SOURCE", "COMMAND"], rows, widths=[5, 28, 12, 55]
            )
            self.ui.blank()
            self.ui.info(
                "Number = choose   n = next   p = previous   f = filter   q = cancel"
            )
            answer = self.ui.ask("Selection", default="")
            if not answer:
                continue
            lowered = answer.lower()
            if lowered in ("q", "quit", "cancel"):
                return None
            if lowered == "n":
                page += 1
                continue
            if lowered == "p":
                page -= 1
                continue
            if lowered == "f":
                query = self.ui.ask("Filter (empty = all)", default="", allow_empty=True)
                page = 0
                continue
            if answer.isdigit():
                index = int(answer) - 1
                if 0 <= index < len(matches):
                    return matches[index]
                self.ui.warn("Number out of range.")
                continue
            self.ui.warn("Please enter a number or n/p/f/q.")


# ---------------------------------------------------------------- entry point
def cli_help(ui_obj):
    ui_obj.write("  " + ui_obj.c(config.APP_NAME + " " + config.APP_VERSION, ui.BRAND, 1))
    ui_obj.write("  " + config.APP_TAGLINE)
    ui_obj.blank()
    ui_obj.write("  " + ui_obj.c("USAGE", ui.MUTED, 1))
    ui_obj.write("    autostart [command] [options]")
    ui_obj.write("    Without a command the interactive shell starts.")
    ui_obj.blank()
    rows = [[ui_obj.c(name, ui.ACCENT, 1), description] for name, description in COMMANDS]
    ui_obj.table(["COMMAND", "WHAT IT DOES"], rows, widths=[20, 80])
    ui_obj.blank()
    ui_obj.write("  " + ui_obj.c("GLOBAL OPTIONS", ui.MUTED, 1))
    ui_obj.write("    --no-color     disable ANSI colours")
    ui_obj.write("    --no-anim      disable progress bar animation")
    ui_obj.write("    --version      print the version")
    ui_obj.write("    --help         show this help")
    ui_obj.blank()
    ui_obj.write("  " + ui_obj.c("EXAMPLES", ui.MUTED, 1))
    ui_obj.write("    autostart --gui                  (GTK window)")
    ui_obj.write("    autostart add /home/pi/backup.sh")
    ui_obj.write("    autostart add --mechanism=cron /home/pi/backup.sh")
    ui_obj.write("    autostart add --mode=minimized firefox")
    ui_obj.write("    autostart pick")
    ui_obj.write("    autostart list --json")
    ui_obj.write("    autostart remove 3f9a1c")
    ui_obj.blank()
    ui_obj.write("  " + ui_obj.c(config.BRANDING, ui.MUTED))


def main(argv=None):
    tokens = list(sys.argv[1:] if argv is None else argv)
    color = None
    animate = None
    if "--no-color" in tokens:
        color = False
        tokens.remove("--no-color")
    if "--no-anim" in tokens:
        animate = False
        tokens.remove("--no-anim")
    # GUI (1.4.0): --gui/--root open the GTK window. --root comes from
    # the pkexec self-elevation of the GUI itself (system view).
    root_mode = "--root" in tokens
    if root_mode:
        tokens.remove("--root")
    wants_gui = "--gui" in tokens
    if wants_gui:
        tokens.remove("--gui")
    if wants_gui or (tokens and tokens[0] == "gui"):
        try:
            from . import gui
        except ImportError:
            ui_obj = ui.UI(color=color, animate=animate)
            ui_obj.error("GTK 3 is not available. Install python3-gi and "
                         "gir1.2-gtk-3.0, or use the terminal interface.")
            return 1
        return gui.main(root_mode=root_mode)
    ui_obj = ui.UI(color=color, animate=animate)
    if not tokens:
        cfg = config.Config()
        app = App(cfg, ui_obj)
        try:
            app.shell()
        except ExitRequested:
            print("")
        except (KeyboardInterrupt, EOFError):
            print("")
        return 0
    if tokens[0] in ("--help", "-h", "help"):
        cli_help(ui_obj)
        return 0
    if tokens[0] in ("--version", "-V", "version"):
        ui_obj.write("%s %s" % (config.APP_NAME, config.APP_VERSION))
        return 0
    cfg = config.Config()
    app = App(cfg, ui_obj, assume_yes=not ui_obj.out_is_tty)
    try:
        return app.execute(tokens)
    except ExitRequested:
        ui_obj.write("  " + ui_obj.c("Goodbye.", ui.BRAND, 1))
        return 0
    except UsageError as exc:
        ui_obj.error(str(exc))
        ui_obj.info("Run 'autostart --help' for the command list.")
        return 2
    except (backends.BackendError, ConfigError) as exc:
        ui_obj.error(str(exc))
        return 1
    except KeyboardInterrupt:
        ui_obj.blank()
        return 130
    except Exception as exc:  # pragma: no cover - defensive
        if cfg.debug:
            raise
        ui_obj.error("Unexpected error: %s" % exc)
        ui_obj.info("Set AUTOSTART_DEBUG=1 for a traceback.")
        return 1
