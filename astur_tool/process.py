"""Runs the commands of a project, without a shell."""

import os
import shlex
import subprocess
import sys

from .git import defer_interrupts, detached, kill_tree


class CommandError(Exception):
    pass


def _extensions(name):
    if os.name != "nt":
        return [""]
    known = [extension for extension in os.environ.get(
        "PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if extension]
    if name.lower().endswith(tuple(e.lower() for e in known)):
        return [""]
    return known


def _is_program(path):
    if os.path.isdir(path):
        return False
    # Windows app aliases, for example winget, are links that only exist.
    if os.name == "nt":
        return os.path.lexists(path)
    return os.path.isfile(path) and os.access(path, os.X_OK)


# Windows also searches the current folder, and then a file in a repository
# could replace a program. So this searches only the PATH.
def find_program(name, root):
    if os.path.basename(name) != name or "/" in name:
        folders = [str(root)]
    else:
        folders = [folder.strip('"') for folder
                   in os.environ.get("PATH", "").split(os.pathsep)]
        folders = [folder for folder in folders if os.path.isabs(folder)]
    for folder in folders:
        for extension in _extensions(name):
            path = os.path.join(folder, name + extension)
            if _is_program(path):
                return os.path.normpath(path)
    return None


def _prepare(command, root):
    parts = [part.replace("{python}", sys.executable) for part in command]
    program = find_program(parts[0], root)
    if program is None:
        raise CommandError(f"{parts[0]} not found")
    return [program, *parts[1:]]


def command_text(command):
    return (subprocess.list2cmdline(command) if os.name == "nt"
            else shlex.join(command))


def run_captured(command, root, timeout):
    prepared = _prepare(command, root)
    try:
        process = subprocess.Popen(
            prepared, cwd=root, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
            errors="replace", **detached())
    except OSError as error:
        raise CommandError(f"{command[0]} did not start: {error}") from None
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(process)
        raise CommandError(f"{command[0]} took too long") from None
    return process.returncode, stdout, stderr


# The command uses the terminal itself. Ctrl+C goes to the command, and this
# waits until it stops.
def run_live(command, root):
    prepared = _prepare(command, root)
    sys.stdout.flush()
    with defer_interrupts() as interrupted:
        try:
            process = subprocess.Popen(prepared, cwd=root)
        except OSError as error:
            raise CommandError(f"{command[0]} did not start: {error}") from None
        code = process.wait()
    if interrupted.is_set():
        raise KeyboardInterrupt
    return code
