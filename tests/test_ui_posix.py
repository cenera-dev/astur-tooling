"""Drives the real program in a pseudo terminal."""

import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_submodules as base  # noqa: E402

if os.name != "nt":
    import fcntl
    import pty
    import select
    import signal
    import struct
    import subprocess
    import termios

WAIT_SECONDS = 30
DOWN = "\x1b[B"
# macOS takes the terminal away when the first process of its session ends. So
# this process starts the program, and compares the terminal after it. macOS
# can set other flags by itself, so it compares only what the program changes.
LEADER = """
import signal, subprocess, sys, termios

def state():
    values = termios.tcgetattr(0)
    return values[:3], values[3] & (termios.ICANON | termios.ECHO | termios.ISIG)

signal.signal(signal.SIGINT, lambda *_: None)
before = state()
code = subprocess.Popen(sys.argv[1:]).wait()
print("LEADER", "code", code, "restored", state() == before, flush=True)
"""
CONFIG = """
[[requires]]
name = "Python"
check = ["{python}", "--version"]
version = ">=3.11"

[build.profiles.debug]
steps = [["{python}", "-c", "print('COMPI' + 'LING')"]]

[build.profiles.slow]
steps = [["{python}", "-c", "import time; print('SLEE' + 'PING', flush=True); time.sleep(60)"]]
"""


@unittest.skipIf(os.name == "nt", "it needs a POSIX pseudo terminal")
class UiTest(base.RepositoryFixture):
    def setUp(self):
        super().setUp()
        self.configure(CONFIG)
        self.descriptor, child = pty.openpty()
        fcntl.ioctl(child, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        self.child = child

        def own_terminal():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        environment = {**os.environ, "TERM": "xterm"}
        environment.pop("COLUMNS", None)
        environment.pop("LINES", None)
        self.process = subprocess.Popen(
            [sys.executable, "-c", LEADER, sys.executable, "-B",
             str(base.PROJECT / "asturtool.py")],
            cwd=self.project, stdin=child, stdout=child, stderr=child,
            env=environment, preexec_fn=own_terminal)
        self.output = ""
        self.addCleanup(self.close)

    def close(self):
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self.process.wait()
        os.close(self.descriptor)
        os.close(self.child)

    # Looks only at what the program wrote after the last match.
    def expect(self, text):
        end = time.monotonic() + WAIT_SECONDS
        while text not in self.output:
            if time.monotonic() > end:
                self.fail(f"{text!r} is not in {self.output!r}")
            if select.select([self.descriptor], [], [], 0.1)[0]:
                self.output += os.read(self.descriptor, 65536).decode(
                    "utf-8", "replace")
        self.output = self.output.partition(text)[2]

    def send(self, keys):
        os.write(self.descriptor, keys.encode())

    def test_pages_keys_and_jobs(self):
        self.expect("enter")
        self.send(DOWN)
        self.expect("enter")
        self.send("\r")
        self.expect("requirements")
        self.expect("refresh")
        self.send("q")
        self.expect("developer tool")
        self.send("\r")
        self.expect("build  ")
        self.send("\r")
        self.expect("COMPILING")
        self.expect("Press Enter")
        self.send("\r")
        self.expect("debug is built")
        self.send(DOWN + "\r")
        self.expect("SLEEPING")
        self.send("\x03")
        self.expect("Press Enter")
        self.send("\r")
        self.expect("interrupted")
        self.send("q")
        self.expect("developer tool")
        self.send(DOWN * 3 + "\r")
        self.expect("add a submodule")
        for character in "file:///x/MyLib":
            self.send(character)
        self.expect("MyLib")
        self.send("\x1b")
        self.expect("developer tool")
        self.send("q")
        self.expect("LEADER code 0 restored True")


if __name__ == "__main__":
    unittest.main()
