"""Runs git without prompts and returns its output."""

import os
import signal
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

FETCH_TIMEOUT_SECONDS = 180
KILL_WAIT_SECONDS = 10

# User settings that would change what this tool reads, or make a command
# touch more than the tool checked.
FIXED_SETTINGS = (
    "color.ui=false", "log.showSignature=false", "core.quotePath=false",
    "submodule.recurse=false", "fetch.recurseSubmodules=false",
    "fetch.prune=false", "fetch.pruneTags=false",
    "remote.origin.prune=false", "remote.origin.pruneTags=false",
    "checkout.guess=false", "clone.defaultRemoteName=origin",
    "maintenance.auto=false", "gc.auto=0")

# The list of: git rev-parse --local-env-vars
REPOSITORY_VARIABLES = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT", "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE",
    "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE", "GIT_INDEX_FILE",
    "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX",
    "GIT_SHALLOW_FILE", "GIT_COMMON_DIR", "GIT_INTERNAL_SUPER_PREFIX",
    "GIT_NAMESPACE")


class GitError(Exception):
    pass


# The ceiling stops git from using a repository above the folder.
def _environment(folder, search_above):
    environment = {k: v for k, v in os.environ.items()
                   if k not in REPOSITORY_VARIABLES}
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["LC_ALL"] = "C"
    environment["GIT_LITERAL_PATHSPECS"] = "1"
    if not search_above:
        environment["GIT_CEILING_DIRECTORIES"] = str(
            Path(os.path.realpath(folder)).parent)
    return environment


# Ctrl+C in the terminal must not stop git in the middle of an update, so git
# runs in its own process group. The caller must also use defer_interrupts(),
# because Python kills the child when it raises KeyboardInterrupt.
def detached():
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


@contextmanager
def defer_interrupts():
    interrupted = threading.Event()
    previous = signal.signal(signal.SIGINT, lambda *_: interrupted.set())
    try:
        yield interrupted
    finally:
        signal.signal(signal.SIGINT, previous)


def kill_tree(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                       stdin=subprocess.DEVNULL, capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.communicate(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        pass


def _first_error_line(stderr):
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    for line in lines:
        if line.startswith(("fatal:", "error:")):
            return line
    return lines[-1] if lines else "git failed"


def git(folder, *arguments, accept=(0,), timeout=None, search_above=False,
        input_text=None):
    folder = os.path.realpath(folder)
    command = ["git", "-C", folder]
    for setting in FIXED_SETTINGS:
        command += ["-c", setting]
    command += arguments
    try:
        process = subprocess.Popen(
            command, stdin=(subprocess.DEVNULL if input_text is None
                            else subprocess.PIPE),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
            env=_environment(folder, search_above), **detached())
    except FileNotFoundError:
        raise GitError("git is not installed or not on the PATH") from None
    try:
        stdout, stderr = process.communicate(input_text, timeout)
    except subprocess.TimeoutExpired:
        kill_tree(process)
        raise GitError("the remote took too long") from None
    if process.returncode not in accept:
        raise GitError(_first_error_line(stderr))
    return stdout


# Writes only the remote-tracking branches, whatever the user settings say.
def fetch(folder, revision="+refs/heads/*:refs/remotes/origin/*"):
    git(folder, "fetch", "--quiet", "--no-prune", "--no-tags", "--refmap=",
        "--no-write-fetch-head", "--no-recurse-submodules", "origin", revision,
        timeout=FETCH_TIMEOUT_SECONDS)


def remote_has_branch(folder, branch):
    reference = f"refs/heads/{branch}"
    listing = git(folder, "ls-remote", "--heads", "origin", reference,
                  timeout=FETCH_TIMEOUT_SECONDS)
    return any(line.partition("\t")[2] == reference
               for line in listing.splitlines())


def repository_root(folder="."):
    top = git(folder, "rev-parse", "--show-toplevel", search_above=True)
    return Path(top.removesuffix("\n"))
