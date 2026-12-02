"""Finds, inspects and updates the git submodules of the repository.

The tool changes only a submodule that it fully understands: its own
repository, complete, clean and with nothing unpublished, and the same for
each nested submodule. It refuses every other state, and the user updates it
by hand. Nested submodules follow the commits that their parent records.
"""

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .git import GitError, fetch, git, remote_has_branch

DOWNLOAD_TIMEOUT_SECONDS = 600
MAX_LISTED_COMMITS = 50
CHANGED_MEANWHILE = "it changed in the meantime: refresh and try again"
GITLINK_MODE = "160000 "

# Files in the git directory that exist only during a merge, rebase, etc.
UNFINISHED_OPERATIONS = (
    "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
    "rebase-merge", "rebase-apply", "sequencer", "index.lock")


class Target(Enum):
    LATEST = "latest"
    RECORDED = "recorded"


class Action(Enum):
    DOWNLOAD = "download"
    UPDATE = "update"
    NONE = "none"
    BLOCKED = "blocked"


@dataclass
class Submodule:
    name: str
    path: str
    branch: str


@dataclass
class Move:
    """What changes between the current commit and another one."""

    commit: str = ""
    added: int = 0
    removed: int = 0
    log: list = field(default_factory=list)
    # A downloaded nested submodule that the commit does not have. git leaves
    # its folder, and deleting it could lose ignored files.
    dropped: str = ""


@dataclass
class Status:
    submodule: Submodule
    present: bool = False
    head: str = ""
    recorded: str = ""
    branch: str = ""
    branch_deleted: bool = False
    changed_files: int = 0
    unpushed: int = 0
    unsafe: str = ""
    to_latest: Move = field(default_factory=Move)
    to_recorded: Move = field(default_factory=Move)
    error: str = ""
    fetch_error: str = ""

    def move_to(self, target):
        return self.to_latest if target is Target.LATEST else self.to_recorded


@dataclass
class Plan:
    action: Action
    text: str

    @property
    def possible(self):
        return self.action in (Action.DOWNLOAD, Action.UPDATE)


def no_submodules_text(folder):
    place = f"in {folder}" if folder else "in this repository"
    return f"There are no submodules {place}."


@dataclass
class Result:
    ok: bool
    text: str


def plural(count, word):
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


# An empty folder means the full repository.
def find_submodules(root, folder=""):
    if not (root / ".gitmodules").is_file():
        return []
    listing = git(root, "config", "--file", ".gitmodules", "--null",
                  "--get-regexp", r"^submodule\..*\.(path|branch)$",
                  accept=(0, 1))
    values = {}
    for entry in filter(None, listing.split("\0")):
        key, _, value = entry.partition("\n")
        name, _, setting = key.removeprefix("submodule.").rpartition(".")
        values.setdefault(name, {})[setting] = value
    return [Submodule(name, settings["path"], settings.get("branch", ""))
            for name, settings in sorted(values.items()) if "path" in settings
            and (not folder or settings["path"].startswith(folder + "/"))]


# The real path is different when a part of the path is a link or a junction.
# Then the files can belong to another repository.
def _goes_through_link(path):
    expected = os.path.normpath(path)
    return os.path.normcase(os.path.realpath(expected)) != os.path.normcase(
        expected)


def submodule_folder(root, path):
    parts = Path(path).parts
    if Path(path).is_absolute() or ".." in parts or not parts:
        raise GitError("the path is outside the repository")
    expected = os.path.join(os.path.realpath(root), *parts)
    if _goes_through_link(expected):
        raise GitError("the path goes through a link")
    return Path(expected)


def _path_output(folder, *arguments):
    path = git(folder, *arguments).removesuffix("\n")
    if "�" in path:
        raise GitError("the path has characters that are not valid UTF-8")
    return Path(path)


def old_repository(root, name):
    path = _path_output(root, "rev-parse", "--git-path", f"modules/{name}")
    return Path(os.path.realpath(root)) / path


def _recorded_commit(root, submodule):
    listing = git(root, "ls-files", "--stage", "-z", "--", submodule.path)
    entries = [entry.partition("\t") for entry in listing.split("\0")]
    details = [entry.split() for entry, _, path in entries
               if path == submodule.path]
    if any(stage != "0" for _, _, stage in details):
        raise GitError("merge conflict in the parent repository")
    if not details or details[0][0] != GITLINK_MODE.strip():
        raise GitError("not recorded in the parent repository")
    return details[0][1]


def _same_path(first, second):
    return first.exists() and second.exists() and os.path.samefile(first,
                                                                   second)


# A damaged .git makes git use another repository, for example the parent.
def git_directory(root, folder, submodule):
    top = _path_output(folder, "rev-parse", "--show-toplevel")
    directory = _path_output(folder, "rev-parse", "--absolute-git-dir")
    owned = (folder / ".git", old_repository(root, submodule.name))
    if any(_goes_through_link(candidate) for candidate in owned):
        raise GitError("its git directory is a link: check it by hand")
    if not _same_path(top, folder) or not any(
            _same_path(directory, candidate) for candidate in owned):
        raise GitError("its git directory is not its own: check it by hand")
    if not (directory / "index").exists():
        raise GitError("incomplete download: repair it by hand")
    return directory


# A download into an empty folder, from a new clone, cannot replace anything.
def _unsafe_download(root, folder, submodule):
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        return "the folder has files but no repository: move them first"
    if os.path.lexists(old_repository(root, submodule.name)):
        return "an old repository exists: run git submodule update by hand"
    return ""


# git status alone can hide changes, because user settings can ignore
# untracked files and nested submodules.
def _count_changes(folder):
    return len(git(folder, "status", "--porcelain", "--untracked-files=all",
                   "--ignore-submodules=none").splitlines())


# A commit that a tag or a remote branch contains cannot be lost.
def _count_unpushed(folder):
    return int(git(folder, "rev-list", "--count", "HEAD", "--not",
                   "--remotes", "--tags"))


def nested_paths(folder):
    listing = git(folder, "ls-files", "--stage", "-z")
    return [path for entry, _, path in (
        line.partition("\t") for line in listing.split("\0") if line)
        if entry.startswith(GITLINK_MODE)]


def _unfinished(directory):
    return any((directory / name).exists() for name in UNFINISHED_OPERATIONS)


# The update moves nested submodules to the commits that the new commit
# records, so local work in them must be safe too. Uncommitted changes and
# moved nested submodules already count as changes of the submodule.
def _nested_problem(folder, prefix=""):
    for path in nested_paths(folder):
        name = prefix + path
        nested = submodule_folder(folder, path)
        if not os.path.lexists(nested / ".git"):
            continue
        if _goes_through_link(nested / ".git"):
            return f"nested submodule {name}: its git directory is a link"
        top = _path_output(nested, "rev-parse", "--show-toplevel")
        if not _same_path(top, nested):
            return f"nested submodule {name}: incomplete, check it by hand"
        directory = _path_output(nested, "rev-parse", "--absolute-git-dir")
        if _unfinished(directory):
            return (f"nested submodule {name}: unfinished merge, rebase or "
                    "other operation")
        unpushed = _count_unpushed(nested)
        if unpushed:
            return (f"nested submodule {name}: " +
                    plural(unpushed, "local commit") + " not pushed")
        problem = _nested_problem(nested, name + "/")
        if problem:
            return problem
    return ""


def _unsafe_state(folder, directory):
    if _unfinished(directory):
        return "unfinished merge, rebase or other operation"
    return _nested_problem(folder)


def _remote_branch(root, folder, submodule):
    if submodule.branch == ".":
        return git(root, "symbolic-ref", "--quiet", "--short", "HEAD",
                   accept=(0, 1)).strip() or "main"
    if submodule.branch:
        return submodule.branch
    head = git(folder, "symbolic-ref", "--quiet", "--short",
               "refs/remotes/origin/HEAD", accept=(0, 1)).strip()
    return head.removeprefix("origin/") or "main"


def _find_commit(folder, revision):
    return git(folder, "rev-parse", "--quiet", "--verify",
               f"{revision}^{{commit}}", accept=(0, 1, 128)).strip()


def _move(folder, commit):
    if not commit:
        return Move()
    removed, added = git(folder, "rev-list", "--left-right", "--count",
                         f"HEAD...{commit}").split()
    log = git(folder, "log", f"--max-count={MAX_LISTED_COMMITS}",
              "--format=%h%x09%cr%x09%s", f"HEAD..{commit}").splitlines()
    nested = nested_paths(folder)
    kept = set(git(folder, "ls-tree", "-r", "-z", "--name-only", commit,
                   "--", *nested).split("\0")) if nested else set()
    dropped = [path for path in nested if path not in kept
               and os.path.lexists(folder / path / ".git")]
    return Move(commit, int(added), int(removed),
                [line.split("\t", 2) for line in log
                 if line.count("\t") >= 2], dropped[0] if dropped else "")


def _try_fetch(folder, status):
    try:
        fetch(folder)
        status.branch_deleted = not remote_has_branch(folder, status.branch)
    except GitError as error:
        status.fetch_error = str(error)
        return
    if not _find_commit(folder, status.recorded):
        try:
            fetch(folder, status.recorded)
        except GitError:
            pass  # The plan reports that the commit is missing.


def _inspect_present(root, folder, status, use_network):
    directory = git_directory(root, folder, status.submodule)
    status.branch = _remote_branch(root, folder, status.submodule)
    if use_network:
        _try_fetch(folder, status)
    status.head = git(folder, "rev-parse", "HEAD").strip()
    status.changed_files = _count_changes(folder)
    status.unpushed = _count_unpushed(folder)
    status.unsafe = _unsafe_state(folder, directory)
    latest = _find_commit(folder, f"refs/remotes/origin/{status.branch}")
    status.to_latest = _move(folder, latest)
    status.to_recorded = _move(folder, _find_commit(folder, status.recorded))


def inspect(root, submodule, use_network=True):
    status = Status(submodule)
    try:
        folder = submodule_folder(root, submodule.path)
        status.recorded = _recorded_commit(root, submodule)
        status.present = os.path.lexists(folder / ".git")
        if status.present:
            _inspect_present(root, folder, status, use_network)
        else:
            status.unsafe = _unsafe_download(root, folder, submodule)
    except (GitError, OSError) as error:
        status.error = str(error)
    return status


def _unreachable_reason(status, target):
    found = bool(status.move_to(target).commit)
    if status.fetch_error and (target is Target.LATEST or not found):
        return "remote not reachable"
    if target is Target.LATEST and status.branch_deleted:
        return f"branch {status.branch} is not on the remote"
    if found:
        return ""
    if target is Target.LATEST:
        return f"branch {status.branch} is not on the remote"
    return "the remote did not give the recorded commit"


def _local_work_reason(status):
    if status.changed_files:
        return plural(status.changed_files, "uncommitted change")
    if status.unpushed:
        return plural(status.unpushed, "local commit") + " not pushed"
    return status.unsafe


def make_plan(status, target):
    if status.error:
        return Plan(Action.BLOCKED, status.error)
    if not status.present:
        if status.unsafe:
            return Plan(Action.BLOCKED, status.unsafe)
        return Plan(Action.DOWNLOAD, "not downloaded")
    reason = _unreachable_reason(status, target)
    if reason:
        return Plan(Action.BLOCKED, reason)
    move = status.move_to(target)
    local_work = _local_work_reason(status)
    if move.commit == status.head:
        return Plan(Action.NONE, "up to date" +
                    (f", {local_work}" if local_work else ""))
    if local_work:
        return Plan(Action.BLOCKED, local_work)
    if move.dropped:
        return Plan(Action.BLOCKED, f"the new commit removes nested submodule "
                    f"{move.dropped}: update it by hand")
    if target is Target.LATEST and move.removed:
        return Plan(Action.BLOCKED,
                    f"not on {status.branch}: update it by hand")
    if not move.removed:
        return Plan(Action.UPDATE, plural(move.added, "new commit"))
    if not move.added:
        return Plan(Action.UPDATE, "goes back " +
                    plural(move.removed, "commit"))
    return Plan(Action.UPDATE, "moves to another branch")


# On Windows, git only warns when it cannot replace a file that a program has
# open, so success from git does not mean that the files are the new ones.
def _verify_checkout(folder, commit):
    if git(folder, "rev-parse", "HEAD").strip() != commit:
        raise GitError("it is not on the expected commit: check it by hand")
    if _count_changes(folder):
        raise GitError("some files did not update: close programs that use "
                       "them, and check it with git status")


# Moves the nested submodules to the commits that the submodule records, and
# downloads the missing ones.
def _update_nested(folder):
    if nested_paths(folder):
        git(folder, "submodule", "update", "--init", "--recursive",
            "--checkout", timeout=DOWNLOAD_TIMEOUT_SECONDS)


def _download(root, folder, status):
    git(root, "submodule", "update", "--init", "--recursive", "--checkout",
        "--", status.submodule.path, timeout=DOWNLOAD_TIMEOUT_SECONDS)
    if not os.path.lexists(folder / ".git"):
        raise GitError("git did not download it")
    git_directory(root, folder, status.submodule)
    _verify_checkout(folder, status.recorded)
    return Result(True, f"downloaded {status.recorded[:7]}")


def _update(folder, status, target):
    commit = status.move_to(target).commit
    git(folder, "checkout", "--quiet", "--detach", "--no-overwrite-ignore",
        commit)
    _update_nested(folder)
    _verify_checkout(folder, commit)
    return Result(True, f"{status.head[:7]} to {commit[:7]}")


def apply_plan(root, status, target):
    plan = make_plan(status, target)
    if not plan.possible:
        return Result(False, plan.text)
    now = inspect(root, status.submodule, use_network=False)
    if (make_plan(now, target) != plan or now.head != status.head
            or now.recorded != status.recorded
            or now.move_to(target).commit != status.move_to(target).commit):
        return Result(False, CHANGED_MEANWHILE)
    try:
        folder = submodule_folder(root, status.submodule.path)
        if plan.action is Action.DOWNLOAD:
            return _download(root, folder, status)
        return _update(folder, status, target)
    except (GitError, OSError) as error:
        return Result(False, str(error))


# A download gets the recorded commit, so the target can need one more step.
def bring_to_target(root, status, target):
    first = make_plan(status, target)
    result = apply_plan(root, status, target)
    if not result.ok or first.action is not Action.DOWNLOAD:
        return result
    status = inspect(root, status.submodule)
    plan = make_plan(status, target)
    if plan.action is Action.NONE:
        return result
    if plan.action is not Action.UPDATE:
        return Result(False, f"{result.text}, but: {plan.text}")
    second = apply_plan(root, status, target)
    link = ", then " if second.ok else ", but: "
    return Result(second.ok, result.text + link + second.text)
