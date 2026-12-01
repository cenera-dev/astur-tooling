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
    import struct
    import subprocess
    import termios

WAIT_SECONDS = 30
DOWN = "\x1b[B"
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
        self.before = termios.tcgetattr(child)
        self.child = child

        def own_terminal():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        environment = {**os.environ, "TERM": "xterm"}
        environment.pop("COLUMNS", None)
        environment.pop("LINES", None)
        self.process = subprocess.Popen(
            [sys.executable, "-B", str(base.PROJECT / "asturtool.py")],
            cwd=self.project, stdin=child, stdout=child, stderr=child,
            env=environment, preexec_fn=own_terminal)
        self.output = ""
        self.addCleanup(self.close)

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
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
        # macOS closes the program only when somebody reads its last output.
        end = time.monotonic() + WAIT_SECONDS
        while self.process.poll() is None and time.monotonic() < end:
            if select.select([self.descriptor], [], [], 0.1)[0]:
                os.read(self.descriptor, 65536)
        self.assertEqual(self.process.poll(), 0)
        self.assertEqual(termios.tcgetattr(self.child)[:4], self.before[:4])


if __name__ == "__main__":
    unittest.main()
