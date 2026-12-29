# Made with Open Code (AI) for the world
"""Terminal user interface helpers.

Everything is plain ANSI: no curses, no external modules.  The screen is drawn
like a small desktop application (header, cards, tables, status chips) while
staying copy friendly when the output is piped.
"""

import os
import re
import shutil
import sys
import textwrap
import time

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
RESET = "\x1b[0m"

# 256 colour palette, chosen to stay readable on light and dark terminals.
ACCENT = 45
BRAND = 213
OK = 42
WARN = 214
ERR = 196
MUTED = 244
TEXT = 252
WHITE = 231
BLUE = 75

BANNER = [
    "  \u2554\u2550\u2557 \u2566 \u2566 \u2554\u2566\u2557 \u2554\u2550\u2557 \u2554\u2550\u2557 \u2554\u2566\u2557 \u2554\u2550\u2557 \u2566\u2550\u2557 \u2554\u2566\u2557",
    "  \u2560\u2550\u2563 \u2551 \u2551  \u2551  \u2551 \u2551 \u255a\u2550\u2557  \u2551  \u2560\u2550\u2563 \u2560\u2566\u255d  \u2551 ",
    "  \u2569 \u2569 \u255a\u2550\u255d  \u2569  \u255a\u2550\u255d \u255a\u2550\u255d  \u2569  \u2569 \u2569 \u2569\u255a\u2550  \u2569 ",
]


class ExitRequested(Exception):
    """User closed the prompt or asked to leave."""


class Cancelled(Exception):
    """User cancelled the current dialog."""


def strip_ansi(text):
    return ANSI_RE.sub("", text)


def vlen(text):
    return len(strip_ansi(text))


def truncate_visible(text, width):
    if width <= 0:
        return ""
    if vlen(text) <= width:
        return text
    out = []
    visible = 0
    index = 0
    while index < len(text) and visible < width - 1:
        if text[index] == "\x1b":
            match = ANSI_RE.match(text, index)
            if match:
                out.append(match.group(0))
                index = match.end()
                continue
        out.append(text[index])
        visible += 1
        index += 1
    out.append("\u2026")
    if "\x1b[" in "".join(out):
        out.append(RESET)
    return "".join(out)


def pad_visible(text, width):
    text = truncate_visible(text, width)
    return text + " " * max(0, width - vlen(text))


class Progress(object):
    """A simulated but truthful progress bar.

    Every source is a real scanning step; the bar simply visualises the steps
    that are actually executed.  On a non-interactive stream it degrades to one
    line per step so logs stay readable.
    """

    def __init__(self, ui, label, total, width=28):
        self.ui = ui
        self.label = label
        self.total = max(1, total)
        self.done = 0
        self.width = width
        self.finished = False
        self.started = time.time()
        self.delay = 0.0
        if ui.animate:
            self.delay = min(0.09, max(0.012, 0.55 / float(self.total)))
        self._render()

    def advance(self, text=""):
        self.done = min(self.total, self.done + 1)
        self._render(text)
        if self.delay:
            time.sleep(self.delay)

    def _render(self, text=""):
        if not self.ui.out_is_tty:
            if text:
                self.ui.step(text)
            return
        percent = int(round(100.0 * self.done / self.total))
        filled = int(round(self.width * self.done / float(self.total)))
        bar = "\u2588" * filled + "\u2591" * (self.width - filled)
        line = "  %s %s %3d%%  %s" % (
            self.ui.c("[", MUTED),
            self.ui.c(bar, ACCENT if self.done < self.total else OK),
            percent,
            text,
        )
        line += "%s" % (self.ui.c("]", MUTED),)
        sys.stdout.write("\r\x1b[2K" + truncate_visible(line, self.ui.width))
        sys.stdout.flush()

    def close(self, text=""):
        if self.finished:
            return
        self.done = self.total
        self._render(text)
        self.finished = True
        if self.ui.out_is_tty:
            sys.stdout.write("\n")
            sys.stdout.flush()


class UI(object):
    def __init__(self, color=None, animate=None, stream=None, width=None):
        self.stream = stream or sys.stdout
        self.out_is_tty = bool(getattr(self.stream, "isatty", lambda: False)())
        if color is None:
            color = (
                self.out_is_tty
                and not os.environ.get("NO_COLOR")
                and os.environ.get("TERM", "") != "dumb"
            )
        if animate is None:
            animate = self.out_is_tty and not os.environ.get("AUTOSTART_NO_ANIM")
        self.color = bool(color)
        self.animate = bool(animate)
        if width:
            self.width = max(48, int(width))
        else:
            try:
                self.width = shutil.get_terminal_size((100, 30)).columns
            except OSError:
                self.width = 100
            self.width = max(52, min(int(self.width), 118))

    # -------------------------------------------------------------- low level
    def c(self, text, *codes):
        if not self.color or not codes:
            return str(text)
        parts = []
        for code in codes:
            if code in (0, 1, 2, 3, 4, 5, 7, 9):
                parts.append(str(code))
            else:
                parts.append("38;5;%d" % int(code))
        return "\x1b[" + ";".join(parts) + "m" + str(text) + RESET

    def pill(self, text, background, foreground=16):
        if not self.color:
            return "[" + text + "]"
        return (
            "\x1b[48;5;%d;38;5;%d;1m" % (background, foreground)
            + " "
            + text
            + " "
            + RESET
        )

    def write(self, text=""):
        self.stream.write(text + "\n")
        self.stream.flush()

    def blank(self):
        self.write("")

    def rule(self, char="\u2500"):
        self.write("  " + self.c(char * (self.width - 2), MUTED))

    def section(self, title, subtitle=""):
        self.blank()
        line = "  \u25c8 " + self.c(title.upper(), BRAND, 1)
        if subtitle:
            line += "  " + self.c(subtitle, MUTED)
        self.write(line)
        self.write("  " + self.c("\u2500" * min(self.width - 2, 66), MUTED))

    # ------------------------------------------------------------------ cards
    def box(self, title="", lines=None, footer="", accent=BRAND):
        lines = lines or []
        width = max(30, min(self.width - 4, 96))
        content = width - 6
        if title:
            label = " " + title + " "
            fill = width - vlen(label) - 3
            top = (
                "\u256d\u2500"
                + self.c(label, accent, 1)
                + self.c("\u2500" * max(0, fill) + "\u256e", accent)
            )
        else:
            top = self.c("\u256d" + "\u2500" * (width - 2) + "\u256e", accent)
        bottom = self.c("\u2570" + "\u2500" * (width - 2) + "\u256f", accent)
        self.write("  " + top)
        for raw in lines:
            for part in self._wrap_line(raw, content):
                self.write(
                    "  "
                    + self.c("\u2502", accent)
                    + "  "
                    + pad_visible(part, content)
                    + "  "
                    + self.c("\u2502", accent)
                )
        if footer:
            self.write(
                "  " + self.c("\u251c" + "\u2500" * (width - 2) + "\u2524", accent)
            )
            for raw in self._wrap_line(footer, content):
                self.write(
                    "  "
                    + self.c("\u2502", accent)
                    + "  "
                    + pad_visible(raw, content)
                    + "  "
                    + self.c("\u2502", accent)
                )
        self.write("  " + bottom)

    @staticmethod
    def _wrap_line(text, width):
        plain = strip_ansi(text)
        if len(plain) <= width:
            return [text]
        wrapped = textwrap.wrap(
            plain,
            width=max(8, width),
            break_long_words=True,
            break_on_hyphens=False,
        ) or [""]
        if "\x1b[" not in text:
            return wrapped
        if len(wrapped) <= 1:
            return [truncate_visible(text, width)]
        cuts = []
        position = 0
        for part in wrapped[:-1]:
            index = plain.find(part, position)
            if index < 0:
                return [truncate_visible(text, width)]
            position = index + len(part)
            cuts.append(position)
        return UI._split_visible(text, cuts)

    @staticmethod
    def _split_visible(text, cuts):
        parts = []
        buffer = []
        visible = 0
        targets = iter(cuts)
        target = next(targets, None)
        index = 0
        while index < len(text):
            match = ANSI_RE.match(text, index)
            if match:
                buffer.append(match.group(0))
                index = match.end()
                continue
            if target is not None and visible >= target:
                parts.append("".join(buffer))
                buffer = []
                target = next(targets, None)
                while index < len(text):
                    match = ANSI_RE.match(text, index)
                    if match:
                        index = match.end()
                        continue
                    if text[index].isspace():
                        index += 1
                        visible += 1
                        continue
                    break
                continue
            buffer.append(text[index])
            visible += 1
            index += 1
        parts.append("".join(buffer))
        return [part for part in parts if part]

    def banner(self):
        for index, line in enumerate(BANNER):
            shade = BRAND if index % 2 == 0 else ACCENT
            self.write(self.c(line, shade, 1))
        self.write(
            "  "
            + self.c("MANAGER", WHITE, 1)
            + "   "
            + self.c("terminal edition", MUTED)
            + "   "
            + self.c("v" + _version(), MUTED)
        )

    def header(self, title, subtitle=""):
        self.blank()
        self.box(title, [subtitle] if subtitle else [], accent=ACCENT)

    # ------------------------------------------------------------------ steps
    def step(self, message):
        self.write("  " + self.c("\u25b8", ACCENT) + " " + message)

    echo = step

    def ok(self, message):
        self.write("  " + self.c("\u2713", OK, 1) + " " + message)

    def warn(self, message):
        self.write("  " + self.c("!", WARN, 1) + " " + message)

    def error(self, message):
        self.write("  " + self.c("\u2717", ERR, 1) + " " + message)

    def info(self, message):
        self.write("  " + self.c("\u00b7", MUTED) + " " + self.c(message, MUTED))

    def chip(self, text, kind="ok"):
        colors = {"ok": OK, "warn": WARN, "err": ERR, "info": ACCENT, "off": 240}
        foreground = 252 if kind == "off" else 16
        return self.pill(text, colors.get(kind, ACCENT), foreground)

    def badge(self, text, kind="info"):
        colors = {"ok": OK, "warn": WARN, "err": ERR, "info": BLUE, "off": 240}
        foreground = 252 if kind == "off" else 16
        return self.pill(text, colors.get(kind, BLUE), foreground)

    # ----------------------------------------------------------------- tables
    def table(self, headers, rows, widths=None, margin="  "):
        if not rows:
            self.info("Nothing to show.")
            return
        columns = len(headers)
        natural = []
        for index in range(columns):
            longest = vlen(headers[index])
            for row in rows:
                longest = max(longest, vlen(row[index]))
            natural.append(longest)
        limits = list(widths or natural)
        for index in range(columns):
            natural[index] = min(natural[index], limits[index])
        available = max(30, self.width - len(margin) - 2 * (columns - 1))
        while sum(natural) > available:
            widest = max(range(columns), key=lambda i: natural[i])
            if natural[widest] <= 4:
                break
            natural[widest] -= 1
        head = margin + ("  ".join(pad_visible(self.c(h.upper(), MUTED, 1), natural[i])
                                   for i, h in enumerate(headers)))
        self.write(head)
        self.write(margin + self.c("\u2500" * min(sum(natural) + 2 * (columns - 1),
                                                 self.width - len(margin)), MUTED))
        for row in rows:
            cells = []
            for index, cell in enumerate(row):
                cells.append(pad_visible(cell, natural[index]))
            self.write(margin + "  ".join(cells))

    # ------------------------------------------------------------------ input
    def ask(self, label, default=None, allow_empty=False):
        suffix = ""
        if default not in (None, ""):
            suffix = " " + self.c("[" + str(default) + "]", MUTED)
        prompt = "  " + self.c(label, TEXT, 1) + suffix + " "
        try:
            value = input(prompt)
        except EOFError:
            raise ExitRequested()
        value = value.strip()
        if not value and default is not None:
            return str(default)
        if not value and not allow_empty and default is None:
            return ""
        return value

    def ask_secret(self, label):
        import getpass as _getpass

        try:
            return _getpass.getpass("  " + label + " ")
        except EOFError:
            raise ExitRequested()

    def confirm(self, question, default=False):
        marker = "Y/n" if default else "y/N"
        while True:
            answer = self.ask(question + " " + self.c("[" + marker + "]", MUTED))
            if not answer:
                return default
            if answer.lower() in ("y", "yes", "j", "ja"):
                return True
            if answer.lower() in ("n", "no", "nein", "q", "quit"):
                return False
            self.warn("Please answer with y or n.")

    def choose(self, prompt, choices, default=None):
        """choices: list of (key, label, enabled). Returns key or None."""
        while True:
            answer = self.ask(prompt, default)
            if answer == "" and default is None:
                return None
            for key, _label, enabled in choices:
                if answer.lower() == str(key).lower():
                    if not enabled:
                        self.warn("That mechanism is not available here.")
                        break
                    return key
            else:
                self.warn("Unknown choice: %s" % answer)

    def press_enter(self, text="Press Enter to continue"):
        try:
            input("  " + self.c(text, MUTED) + " ")
        except EOFError:
            raise ExitRequested()

    def progress(self, label, total):
        return Progress(self, label, total)

    def clear(self):
        if self.out_is_tty:
            self.stream.write("\x1b[2J\x1b[H")
            self.stream.flush()


def _version():
    from . import config

    return config.APP_VERSION
