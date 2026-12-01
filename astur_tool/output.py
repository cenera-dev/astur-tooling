"""Exit codes and the lines that the commands print."""

import os
import sys

from .terminal import (enable_windows_codes, paint, printable, symbols,
                       uses_color)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


def print_error(text):
    print(f"asturtool: {printable(text)}", file=sys.stderr, flush=True)


def print_line(symbol, style, text):
    color = uses_color() and sys.stdout.isatty()
    if color and os.name == "nt":
        enable_windows_codes()
    print(f"{paint(symbols()[symbol], style, color)} {printable(text)}",
          flush=True)
