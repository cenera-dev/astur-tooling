"""Runs the tool on real repositories in a temporary folder."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from astur_tool import app  # noqa: E402
from astur_tool.git import repository_root  # noqa: E402
from astur_tool.project import ConfigError, load_project  # noqa: E402
from astur_tool.screens import Phase, SubmodulesPage  # noqa: E402
from astur_tool.terminal import Terminal  # noqa: E402

CONFIG = """[user]
name = Test
email = test@example.invalid
[init]
defaultBranch = main
[protocol "file"]
allow = always
[core]
autocrlf = false
"""


class RepositoryFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(os.path.realpath(temporary.name))
        config = base / "gitconfig"
        config.write_text(CONFIG)
        patch = mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_NOSYSTEM": "1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.library = base / "library"
        self.project = base / "my project"
        self.submodule = self.project / "extern" / "lib"
        for folder in (self.library, self.project):
            folder.mkdir()
            self.git(folder, "init", "--quiet")
        self.recorded = self.commit("one")
        self.git(self.project, "submodule", "--quiet", "add",
                 self.library.as_uri(), "extern/lib")
        self.git(self.project, "commit", "--quiet", "-m", "add library")
        self.latest = self.commit("two")

    def git(self, folder, *arguments):
        return subprocess.run(["git", "-C", str(folder), *arguments],
                              check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, text):
        (self.library / "file.txt").write_text(text)
        self.git(self.library, "add", ".")
        self.git(self.library, "commit", "--quiet", "-m", text)
        return self.git(self.library, "rev-parse", "HEAD")

    def head(self):
        return self.git(self.submodule, "rev-parse", "HEAD")

    def clone(self):
        target = self.project.parent / "clone"
        self.git(self.project.parent, "clone", "--quiet", str(self.project),
                 str(target))
        self.project = target
        self.submodule = target / "extern" / "lib"

    def asturtool(self, *arguments, folder=None):
        return subprocess.run(
            [sys.executable, str(PROJECT / "asturtool.py"), *arguments],
            cwd=folder or self.project, stdin=subprocess.DEVNULL,
            capture_output=True, encoding="utf-8")

    def configure(self, text):
        (self.project / "asturtool.toml").write_text(text, encoding="utf-8")


class RepositoryTest(RepositoryFixture):
    def test_list_moves_nothing(self):
        result = self.asturtool("submodules", "--list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 new commit", result.stdout)
        self.assertEqual(self.head(), self.recorded)

    def test_update_and_back(self):
        result = self.asturtool("submodules", "--update")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.head(), self.latest)
        result = self.asturtool("submodules", "--update", "--to", "recorded")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.head(), self.recorded)

    def test_root_comes_from_a_subfolder(self):
        self.assertEqual(repository_root(self.project / "extern"),
                         self.project)

    def test_repo_option(self):
        result = self.asturtool("--repo", str(self.project), "submodules",
                            "--update", "extern/lib", folder=self.library)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.head(), self.latest)

    def test_outside_a_repository(self):
        result = self.asturtool("submodules", "--list", folder=self.project.parent)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not a git repository", result.stderr)

    def test_changed_file_blocks(self):
        (self.submodule / "file.txt").write_text("mine")
        result = self.asturtool("submodules", "--update")
        self.assertEqual(result.returncode, 1)
        self.assertIn("1 uncommitted change", result.stdout)
        self.assertEqual((self.submodule / "file.txt").read_text(), "mine")

    def test_unpushed_commit_blocks(self):
        (self.submodule / "file.txt").write_text("mine")
        self.git(self.submodule, "commit", "--quiet", "-am", "mine")
        mine = self.head()
        result = self.asturtool("submodules", "--update")
        self.assertEqual(result.returncode, 1)
        self.assertIn("1 local commit not pushed", result.stdout)
        self.assertEqual(self.head(), mine)

    def test_batch_download_reaches_latest(self):
        self.clone()
        result = self.asturtool("submodules", "--update")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.head(), self.latest)

    def run_page(self, target):
        page = SubmodulesPage(load_project(self.project),
                              SimpleNamespace(to=target))
        page._worker.join()
        page.update()
        page.on_key("enter")
        page.on_key("y")
        page._worker.join()
        page.update()
        page._worker.join()
        page.update()
        self.assertIs(page._phase, Phase.BROWSE)
        return page

    def test_page_download_reaches_latest_in_one_step(self):
        self.clone()
        page = self.run_page("latest")
        self.assertEqual(self.head(), self.latest)
        text = "".join(t for line in page.lines(120, 40) for t, _ in line)
        self.assertIn("clone records", text)

    def test_page_download_stays_on_recorded(self):
        self.clone()
        self.run_page("recorded")
        self.assertEqual(self.head(), self.recorded)

    def test_config_folder_selects_submodules(self):
        self.git(self.project, "submodule", "--quiet", "add",
                 self.library.as_uri(), "extern-other/lib")
        self.configure('[submodules]\nfolder = "extern"')
        result = self.asturtool("submodules", "--list")
        self.assertIn("extern/lib", result.stdout)
        self.assertNotIn("extern-other", result.stdout)

    def test_config_folder_protects_other_submodules(self):
        self.configure('[submodules]\nfolder = "other"')
        result = self.asturtool("submodules", "--update")
        self.assertIn("no submodules in other", result.stdout)
        result = self.asturtool("submodules", "--update", "extern/lib")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.head(), self.recorded)

    def test_config_target_and_override(self):
        self.configure('[submodules]\ntarget = "recorded"')
        self.asturtool("submodules", "--update")
        self.assertEqual(self.head(), self.recorded)
        self.asturtool("submodules", "--update", "--to", "latest")
        self.assertEqual(self.head(), self.latest)

    def test_page_uses_config(self):
        self.configure('[project]\nname = "Nice"\n'
                       '[submodules]\ntarget = "recorded"')
        page = SubmodulesPage(load_project(self.project),
                              SimpleNamespace(to=None))
        page._worker.join()
        page.update()
        text = "".join(t for line in page.lines(120, 40) for t, _ in line)
        self.assertIn("to the commit that Nice records", text)

    def test_config_error_changes_nothing(self):
        self.configure('[submodules]\nfoler = "extern"')
        result = self.asturtool("submodules", "--update")
        self.assertEqual(result.returncode, 1)
        self.assertIn("asturtool.toml: unknown setting: submodules.foler",
                      result.stderr)
        self.assertEqual(self.head(), self.recorded)

    def test_wrong_usage(self):
        for arguments in (("submodules", "extern/lib"), (),
                          ("submodules", "--list", "other")):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.asturtool(*arguments).returncode, 2)

    def test_command_without_paths(self):
        pages = []
        command = app.Command("other", "Other", "Other", lambda parser: None,
                              lambda arguments: "", lambda arguments: False,
                              None, pages.append)
        arguments = ["--repo", str(self.project), "other"]
        with (mock.patch.object(app, "COMMANDS", [command]),
              mock.patch.object(app, "is_interactive", lambda: True),
              mock.patch.object(app, "run_interactive") as interactive):
            self.assertEqual(app.run(app.parse_arguments(arguments)), 0)
        interactive.assert_called_once()


class NestedTest(RepositoryFixture):
    """The library gets a nested submodule in its latest commit."""

    def setUp(self):
        super().setUp()
        self.inner = self.project.parent / "inner"
        self.inner.mkdir()
        self.git(self.inner, "init", "--quiet")
        self.inner_first = self.commit_inner("first")
        self.git(self.library, "submodule", "--quiet", "add",
                 self.inner.as_uri(), "inner")
        self.git(self.library, "commit", "--quiet", "-m", "add inner")
        self.latest = self.git(self.library, "rev-parse", "HEAD")

    def commit_inner(self, text):
        (self.inner / "inner.txt").write_text(text)
        self.git(self.inner, "add", ".")
        self.git(self.inner, "commit", "--quiet", "-m", text)
        return self.git(self.inner, "rev-parse", "HEAD")

    def nested_head(self):
        return self.git(self.submodule / "inner", "rev-parse", "HEAD")

    def update(self, *arguments):
        result = self.asturtool("submodules", "--update", *arguments)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_update_downloads_the_nested_submodule(self):
        self.update()
        self.assertEqual(self.head(), self.latest)
        self.assertEqual(self.nested_head(), self.inner_first)

    def test_nested_submodule_follows_the_recorded_commit(self):
        self.update()
        inner_second = self.commit_inner("second")
        self.git(self.library / "inner", "pull", "--quiet")
        self.git(self.library, "commit", "--quiet", "-am", "move inner")
        self.latest = self.git(self.library, "rev-parse", "HEAD")
        self.update()
        self.assertEqual(self.head(), self.latest)
        self.assertEqual(self.nested_head(), inner_second)

    def test_commit_without_the_nested_submodule_blocks(self):
        self.update()
        result = self.asturtool("submodules", "--update", "--to", "recorded")
        self.assertEqual(result.returncode, 1)
        self.assertIn("the new commit removes nested submodule inner",
                      result.stdout)
        self.assertEqual(self.head(), self.latest)

    def test_clone_downloads_nested_submodules(self):
        self.update()
        self.git(self.project, "commit", "--quiet", "-am", "move library")
        self.clone()
        self.update("--to", "recorded")
        self.assertEqual(self.head(), self.latest)
        self.assertEqual(self.nested_head(), self.inner_first)

    def test_unpushed_commit_in_nested_submodule_blocks(self):
        self.update()
        self.commit_inner("second")
        self.git(self.library / "inner", "pull", "--quiet")
        self.git(self.library, "commit", "--quiet", "-am", "move inner")
        nested = self.submodule / "inner"
        self.git(nested, "switch", "--quiet", "-c", "work")
        (nested / "inner.txt").write_text("mine")
        self.git(nested, "commit", "--quiet", "-am", "mine")
        self.git(self.submodule, "commit", "--quiet", "-am", "record mine")
        self.git(self.submodule, "push", "--quiet", "origin",
                 "HEAD:refs/heads/side")
        mine = self.nested_head()
        result = self.asturtool("submodules", "--update")
        self.assertEqual(result.returncode, 1)
        self.assertIn("nested submodule inner: 1 local commit not pushed",
                      result.stdout)
        self.assertEqual(self.nested_head(), mine)

    def test_changed_file_in_nested_submodule_blocks(self):
        self.update()
        before = self.head()
        (self.submodule / "inner" / "inner.txt").write_text("mine")
        self.git(self.library, "commit", "--quiet", "--allow-empty", "-m", "3")
        result = self.asturtool("submodules", "--update")
        self.assertEqual(result.returncode, 1)
        self.assertIn("uncommitted change", result.stdout)
        self.assertEqual(self.head(), before)


class ConfigTest(unittest.TestCase):
    def load(self, text, encoding="utf-8"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "asturtool.toml"
            path.write_text(text, encoding=encoding)
            return load_project(Path(folder))

    def test_missing_file_gives_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            project = load_project(Path(folder))
        self.assertEqual((project.name, project.folder, project.target.value),
                         (Path(folder).name, "", "latest"))

    def test_folder_spellings(self):
        for value in ("a/b", "a/b/", "./a/b", "a\\b"):
            project = self.load(f"[submodules]\nfolder = '{value}'")
            self.assertEqual(project.folder, "a/b")
        self.assertEqual(self.load("[submodules]\nfolder = '.'").folder, "")

    def test_byte_order_mark(self):
        project = self.load("[project]\nname = 'x'", "utf-8-sig")
        self.assertEqual(project.name, "x")

    def test_wrong_config(self):
        for text in ("[other]", "project = 1", "[project]\nname = 1",
                     "[project]\nname = ''", "[submodules]\ntarget = 'x'",
                     "[submodules]\nfolder = '../x'",
                     "[submodules]\nfolder = '/x'",
                     "[submodules]\nfolder = 'C:/x'", "[broken"):
            with self.subTest(text=text), self.assertRaises(ConfigError):
                self.load(text)


class TerminalTest(unittest.TestCase):
    def test_failed_start_restores_the_terminal(self):
        restored = []
        terminal = Terminal()

        def fail():
            terminal._restore.append(lambda: restored.append(True))
            raise OSError("no terminal")

        with (mock.patch.object(terminal, "_enter", fail),
              mock.patch("sys.stdout"), self.assertRaises(OSError)):
            terminal.__enter__()
        self.assertEqual(restored, [True])


if __name__ == "__main__":
    unittest.main()
