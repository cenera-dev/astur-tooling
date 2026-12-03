"""Draws full-screen frames and reads keys, with the standard library only.

A line is a list of (text, style) spans.
"""

import codecs
import os
import shutil
import signal
import sys
import time
import unicodedata
from contextlib import contextmanager

if os.name == "nt":
    import ctypes
    import msvcrt
else:
    import select
    import termios
    import tty

STYLES = {
    "": "", "bold": "1", "dim": "2", "title": "1;36", "accent": "36",
    "good": "32", "warn": "33", "bad": "31", "key": "1;36", "cursor": "1;36",
}

UNICODE_SYMBOLS = {
    "pointer": "❯", "on": "◉", "off": "◯", "good": "✔", "bad": "✖",
    "blocked": "▲", "up": "↑", "down": "↓", "arrow": "→", "line": "─",
    "cut": "…", "submenu": "›", "spinner": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏",
}
ASCII_SYMBOLS = {
    "pointer": ">", "on": "*", "off": "o", "good": "+", "bad": "x",
    "blocked": "!", "up": "^", "down": "v", "arrow": "->", "line": "-",
    "cut": "~", "submenu": "/", "spinner": "|/-\\",
}

ENTER_SCREEN = "\x1b[?1049h\x1b[?25l"
LEAVE_SCREEN = "\x1b[?25h\x1b[?1049l"
SPINNER_FRAMES_PER_SECOND = 12

CHARACTER_KEYS = {
    "\r": "enter", "\n": "enter", " ": "space", "\x1b": "esc", "\t": "tab",
    "\x03": "ctrl_c", "\x7f": "backspace", "\x08": "backspace",
}
WINDOWS_KEYS = {"H": "up", "P": "down", "I": "page_up", "Q": "page_down"}
ESCAPE_KEYS = {
    "[A": "up", "OA": "up", "[B": "down", "OB": "down", "[5~": "page_up",
    "[6~": "page_down",
}


def use_utf8_output():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def is_interactive():
    return (sys.stdin.isatty() and sys.stdout.isatty()
            and os.environ.get("TERM") != "dumb")


def uses_color():
    return "NO_COLOR" not in os.environ


def symbols():
    if "ASTURTOOL_ASCII" in os.environ:
        return ASCII_SYMBOLS
    return UNICODE_SYMBOLS


# Text from git can contain control characters that change the terminal.
def printable(text):
    return "".join(c for c in text if c.isprintable())


def _character_width(character):
    if unicodedata.combining(character):
        return 0
    return 2 if unicodedata.east_asian_width(character) in "WF" else 1


def text_width(text):
    return sum(_character_width(character) for character in text)


def cut_text(text, width):
    if text_width(text) <= width:
        return text
    mark = symbols()["cut"]
    kept = ""
    for character in text:
        if text_width(kept + character) > width - 1:
            break
        kept += character
    return kept + mark if width > 0 else ""


def pad_text(text, width):
    text = cut_text(text, width)
    return text + " " * (width - text_width(text))


def paint(text, style, color):
    if not color or not STYLES[style]:
        return text
    return f"\x1b[{STYLES[style]}m{text}\x1b[0m"


def render_line(spans, width, color):
    rendered = ""
    for text, style in spans:
        text = cut_text(printable(text), width)
        rendered += paint(text, style, color)
        width -= text_width(text)
        if width <= 0:
            break
    return rendered


# In a text field, letters keep their case and the space is a character.
def character_key(character, text):
    if text and character.isprintable():
        return ("text", character)
    return CHARACTER_KEYS.get(character, character.lower())


def spinner():
    frames = symbols()["spinner"]
    return frames[int(time.monotonic() * SPINNER_FRAMES_PER_SECOND)
                  % len(frames)]


def enable_windows_codes():
    output_handle, virtual_terminal = -11, 0x0004
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetStdHandle.restype = ctypes.c_void_p
    kernel.GetConsoleMode.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    handle = kernel.GetStdHandle(output_handle)
    mode = ctypes.c_ulong()
    if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
        return lambda: None
    kernel.SetConsoleMode(handle, mode.value | virtual_terminal)
    return lambda: kernel.SetConsoleMode(handle, mode.value)


class Terminal:
    def __init__(self):
        self._color = uses_color()
        self._last_frame = None
        self._interrupted = False
        self._restore = []

    def __enter__(self):
        try:
            self._enter()
        except BaseException:
            self.__exit__()
            raise
        return self

    def _enter(self):
        previous = signal.signal(signal.SIGINT, self._on_interrupt)
        self._restore.append(lambda: signal.signal(signal.SIGINT, previous))
        if os.name == "nt":
            self._restore.append(enable_windows_codes())
        else:
            self._enable_posix_keys()
        sys.stdout.write(ENTER_SCREEN)
        sys.stdout.flush()

    def __exit__(self, *_):
        try:
            sys.stdout.write(LEAVE_SCREEN)
            sys.stdout.flush()
        finally:
            while self._restore:
                self._restore.pop()()

    # For a program that writes to the normal screen. It stays there until the
    # user has read it.
    @contextmanager
    def suspended(self):
        self.__exit__()
        try:
            yield
            input("\nPress Enter to go back. ")
        except (EOFError, KeyboardInterrupt):
            pass
        finally:
            self._last_frame = None
            self.__enter__()

    def _on_interrupt(self, *_):
        self._interrupted = True

    def _enable_posix_keys(self):
        descriptor = sys.stdin.fileno()
        saved = termios.tcgetattr(descriptor)
        tty.setcbreak(descriptor)
        self._restore.append(
            lambda: termios.tcsetattr(descriptor, termios.TCSADRAIN, saved))

    def size(self):
        columns, rows = shutil.get_terminal_size()
        return columns, rows

    def draw(self, lines):
        columns, rows = self.size()
        # The last column stays empty, because some terminals wrap there.
        rendered = [render_line(line, columns - 1, self._color)
                    for line in lines[:rows]]
        frame = (columns, rows, rendered)
        if frame == self._last_frame:
            return
        self._last_frame = frame
        sys.stdout.write("\x1b[H" + "\x1b[K\r\n".join(rendered) + "\x1b[K\x1b[J")
        sys.stdout.flush()

    def read_key(self, timeout, text=False):
        key = self._wait_for_key(timeout, text)
        if self._interrupted:
            self._interrupted = False
            return "ctrl_c"
        return key

    def _wait_for_key(self, timeout, text):
        if os.name == "nt":
            return self._wait_for_windows_key(timeout, text)
        return self._wait_for_posix_key(timeout, text)

    def _wait_for_windows_key(self, timeout, text):
        deadline = time.monotonic() + timeout
        while not msvcrt.kbhit():
            if self._interrupted or time.monotonic() >= deadline:
                return None
            time.sleep(0.01)
        character = msvcrt.getwch()
        # Do not ask kbhit() for the second code: it does not see it.
        if character in ("\x00", "\xe0"):
            return WINDOWS_KEYS.get(msvcrt.getwch())
        return character_key(character, text)

    def _finish_character(self, descriptor, data):
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        character = decoder.decode(data)
        while not character:
            data = os.read(descriptor, 1)
            if not data:
                break
            character = decoder.decode(data)
        return character

    def _wait_for_posix_key(self, timeout, text):
        descriptor = sys.stdin.fileno()
        if not select.select([descriptor], [], [], timeout)[0]:
            return None
        first = os.read(descriptor, 1)
        if first == b"":
            return "ctrl_c"
        character = self._finish_character(descriptor, first)
        if character != "\x1b":
            return character_key(character, text)
        sequence = ""
        while select.select([descriptor], [], [], 0.03)[0]:
            sequence += os.read(descriptor, 1).decode("latin-1")
            # A sequence ends with a character from @ to ~.
            if sequence not in ("[", "O") and "@" <= sequence[-1] <= "~":
                break
        return ESCAPE_KEYS.get(sequence) if sequence else "esc"
