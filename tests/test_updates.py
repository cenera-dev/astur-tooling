"""Tests of the versions and the updates. The remote is a local repository."""

import contextlib
import io
import re
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_submodules as base  # noqa: E402
from astur_tool import app, project, updates  # noqa: E402
from astur_tool.project import ConfigError  # noqa: E402
from astur_tool.update_page import UpdatePage  # noqa: E402
from astur_tool.updates import Installation  # noqa: E402
from astur_tool.version import VERSION  # noqa: E402


class ReleaseTest(unittest.TestCase):
    """What must be true in each commit that can become a release."""

    def test_readme_installs_this_version(self):
        text = (base.PROJECT / "README.md").read_text(encoding="utf-8")
        tags = re.findall(r"astur-tooling\.git@(\S+)", text)
        self.assertEqual(tags, ["v" + VERSION] * 2)

    def test_version_has_the_form_of_a_release_tag(self):
        self.assertTrue(updates.RELEASE_TAG.fullmatch("refs/tags/v" + VERSION))

    def test_package_takes_the_version_from_the_code(self):
        with open(base.PROJECT / "pyproject.toml", "rb") as file:
            config = tomllib.load(file)
        self.assertEqual(config["project"]["dynamic"], ["version"])
        self.assertEqual(
            config["tool"]["setuptools"]["dynamic"]["version"]["attr"],
            "astur_tool.version.VERSION")


class UpdateTest(base.RepositoryFixture):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(updates, "REPOSITORY", self.library.as_uri())
        patch.start()
        self.addCleanup(patch.stop)

    def tag(self, *names):
        for name in names:
            self.git(self.library, "tag", name)

    def find(self, current="0.2.0", installation=Installation.PIPX):
        with (mock.patch.object(updates, "VERSION", current),
              mock.patch.object(updates, "find_installation",
                                lambda: installation)):
            return updates.find_update()

    def test_no_releases(self):
        self.assertIn("no releases", self.find().text)

    def test_newer_release(self):
        self.tag("v0.1.0", "v0.2.0", "v0.3.0")
        update = self.find()
        self.assertIn("You have 0.2.0. The newest version is 0.3.0", update.text)
        self.assertEqual(len(update.commands), 1)
        self.assertIn(f"git+{self.library.as_uri()}@v0.3.0", update.commands[0])

    def test_versions_are_numbers(self):
        self.tag("v0.9.0", "v0.10.0")
        self.assertEqual(updates.newest_release(), "0.10.0")

    def test_other_tags_are_not_releases(self):
        self.tag("v0.2.0", "v9", "v9.0", "v9.0.0-rc1", "v09.0.0", "9.0.0",
                 "very-9.0.0")
        self.git(self.library, "branch", "v9.9.9")
        self.assertEqual(updates.newest_release(), "0.2.0")

    def test_annotated_tag(self):
        self.git(self.library, "tag", "-a", "v1.0.0", "-m", "one")
        self.assertEqual(updates.newest_release(), "1.0.0")

    def test_same_and_older_release(self):
        self.tag("v0.2.0")
        self.assertIn("the newest version", self.find().text)
        self.assertIn("newer than", self.find("0.3.0").text)
        self.assertEqual(self.find("0.3.0").commands, ())

    def test_command_of_each_installation(self):
        self.tag("v0.3.0")
        for installation, start in ((Installation.PIPX, "pipx install --force"),
                                    (Installation.UV, "uv tool install"),
                                    (Installation.CLONE, "git -C")):
            with self.subTest(installation=installation):
                update = self.find(installation=installation)
                self.assertTrue(update.commands[0].startswith(start))
                self.assertIn("v0.3.0", update.commands[-1])
        self.assertIn("-m pip install",
                      self.find(installation=Installation.PIP).commands[0])

    def test_find_installation(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            find = lambda: updates.find_installation(  # noqa: E731
                folder / "astur_tool", folder / "prefix")
            (folder / "prefix").mkdir()
            self.assertIs(find(), Installation.PIP)
            (folder / "prefix" / "uv-receipt.toml").touch()
            self.assertIs(find(), Installation.UV)
            (folder / "prefix" / "pipx_metadata.json").touch()
            self.assertIs(find(), Installation.PIPX)
            (folder / ".git").touch()
            self.assertIs(find(), Installation.CLONE)

    def call(self, *arguments):
        output = io.StringIO()
        with (contextlib.redirect_stdout(output),
              contextlib.redirect_stderr(output),
              mock.patch.object(app, "use_utf8_output"),
              mock.patch.object(sys, "argv", ["asturtool", *arguments])):
            code = app.main()
        return code, output.getvalue()

    def test_command(self):
        self.tag("v99.0.0")
        code, output = self.call("update")
        self.assertEqual(code, 0)
        self.assertIn("The newest version is 99.0.0", output)

    def test_command_outside_a_repository(self):
        with contextlib.chdir(self.project.parent):
            code, output = self.call("update")
        self.assertEqual(code, 0, output)

    def test_command_when_the_project_needs_a_newer_version(self):
        self.configure("[asturtool]\nversion = '>=99'")
        with contextlib.chdir(self.project):
            self.assertEqual(self.call("update")[0], 0)
            code, output = self.call("check")
        self.assertEqual(code, 1)
        self.assertIn("asturtool update", output)

    def test_command_without_a_remote(self):
        with mock.patch.object(updates, "REPOSITORY",
                               (self.project / "none").as_uri()):
            code, output = self.call("update")
        self.assertEqual(code, 1)
        self.assertIn("asturtool: fatal:", output)

    def page_text(self, columns=100):
        page = UpdatePage(None, SimpleNamespace())
        page._worker.join()
        page.update()
        lines = page.lines(columns, 30)
        page.on_key("q")
        self.assertTrue(page.finished)
        return ["".join(text for text, _ in line) for line in lines]

    def test_page(self):
        self.tag("v99.0.0")
        self.assertIn("99.0.0", "\n".join(self.page_text()))

    def test_page_shows_the_full_command(self):
        self.tag("v99.0.0")
        lines = self.page_text(columns=40)
        command = "".join(line[4:] for line in lines if line.startswith("    "))
        self.assertIn("Update it with:", " ".join(" ".join(lines).split()))
        self.assertTrue(command.endswith("v99.0.0"), lines)
        self.assertTrue(all(len(line) < 40 for line in lines
                            if line.startswith("    ")))

    def test_page_shows_an_error(self):
        with mock.patch.object(updates, "REPOSITORY",
                               (self.project / "none").as_uri()):
            self.assertIn("fatal:", "\n".join(self.page_text()))


class VersionTest(base.RepositoryFixture):
    def load(self, text, current="0.2.0"):
        self.configure(text)
        with mock.patch.object(project, "VERSION", current):
            return project.load_project(self.project)

    def test_good_version(self):
        for wanted in (">=0.2", ">=0.2,<1", "==0.2.0"):
            self.load(f"[asturtool]\nversion = '{wanted}'")

    def test_wrong_version(self):
        for wanted in (">=0.3", "<0.2"):
            with self.assertRaisesRegex(ConfigError, "you have 0.2.0"):
                self.load(f"[asturtool]\nversion = '{wanted}'")

    def test_version_comes_before_every_other_error(self):
        for other in ("[future]\nx = 1", "[submodules]\nfuture = 1",
                      "[[requires]]\nfuture = 1"):
            with self.assertRaisesRegex(ConfigError, "this project needs"):
                self.load("[asturtool]\nversion = '>=0.3'\nfuture = 1\n" + other)

    def test_wrong_config(self):
        for text in ("asturtool = 1", "[asturtool]\nversion = 1",
                     "[asturtool]\nversion = '0.2'", "[asturtool]\nother = 'x'"):
            with self.subTest(text=text), self.assertRaises(ConfigError):
                self.load(text)

    def test_version_option(self):
        result = self.asturtool("--version", folder=self.project.parent)
        self.assertEqual((result.returncode, result.stdout.strip()),
                         (0, "asturtool " + VERSION))


if __name__ == "__main__":
    unittest.main()
