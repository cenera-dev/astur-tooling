"""Adds and removes git submodules.

Both stage the change and never commit it. Both check everything first, and
put the repository back when a step fails.
"""

import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from .git import FETCH_TIMEOUT_SECONDS, GitError, git
from .submodules import (DOWNLOAD_TIMEOUT_SECONDS, UNFINISHED_OPERATIONS,
                         Result, Status, find_submodules, git_directory,
                         inspect, nested_paths, old_repository, plural,
                         submodule_folder)

MODULES_FILE = ".gitmodules"
STAGED_TEXT = "Review with git status, then commit."
CHANGED_MEANWHILE = "it changed in the meantime: try again"


# Deletes also the read-only files that git makes on Windows.
def _delete_tree(folder):
    def retry(function, path, _):
        os.chmod(path, stat.S_IWRITE)
        function(path)

    shutil.rmtree(folder, onerror=retry)


def _parent_git_directory(root):
    return Path(git(root, "rev-parse", "--absolute-git-dir")
                .removesuffix("\n"))


# git stages the full .gitmodules, and that must not include other changes.
def _parent_problem(root):
    directory = _parent_git_directory(root)
    if any((directory / name).exists() for name in UNFINISHED_OPERATIONS):
        return "the repository has an unfinished merge, rebase or operation"
    if (root / MODULES_FILE).is_symlink():
        return f"{MODULES_FILE} is a link"
    state = git(root, "status", "--porcelain", "--untracked-files=all",
                "--", MODULES_FILE)
    if state and state[1] != " ":
        return f"{MODULES_FILE} has changes that are not staged"
    return ""


def _has_config(root, name):
    pattern = rf"^submodule\.{re.escape(name)}\."
    return bool(git(root, "config", "--local", "--null", "--name-only",
                    "--get-regexp", pattern, accept=(0, 1)))


def _remove_config(root, name):
    if _has_config(root, name):
        git(root, "config", "--local", "--remove-section", f"submodule.{name}")


def _unstage(root, path):
    git(root, "update-index", "--force-remove", "--", path)


# --- add


def default_path(project, url):
    name = re.split(r"[/\\:]", url.strip().rstrip("/\\"))[-1]
    name = name.removesuffix(".git")
    if not name:
        return ""
    return f"{project.folder}/{name}" if project.folder else name


def _url_problem(url):
    if not url or url.startswith("-") or not url.isprintable():
        return "the URL is not valid"
    if re.match(r"[^/]+://[^/@]*:[^/]*@", url):
        return ("the URL has a password, and .gitmodules would publish it: "
                "use a credential helper")
    return ""


def _path_problem(project, path):
    pure = PurePosixPath(path)
    if (not pure.parts or pure.is_absolute() or PureWindowsPath(path).anchor
            or not path.isprintable() or path.startswith("-")
            or any(part == ".." or part.lower() == ".git"
                   for part in pure.parts)):
        return "the path is not valid"
    if project.folder and not path.startswith(project.folder + "/"):
        return f"the path must be below {project.folder} (asturtool.toml)"
    return ""


def _used_path_problem(root, path):
    folder = submodule_folder(root, path)
    if os.path.lexists(folder) and (not folder.is_dir()
                                    or any(folder.iterdir())):
        return f"{path} already exists"
    if git(root, "ls-files", "--", path):
        return f"git already tracks {path}"
    for parent in PurePosixPath(path).parents:
        if str(parent) != "." and os.path.lexists(root / parent / ".git"):
            return f"{parent} is another repository"
        if str(parent) != "." and (root / parent).exists() and not (
                root / parent).is_dir():
            return f"{parent} is a file"
    # A name inside the repository of another submodule, or around it.
    for other in find_submodules(root):
        first, second = path.casefold(), other.name.casefold()
        third = other.path.casefold()
        if any(first == used or first.startswith(used + "/")
               or used.startswith(first + "/") for used in (second, third)):
            return f"{path} conflicts with the submodule {other.path}"
    if os.path.lexists(old_repository(root, path)):
        return (f"an old repository of {path} exists: move "
                f"{old_repository(root, path)} first")
    if _has_config(root, path):
        return ("old settings exist. Remove them with: git config "
                f'--remove-section "submodule.{path}"')
    return ""


def clean_path(path):
    return "/".join(PurePosixPath(path.strip().replace("\\", "/")).parts)


def add_problem(project, url, path, branch):
    try:
        problem = _url_problem(url) or _path_problem(project, path)
        if not problem and branch:
            git(project.root, "check-ref-format", "--branch", branch)
        return (problem or _parent_problem(project.root)
                or _used_path_problem(project.root, path))
    except (GitError, OSError) as error:
        return str(error)


def _undo_add(root, path, folder, repository, old_modules):
    problems = []

    def attempt(step, *arguments):
        try:
            step(*arguments)
        except (GitError, OSError) as error:
            problems.append(str(error))

    def restore_modules():
        if old_modules is None:
            (root / MODULES_FILE).unlink(missing_ok=True)
            _unstage(root, MODULES_FILE)
        elif (root / MODULES_FILE).read_bytes() != old_modules:
            (root / MODULES_FILE).write_bytes(old_modules)
            git(root, "add", "--force", "--", MODULES_FILE)

    attempt(restore_modules)
    attempt(_unstage, root, path)
    attempt(_remove_config, root, path)
    for created in (folder, repository):
        if os.path.lexists(created):
            attempt(_delete_tree, created)
    return problems


# The checks show that the folder and the repository did not exist, so the undo
# deletes only what this call made.
def add_submodule(project, url, path, branch=""):
    problem = add_problem(project, url, path, branch)
    if problem:
        return Result(False, problem)
    root = project.root
    modules = root / MODULES_FILE
    try:
        folder = submodule_folder(root, path)
        repository = old_repository(root, path)
        old_modules = modules.read_bytes() if modules.exists() else None
    except (GitError, OSError) as error:
        return Result(False, str(error))
    options = ("--branch", branch) if branch else ()
    try:
        # git refuses to make the file when the last commit still has it.
        modules.touch()
        git(root, "submodule", "--quiet", "add", *options, "--name", path,
            "--", url, path, timeout=DOWNLOAD_TIMEOUT_SECONDS)
        commit = git(folder, "rev-parse", "HEAD").strip()
    except (GitError, OSError) as error:
        left = _undo_add(root, path, folder, repository, old_modules)
        text = str(error)
        if left:
            text += f". The undo is not complete: {'; '.join(left)}"
        return Result(False, text)
    return Result(True, f"added {commit[:7]}. {STAGED_TEXT}")


# --- remove


@dataclass
class Removal:
    status: Status
    problem: str = ""
    ignored: int = 0

    # What the user agreed to. A difference means that something changed.
    def same_as(self, other):
        return (not self.problem and not other.problem
                and self.status.head == other.status.head
                and self.status.recorded == other.status.recorded
                and self.status.present == other.status.present
                and self.ignored == other.ignored)


# Local branches, stashes, tags and the reflog: everything that only this
# repository has. It asks the remote, because the local copy can be old.
def _count_only_here(folder):
    listing = git(folder, "ls-remote", "--heads", "--tags", "origin",
                  timeout=FETCH_TIMEOUT_SECONDS)
    remote = [f"^{line.split()[0]}" for line in listing.splitlines() if line]
    return int(git(folder, "rev-list", "--count", "--ignore-missing", "--all",
                   "--reflog", "HEAD", "--stdin",
                   input_text="".join(line + "\n" for line in remote)))


def _ignored_files(folder):
    listing = git(folder, "ls-files", "-z", "--others", "--ignored",
                  "--exclude-standard")
    return [path for path in listing.split("\0") if path]


# git status does not show changes in files that have one of these flags.
def _has_hidden_flags(folder):
    listing = git(folder, "ls-files", "-v", "-z")
    return any(entry[0].islower() or entry[0] == "S"
               for entry in listing.split("\0") if entry)


def _check_present(root, removal):
    status = removal.status
    folder = submodule_folder(root, status.submodule.path)
    directory = git_directory(root, folder, status.submodule)
    if status.fetch_error:
        return "remote not reachable, so local work cannot be checked"
    if status.changed_files:
        return plural(status.changed_files, "uncommitted change")
    if status.unsafe:
        return status.unsafe
    # Only the submodule itself is checked for work that the remote lacks.
    if nested_paths(folder):
        return "it has nested submodules: remove it by hand"
    if (folder / ".git").is_dir():
        return ("its git directory is in its folder: run git submodule "
                "absorbgitdirs first")
    if (directory / "worktrees").is_dir() and any(
            (directory / "worktrees").iterdir()):
        return "it has other worktrees"
    if _has_hidden_flags(folder):
        return "it has files that git does not check for changes"
    only_here = _count_only_here(folder)
    if only_here:
        return (plural(only_here, "commit") + " not on the remote (branches, "
                "stashes, tags and reflog)")
    ignored = _ignored_files(folder)
    if any(path.endswith("/") for path in ignored):
        return "it contains another repository in an ignored folder"
    removal.ignored = len(ignored)
    return ""


def _check_absent(root, status):
    if status.unsafe:
        return status.unsafe
    if os.path.lexists(old_repository(root, status.submodule.name)):
        return "its old repository can have local work: download it first"
    return ""


def inspect_removal(project, submodule):
    removal = Removal(inspect(project.root, submodule))
    try:
        removal.problem = (_parent_problem(project.root)
                           or removal.status.error)
        if not removal.problem:
            removal.problem = (
                _check_present(project.root, removal)
                if removal.status.present
                else _check_absent(project.root, removal.status))
    except (GitError, OSError, ValueError) as error:
        removal.problem = str(error)
    return removal


# The worktrees of one repository share its settings.
def _has_other_worktrees(root):
    listing = git(root, "worktree", "list", "--porcelain")
    return sum(line.startswith("worktree ")
               for line in listing.splitlines()) > 1


# A rename moves all or nothing. A delete can stop in the middle, when a
# program has a file open, so it comes last.
def _remove(root, submodule):
    folder = submodule_folder(root, submodule.path)
    repository = old_repository(root, submodule.name)
    trash = Path(tempfile.mkdtemp(prefix="asturtool-removed-",
                                  dir=_parent_git_directory(root)))
    moves = []
    try:
        for source, name in ((folder, "files"), (repository, "repository")):
            if os.path.lexists(source):
                os.rename(source, trash / name)
                moves.append((source, trash / name))
        folder.mkdir(parents=True)
        git(root, "rm", "--quiet", "--force", "--", submodule.path)
    except BaseException:
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
        for source, moved in reversed(moves):
            os.rename(moved, source)
        trash.rmdir()
        raise
    return trash


def _clean_after_remove(root, submodule, trash):
    notes = []
    try:
        if _has_other_worktrees(root):
            notes.append("Its settings stay, because other worktrees use them.")
        else:
            _remove_config(root, submodule.name)
        modules = root / MODULES_FILE
        if modules.is_file() and not modules.read_bytes().strip():
            modules.unlink()
            _unstage(root, MODULES_FILE)
    except (GitError, OSError) as error:
        notes.append(f"The cleanup is not complete: {error}.")
    try:
        _delete_tree(trash)
    except OSError:
        notes.append(f"Delete this folder by hand: {trash}.")
    return notes


def remove_submodule(project, removal, delete_ignored=False):
    submodule = removal.status.submodule
    if removal.problem:
        return Result(False, removal.problem)
    if removal.ignored and not delete_ignored:
        return Result(False, plural(removal.ignored, "ignored file")
                      + " would be deleted")
    if not removal.same_as(inspect_removal(project, submodule)):
        return Result(False, CHANGED_MEANWHILE)
    try:
        trash = _remove(project.root, submodule)
    except (GitError, OSError) as error:
        return Result(False, f"{error}. Nothing was removed.")
    notes = _clean_after_remove(project.root, submodule, trash)
    return Result(True, " ".join(["removed.", STAGED_TEXT, *notes]))
