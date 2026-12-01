"""Finds the newest release and the commands that install it.

It only shows the commands. On Windows a program cannot replace itself while it
runs, so an update from here could stop in the middle.
"""

import re
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .git import FETCH_TIMEOUT_SECONDS, git
from .output import EXIT_OK
from .process import command_text
from .terminal import printable
from .version import VERSION

REPOSITORY = "https://github.com/cenera-dev/astur-tooling.git"
RELEASE_TAG = re.compile(r"refs/tags/v((?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2})")


class Installation(Enum):
    PIPX = "pipx"
    UV = "uv"
    CLONE = "clone"
    PIP = "pip"


@dataclass(frozen=True)
class Update:
    text: str
    commands: tuple = ()


def _numbers(version):
    return tuple(int(part) for part in version.split("."))


def find_installation(package=Path(__file__).resolve().parent,
                      prefix=Path(sys.prefix)):
    if (package.parent / ".git").exists():
        return Installation.CLONE
    if (prefix / "pipx_metadata.json").is_file():
        return Installation.PIPX
    if (prefix / "uv-receipt.toml").is_file():
        return Installation.UV
    return Installation.PIP


def install_commands(version, installation):
    source = f"git+{REPOSITORY}@v{version}"
    if installation is Installation.PIPX:
        return (("pipx", "install", "--force", source),)
    if installation is Installation.UV:
        return (("uv", "tool", "install", "--force", source),)
    if installation is Installation.CLONE:
        clone = str(Path(__file__).resolve().parent.parent)
        return (("git", "-C", clone, "fetch", "--tags"),
                ("git", "-C", clone, "checkout", f"v{version}"))
    return ((sys.executable, "-m", "pip", "install", "--upgrade", source),)


def newest_release():
    listing = git(Path.home(), "ls-remote", "--tags", "--refs", REPOSITORY,
                  "refs/tags/v*", timeout=FETCH_TIMEOUT_SECONDS)
    references = [line.partition("\t")[2] for line in listing.splitlines()]
    matches = [RELEASE_TAG.fullmatch(reference) for reference in references]
    return max((match[1] for match in matches if match), key=_numbers,
               default="")


def find_update():
    newest = newest_release()
    if not newest:
        return Update(f"You have {VERSION}. There are no releases yet.")
    if _numbers(newest) < _numbers(VERSION):
        return Update(f"You have {VERSION}, which is newer than the newest "
                      f"release, {newest}.")
    if newest == VERSION:
        return Update(f"You have {VERSION}, the newest version.")
    return Update(f"You have {VERSION}. The newest version is {newest}. "
                  "Update it with:",
                  tuple(command_text(command) for command
                        in install_commands(newest, find_installation())))


def run_update(project, arguments):
    update = find_update()
    print(printable(update.text))
    for command in update.commands:
        print(f"  {printable(command)}")
    return EXIT_OK
