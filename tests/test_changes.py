"""Tests of add and remove, on real repositories in a temporary folder."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_submodules as base  # noqa: E402
from astur_tool import changes  # noqa: E402
from astur_tool.change_pages import AddPage, Phase, RemovePage  # noqa: E402
from astur_tool.git import GitError  # noqa: E402
from astur_tool.project import load_project  # noqa: E402
from astur_tool.terminal import Terminal, character_key  # noqa: E402


class ChangeTest(base.RepositoryFixture):
    def snapshot(self):
        files = sorted(
            str(path.relative_to(self.project))
            for path in self.project.rglob("*")
            if ("modules" in path.parts or ".git" not in path.parts)
            # A check can fetch, and that adds only these.
            and not {"objects", "remotes"} & set(path.parts))
        modules = self.project / ".gitmodules"
        return (files, self.git(self.project, "ls-files", "--stage"),
                modules.read_bytes() if modules.exists() else None,
                (self.project / ".git" / "config").read_text(),
                list((self.project / ".git").glob("asturtool-removed-*")))

    def assert_refused(self, text, *arguments):
        before = self.snapshot()
        result = self.asturtool(*arguments)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(text, result.stdout)
        self.assertEqual(self.snapshot(), before)

    def assert_ok(self, *arguments):
        result = self.asturtool(*arguments)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def finish(self, page):
        page._worker.join()
        page.update()


class AddTest(ChangeTest):
    def add(self, *arguments):
        return ("add", self.library.as_uri(), *arguments)

    def test_default_path_uses_config_folder(self):
        self.configure('[submodules]\nfolder = "extern"')
        self.assert_ok(*self.add())
        folder = self.project / "extern" / "library"
        self.assertEqual(self.git(folder, "rev-parse", "HEAD"), self.latest)
        self.assertIn("A  extern/library",
                      self.git(self.project, "status", "--porcelain"))

    def test_branch_is_recorded(self):
        self.assert_ok(*self.add("new", "--branch", "main"))
        self.assertEqual(self.git(
            self.project, "config", "-f", ".gitmodules",
            "submodule.new.branch"), "main")

    def test_path_outside_config_folder(self):
        self.configure('[submodules]\nfolder = "extern"')
        self.assert_refused("must be below extern", *self.add("other"))

    def test_wrong_paths(self):
        for path in ("../x", "C:/x", "/x", ".git/x", "a/.GIT"):
            with self.subTest(path=path):
                self.assert_refused("not valid", *self.add(path))

    def test_used_paths(self):
        (self.project / "full").mkdir()
        (self.project / "full" / "file").write_text("mine")
        self.assert_refused("already exists", *self.add("full"))
        self.assert_refused("already exists", *self.add("extern/lib"))
        self.assert_refused("another repository", *self.add("extern/lib/x"))

    def test_password_in_url(self):
        self.assert_refused("password", "add", "https://me:secret@host/x.git")

    def test_unstaged_gitmodules(self):
        with open(self.project / ".gitmodules", "a") as file:
            file.write("# mine\n")
        self.assert_refused("not staged", *self.add("new"))

    def test_failed_branch_is_undone(self):
        self.assert_refused("nope", *self.add("new", "--branch", "nope"))
        self.assert_ok(*self.add("new"))

    def test_failed_url_is_undone(self):
        missing = (self.project.parent / "missing").as_uri()
        self.assert_refused("", "add", missing, "new")

    def test_failure_after_git_is_undone(self):
        project = load_project(self.project)
        before = self.snapshot()
        real = changes.git

        def fail(folder, *arguments, **options):
            if arguments == ("rev-parse", "HEAD"):
                raise GitError("late failure")
            return real(folder, *arguments, **options)

        with mock.patch.object(changes, "git", fail):
            result = changes.add_submodule(project, self.library.as_uri(),
                                           "new")
        self.assertEqual((result.ok, result.text), (False, "late failure"))
        self.assertEqual(self.snapshot(), before)

    def test_failure_undo_keeps_staged_gitmodules(self):
        with open(self.project / ".gitmodules", "a") as file:
            file.write("# mine\n")
        self.git(self.project, "add", ".gitmodules")
        self.test_failure_after_git_is_undone()

    def test_page(self):
        page = AddPage(load_project(self.project), SimpleNamespace())
        for character in self.library.as_uri() + "X":
            page.on_key(("text", character))
        page.on_key("backspace")
        for _ in range(3):
            page.on_key("enter")
        self.assertIs(page._phase, Phase.CONFIRM, page._message)
        text = "".join(t for line in page.lines(120, 40) for t, _ in line)
        self.assertIn("Add library?", text)
        page.on_key("y")
        self.finish(page)
        self.assertIs(page._phase, Phase.DONE, page._message)
        self.assertTrue((self.project / "library" / "file.txt").exists())

    @unittest.skipUnless(os.name == "nt", "Windows keys")
    def test_arrow_when_kbhit_does_not_see_the_second_code(self):
        console = mock.Mock()
        console.kbhit.side_effect = [True, False]
        console.getwch.side_effect = ["\xe0", "P"]
        with mock.patch("astur_tool.terminal.msvcrt", console):
            self.assertEqual(Terminal().read_key(0.1), "down")

    def test_text_keys(self):
        self.assertEqual(character_key("Q", True), ("text", "Q"))
        self.assertEqual(character_key(" ", True), ("text", " "))
        self.assertEqual(character_key("Q", False), "q")
        self.assertEqual(character_key("\x08", True), "backspace")
        self.assertEqual(character_key("\r", True), "enter")


class RemoveTest(ChangeTest):
    REMOVE = ("remove", "extern/lib")

    def exclude(self, pattern):
        directory = Path(self.git(self.submodule, "rev-parse",
                                  "--absolute-git-dir"))
        (directory / "info" / "exclude").write_text(pattern + "\n")

    def local_commit(self):
        (self.submodule / "file.txt").write_text("mine")
        self.git(self.submodule, "commit", "--quiet", "-am", "mine")

    def assert_removed(self):
        self.assertFalse(self.submodule.exists())
        self.assertFalse((self.project / ".gitmodules").exists())
        directory = self.project / ".git"
        self.assertFalse((directory / "modules" / "extern" / "lib").exists())
        self.assertFalse(list(directory.glob("asturtool-removed-*")))
        self.assertNotIn("submodule", (directory / "config").read_text())
        self.assertEqual(
            self.git(self.project, "status", "--porcelain").split(),
            ["D", ".gitmodules", "D", "extern/lib"])

    def test_remove_then_add(self):
        self.assert_ok(*self.REMOVE)
        self.assert_removed()
        self.assert_ok("add", self.library.as_uri(), "extern/lib")
        self.assertEqual(self.head(), self.latest)

    def test_remove_then_failed_add(self):
        self.assert_ok(*self.REMOVE)
        self.assert_refused("nope", "add", self.library.as_uri(), "extern/lib",
                            "--branch", "nope")

    def test_other_submodule_stays(self):
        self.assert_ok("add", self.library.as_uri(), "other")
        self.assert_ok(*self.REMOVE)
        self.assertFalse(self.submodule.exists())
        self.assertTrue((self.project / "other" / "file.txt").exists())
        self.assertEqual(self.git(self.project, "submodule", "status")[1:],
                         f"{self.latest} other (heads/main)"[1:])

    def test_not_downloaded(self):
        self.clone()
        self.assert_ok(*self.REMOVE)
        self.assert_removed()

    def test_wrong_path(self):
        self.assertEqual(self.asturtool("remove", "nothing").returncode, 2)
        self.assertEqual(self.asturtool("remove", "--delete-ignored").returncode, 2)

    def test_outside_config_folder(self):
        self.configure('[submodules]\nfolder = "other"')
        self.assertEqual(self.asturtool(*self.REMOVE).returncode, 2)
        self.assertTrue(self.submodule.exists())

    def test_changed_and_untracked_files(self):
        (self.submodule / "new.txt").write_text("mine")
        self.assert_refused("1 uncommitted change", *self.REMOVE)

    def test_local_commit(self):
        self.local_commit()
        self.assert_refused("not on the remote", *self.REMOVE)

    def test_commit_on_another_branch(self):
        self.git(self.submodule, "checkout", "--quiet", "-b", "mine")
        self.local_commit()
        self.git(self.submodule, "checkout", "--quiet", "main")
        self.assert_refused("not on the remote", *self.REMOVE)

    def test_commit_only_in_reflog(self):
        self.local_commit()
        self.git(self.submodule, "reset", "--quiet", "--hard", self.recorded)
        self.assert_refused("not on the remote", *self.REMOVE)

    def test_commit_only_in_local_tag(self):
        self.local_commit()
        self.git(self.submodule, "tag", "mine")
        self.git(self.submodule, "reset", "--quiet", "--hard", self.recorded)
        self.git(self.submodule, "reflog", "expire", "--expire=now", "--all")
        self.assert_refused("not on the remote", *self.REMOVE)

    def test_stash(self):
        (self.submodule / "file.txt").write_text("mine")
        self.git(self.submodule, "stash", "--quiet")
        self.assert_refused("not on the remote", *self.REMOVE)

    def test_commit_that_the_remote_lost(self):
        self.git(self.library, "checkout", "--quiet", "--orphan", "fresh")
        self.commit("fresh")
        self.git(self.library, "branch", "--quiet", "-D", "main")
        self.assert_refused("not on the remote", *self.REMOVE)

    def test_hidden_change(self):
        self.git(self.submodule, "update-index", "--assume-unchanged",
                 "file.txt")
        (self.submodule / "file.txt").write_text("mine")
        self.assert_refused("does not check", *self.REMOVE)

    def test_remote_not_reachable(self):
        os.rename(self.library, self.library.parent / "moved")
        self.assert_refused("not reachable", *self.REMOVE)

    def test_ignored_files(self):
        self.exclude("*.log")
        (self.submodule / "a.log").write_text("mine")
        self.assert_refused("use --delete-ignored", *self.REMOVE)
        self.assert_ok(*self.REMOVE, "--delete-ignored")
        self.assert_removed()

    def test_ignored_repository(self):
        self.exclude("inner/")
        (self.submodule / "inner").mkdir()
        self.git(self.submodule / "inner", "init", "--quiet")
        self.assert_refused("another repository", *self.REMOVE,
                            "--delete-ignored")

    def test_unstaged_gitmodules(self):
        with open(self.project / ".gitmodules", "a") as file:
            file.write("# mine\n")
        self.assert_refused("not staged", *self.REMOVE)

    def test_nested_submodules_block(self):
        self.git(self.submodule, "submodule", "--quiet", "add",
                 self.library.as_uri(), "inner")
        self.git(self.submodule, "commit", "--quiet", "-m", "add inner")
        self.git(self.submodule, "push", "--quiet", "origin",
                 "HEAD:refs/heads/nested")
        self.git(self.project, "commit", "--quiet", "-am", "move library")
        self.assert_refused("it has nested submodules", *self.REMOVE)

    def test_old_repository_without_folder(self):
        self.git(self.project, "submodule", "deinit", "--quiet", "extern/lib")
        self.assert_refused("old repository", *self.REMOVE)

    @unittest.skipUnless(os.name == "nt", "only Windows locks open files")
    def test_open_file(self):
        with open(self.submodule / "file.txt"):
            self.assert_refused("Nothing was removed", *self.REMOVE)

    def test_git_failure_is_undone(self):
        project = load_project(self.project)
        submodule = changes.find_submodules(self.project)[0]
        removal = changes.inspect_removal(project, submodule)
        before = self.snapshot()
        real = changes.git

        def fail(folder, *arguments, **options):
            if arguments[0] == "rm":
                raise GitError("late failure")
            return real(folder, *arguments, **options)

        with mock.patch.object(changes, "git", fail):
            result = changes.remove_submodule(project, removal)
        self.assertFalse(result.ok)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.head(), self.recorded)

    def test_change_after_the_question(self):
        project = load_project(self.project)
        page = RemovePage(project, SimpleNamespace())
        page.on_key("enter")
        self.finish(page)
        self.assertIs(page._phase, Phase.CONFIRM, page._message)
        (self.submodule / "file.txt").write_text("mine")
        page.on_key("y")
        self.finish(page)
        self.assertIn("changed in the meantime", page._message)
        self.assertEqual((self.submodule / "file.txt").read_text(), "mine")

    def test_page(self):
        self.exclude("*.log")
        (self.submodule / "a.log").write_text("build")
        page = RemovePage(load_project(self.project), SimpleNamespace())
        page.on_key("enter")
        self.finish(page)
        text = "".join(t for line in page.lines(120, 40) for t, _ in line)
        self.assertIn("Remove extern/lib and delete 1 ignored file?", text)
        page.on_key("y")
        self.finish(page)
        self.assertIs(page._phase, Phase.DONE, page._message)
        self.assert_removed()

    def test_other_worktree_keeps_settings(self):
        self.git(self.project, "worktree", "add", "--quiet", "-b", "side",
                 str(self.project.parent / "side"))
        self.assertIn("settings stay", self.assert_ok(*self.REMOVE))
        self.assertIn('[submodule "extern/lib"]',
                      (self.project / ".git" / "config").read_text())


if __name__ == "__main__":
    unittest.main()
