"""Tests of check and build, with real commands in a temporary folder."""

import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_submodules as base  # noqa: E402
from astur_tool import app, process, requirements  # noqa: E402
from astur_tool.change_pages import Phase  # noqa: E402
from astur_tool.project import ConfigError, load_project  # noqa: E402
from astur_tool.requirements import find_version, version_matches  # noqa: E402
from astur_tool.screens import MenuPage, run_page  # noqa: E402
from astur_tool.task_pages import (BuildPage, CheckPage, DeployPage,  # noqa: E402
                                   TasksPage, TestsPage)
from astur_tool.terminal import Terminal  # noqa: E402

PLATFORM = requirements.current_platform()


def python(code):
    return f"['{{python}}', '-c', \"\"\"{code}\"\"\"]"


def requirement(name, code, extra=""):
    return f"[[requires]]\nname = '{name}'\ncheck = {python(code)}\n{extra}\n"


def build(*steps, name="debug", section="build", menus=()):
    place = "".join(f".menus.{menu}" for menu in menus)
    return (f"[{section}{place}.profiles.{name}]\n"
            f"steps = [{', '.join(steps)}]\n")


def menu_names(project):
    with (mock.patch.object(app, "MenuPage", wraps=MenuPage) as menu,
          mock.patch.object(app, "run_page"),
          mock.patch.object(app, "Terminal")):
        app.run_interactive(project, None, None)
    return [entry.name for entry in menu.call_args.args[0]]


WRITE = python("open('built', 'a').write('x')")
# Writes its arguments, and fails when the first one is "fail".
TESTS = "[test]\ncommand = " + python(
    "import sys; open('built', 'a').write(' '.join(sys.argv[1:]) or 'x'); "
    "exit(sys.argv[1:2] == ['fail'])") + "\n"
# Missing until its install command has run.
TOOL = requirement(
    "Tool", "import os; print('tool 2.1'); exit(not os.path.exists('tool'))",
    f"install.{PLATFORM} = " + python("open('tool', 'w')"))


class TaskTest(base.RepositoryFixture):
    def run_tool(self, code, *arguments):
        result = self.asturtool(*arguments)
        self.assertEqual(result.returncode, code,
                         result.stdout + result.stderr)
        return result.stdout + result.stderr

    def built(self):
        path = self.project / "built"
        return path.read_text() if path.exists() else ""


class CheckTest(TaskTest):
    def test_good_and_bad(self):
        self.configure(
            requirement("Good", "print('good version 3.2.1')", "version='>=3.2'")
            + requirement("Old", "print('1.9')", "version = '>=1.10'")
            + "[[requires]]\nname = 'Gone'\ncheck = ['no-such-program-x']\n")
        output = self.run_tool(1, "check")
        self.assertIn("3.2.1", output)
        self.assertIn("1.9, but it needs >=1.10", output)
        self.assertIn("no-such-program-x not found", output)
        self.assertIn("extern/lib  downloaded", output)

    def test_failed_check_shows_its_error(self):
        self.configure(requirement("Bad", "exit('no compiler')"))
        self.assertIn("no compiler", self.run_tool(1, "check"))

    def test_version_on_stderr_and_no_version(self):
        self.configure(requirement(
            "Err", "import sys; print('v 17.0', file=sys.stderr)",
            "version = '>=17'"))
        self.run_tool(0, "check")
        self.configure(requirement("None", "print('hi')", "version = '>=1'"))
        self.assertIn("no version", self.run_tool(1, "check"))

    def test_other_platform_is_skipped(self):
        other = "linux" if PLATFORM != "linux" else "windows"
        self.configure(requirement("Other", "exit(1)",
                                   f"platforms = ['{other}']"))
        self.assertNotIn("Other", self.run_tool(0, "check"))

    def test_missing_submodule(self):
        self.clone()
        self.assertIn("not downloaded", self.run_tool(1, "check"))

    def test_check_does_not_install(self):
        self.configure(TOOL)
        self.assertIn("install:", self.run_tool(1, "check"))
        self.assertFalse((self.project / "tool").exists())

    def test_install(self):
        self.configure(TOOL)
        self.run_tool(2, "check", "--install")
        self.assertFalse((self.project / "tool").exists())
        self.assertIn("Tool  ", self.run_tool(0, "check", "--install", "--yes"))
        self.assertTrue((self.project / "tool").exists())

    def test_failed_install(self):
        self.configure(requirement("Bad", "exit(1)", f"install.{PLATFORM} = "
                                   + python("exit(3)")))
        self.assertIn("install failed: Bad",
                      self.run_tool(1, "check", "--install", "--yes"))

    def test_install_text_is_not_run(self):
        self.configure(requirement("Bad", "exit(1)",
                                   f"install.{PLATFORM} = 'Read the page'"))
        output = self.run_tool(1, "check", "--install", "--yes")
        self.assertIn("install: Read the page", output)

    def test_slow_check(self):
        self.configure(requirement("Slow", "import time; time.sleep(60)"))
        project = load_project(self.project)
        with mock.patch.object(requirements, "CHECK_TIMEOUT_SECONDS", 1):
            checks = requirements.check_all(project)
        self.assertIn("took too long", checks[0].text)

    def test_program_in_the_repository_is_not_used(self):
        name = "fake.cmd" if os.name == "nt" else "fake"
        (self.project / name).write_text("echo 1.0\n")
        os.chmod(self.project / name, 0o755)
        self.configure("[[requires]]\nname = 'Fake'\ncheck = ['fake']\n")
        with contextlib.chdir(self.project):
            self.assertIn("not found", self.run_tool(1, "check"))
            self.assertIsNone(process.find_program("fake", self.project))
        self.assertIsNotNone(process.find_program("./fake", self.project))

    def test_nothing(self):
        self.assertIn("nothing to check", self.asturtool(
            "check", folder=self.library).stdout)


class BuildTest(TaskTest):
    def test_steps_run_in_order_in_the_root(self):
        self.configure(build(python("open('built', 'w').write('a')"), WRITE))
        result = self.asturtool("build", folder=self.project / "extern")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertLess(result.stdout.index("[1/2]"),
                        result.stdout.index("[2/2]"))
        self.assertEqual(self.built(), "ax")

    def test_first_failure_stops(self):
        self.configure(build(python("exit(7)"), WRITE))
        self.assertIn("step 1 of 2 failed with exit code 7",
                      self.run_tool(1, "build"))
        self.assertEqual(self.built(), "")

    def test_missing_program(self):
        self.configure(build("['no-such-program-x']"))
        self.assertIn("no-such-program-x not found", self.run_tool(1, "build"))

    def test_missing_requirement_stops(self):
        self.configure(TOOL + build(WRITE))
        self.assertIn("not built", self.run_tool(1, "build"))
        self.assertEqual(self.built(), "")
        self.run_tool(0, "build", "--no-check")
        self.assertEqual(self.built(), "x")

    def test_profiles(self):
        both = build(WRITE) + build(python("exit(1)"), name="release")
        self.configure(both)
        self.assertIn("no default profile", self.run_tool(2, "build"))
        self.run_tool(0, "build", "debug")
        self.run_tool(1, "build", "release")
        self.assertIn("no such profile", self.run_tool(2, "build", "other"))
        self.configure("[build]\ndefault = 'debug'\n" + both)
        self.assertIn("debug  (default)", self.run_tool(0, "build", "--list"))
        self.run_tool(0, "build")

    def test_nothing(self):
        self.assertIn("nothing to build", self.run_tool(2, "build"))

    def test_other_commands_run_nothing(self):
        self.configure(requirement("R", "open('ran', 'w')")
                       + build(python("open('ran', 'w')")))
        self.run_tool(0, "submodules", "--list")
        self.run_tool(0, "build", "--list")
        self.assertFalse((self.project / "ran").exists())


def write(text):
    return python(f"open('built', 'a').write('{text}')")


# Two targets, each in a submenu, and one profile in the top menu.
def targets(section="build"):
    return (f"[{section}]\ndefault = 'android/release'\n"
            + build(write("w"), name="release", section=section,
                    menus=["windows"])
            + build(write("a"), name="release", section=section,
                    menus=["android"])
            + build(write("d"), name="debug", section=section,
                    menus=["android"])
            + build(write("c"), name="clean", section=section))


class MenuTest(TaskTest):
    def test_profiles_in_menus(self):
        self.configure(targets())
        self.assertEqual(self.run_tool(0, "build", "--list").split(), [
            "windows/release", "android/release", "(default)",
            "android/debug", "clean"])
        self.run_tool(0, "build")
        self.run_tool(0, "build", "windows/release")
        self.run_tool(0, "build", "clean")
        self.assertIn("no such profile", self.run_tool(2, "build", "release"))
        self.assertEqual(self.built(), "awc")

    def test_one_profile_in_a_menu_is_the_default(self):
        self.configure(build(WRITE, name="c", menus=["a", "b"]))
        self.assertIn("a/b/c is built", self.run_tool(0, "build"))


class DeployTest(TaskTest):
    def test_runs_the_steps(self):
        self.configure(TOOL + build(write("p"), name="production",
                                    section="deploy"))
        self.assertIn("not deployed", self.run_tool(1, "deploy"))
        self.assertIn("production is deployed",
                      self.run_tool(0, "deploy", "--no-check"))
        self.assertEqual(self.built(), "p")

    def test_menus(self):
        self.configure(targets("deploy"))
        self.run_tool(0, "deploy", "android/debug", "--no-check")
        self.assertEqual(self.built(), "d")

    def test_nothing(self):
        self.assertIn("nothing to deploy", self.run_tool(2, "deploy"))

    def test_menu_shows_it_only_when_configured(self):
        self.configure(build(WRITE))
        self.assertNotIn("deploy", menu_names(load_project(self.project)))
        self.configure(build(WRITE, section="deploy"))
        self.assertIn("deploy", menu_names(load_project(self.project)))


class RunTaskTest(TaskTest):
    def test_runs_the_steps(self):
        self.configure(TOOL + build(write("s"), name="start", section="tasks",
                                    menus=["emulator"]))
        self.assertIn("not done", self.run_tool(1, "run", "emulator/start"))
        self.assertIn("emulator/start is done",
                      self.run_tool(0, "run", "emulator/start", "--no-check"))
        self.assertEqual(self.built(), "s")

    def test_default_and_list(self):
        self.configure(targets("tasks"))
        listed = self.run_tool(0, "run", "--list")
        self.assertIn("android/release  (default)", listed)
        self.assertIn("windows/release", listed)
        self.run_tool(0, "run", "--no-check")
        self.assertEqual(self.built(), "a")

    def test_unknown_task(self):
        self.configure(targets("tasks"))
        self.assertIn("no such profile", self.run_tool(2, "run", "nothing"))

    def test_nothing(self):
        self.assertIn("nothing to run", self.run_tool(2, "run"))

    def test_menu_shows_it_only_when_configured(self):
        self.configure(build(WRITE))
        self.assertNotIn("run", menu_names(load_project(self.project)))
        self.configure(build(WRITE, section="tasks"))
        self.assertIn("run", menu_names(load_project(self.project)))


class TestCommandTest(TaskTest):
    def test_runs_the_command(self):
        self.configure(TESTS)
        result = self.asturtool("test", folder=self.project / "extern")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("the tests passed", result.stdout)
        self.assertEqual(self.built(), "x")

    def test_extra_arguments(self):
        self.configure(TESTS)
        self.run_tool(0, "test", "--", "-k", "one")
        self.assertEqual(self.built(), "-k one")

    def test_failure(self):
        self.configure(TESTS)
        self.assertIn("failed with exit code 1",
                      self.run_tool(1, "test", "fail"))

    def test_checks_the_requirements_first(self):
        self.configure(TOOL + TESTS)
        self.assertIn("not tested", self.run_tool(1, "test"))
        self.assertEqual(self.built(), "")
        self.run_tool(0, "test", "--no-check")
        self.assertEqual(self.built(), "x")

    def test_nothing(self):
        self.assertIn("nothing to test", self.run_tool(2, "test"))

    def test_menu_shows_it_only_with_a_command(self):
        self.assertNotIn("test", menu_names(load_project(self.project)))
        self.configure(TESTS)
        self.assertIn("test", menu_names(load_project(self.project)))


class FakeTerminal:
    """Gives the keys one by one, when the page waits for the user."""

    def __init__(self, page, keys):
        self._page = page
        self._keys = list(keys)
        self.suspensions = 0
        self.screens = []

    def size(self):
        return 100, 30

    def draw(self, lines):
        self.screens.append("\n".join("".join(t for t, _ in line)
                                      for line in lines))

    def read_key(self, timeout, text=False):
        if self._page._phase is Phase.WORKING:
            self._page._worker.join()
            return None
        return self._keys.pop(0) if self._keys else "q"

    @contextlib.contextmanager
    def suspended(self):
        self.suspensions += 1
        with contextlib.redirect_stdout(io.StringIO()):
            yield


class PageTest(TaskTest):
    def run_keys(self, page_type, *keys):
        page = page_type(load_project(self.project), SimpleNamespace())
        terminal = FakeTerminal(page, keys)
        run_page(terminal, page)
        return terminal

    def test_check_page_installs_after_a_question(self):
        self.configure(TOOL)
        terminal = self.run_keys(CheckPage, "enter", "y")
        self.assertTrue((self.project / "tool").exists())
        self.assertEqual(terminal.suspensions, 1)
        question = next(s for s in terminal.screens if "Run these" in s)
        requirement = load_project(self.project).requirements[0]
        self.assertIn(requirement.install_text, question)
        self.assertIn("2.1", terminal.screens[-1])

    def test_check_page_no(self):
        self.configure(TOOL)
        for keys in (("enter", "n"), ("a", "esc"), ()):
            self.run_keys(CheckPage, *keys)
        self.assertFalse((self.project / "tool").exists())

    def test_check_page_install_all(self):
        self.configure(TOOL)
        self.run_keys(CheckPage, "a", "y")
        self.assertTrue((self.project / "tool").exists())

    def test_check_page_without_install_command(self):
        terminal = self.run_keys(CheckPage, "enter")
        self.assertIn("no install command", terminal.screens[-1])

    def test_build_page(self):
        self.configure("[build]\ndefault = 'debug'\n"
                       + build(python("exit(1)"), name="release")
                       + build(WRITE))
        terminal = self.run_keys(BuildPage, "enter")
        self.assertEqual(self.built(), "x")
        self.assertIn("debug is built", terminal.screens[-1])
        terminal = self.run_keys(BuildPage, "up", "enter")
        self.assertIn("failed with exit code 1", terminal.screens[-1])

    def test_build_page_asks_when_something_is_missing(self):
        self.configure(TOOL + build(WRITE))
        terminal = self.run_keys(BuildPage, "enter", "n")
        self.assertIn("Build anyway?", "".join(terminal.screens))
        self.assertEqual(self.built(), "")
        self.run_keys(BuildPage, "enter", "y")
        self.assertEqual(self.built(), "x")

    def test_interrupted_build(self):
        self.configure(build(WRITE))
        with mock.patch("astur_tool.builds.run_live",
                        side_effect=KeyboardInterrupt):
            terminal = self.run_keys(BuildPage, "enter")
        self.assertIn("interrupted", terminal.screens[-1])

    def test_build_page_submenus(self):
        self.configure(targets())
        # It opens on the menu with the default, and in it on the default.
        terminal = self.run_keys(BuildPage, "enter", "enter")
        self.assertIn("android/release is built", terminal.screens[-1])
        terminal = self.run_keys(BuildPage, "up", "enter", "enter")
        self.assertIn("windows/release is built", terminal.screens[-1])
        # Back goes up one menu, to the submenu that it left.
        terminal = self.run_keys(BuildPage, "enter", "q", "down", "enter")
        self.assertIn("clean is built", terminal.screens[-1])
        self.assertEqual(self.built(), "awc")

    def test_deploy_page(self):
        self.configure(build(write("p"), name="production", section="deploy"))
        terminal = self.run_keys(DeployPage, "enter")
        self.assertIn("production is deployed", terminal.screens[-1])
        self.assertEqual(self.built(), "p")

    def test_tasks_page_submenus(self):
        self.configure(build(write("s"), name="start", section="tasks",
                             menus=["emulator"])
                       + build(write("x"), name="stop", section="tasks",
                               menus=["emulator"]))
        terminal = self.run_keys(TasksPage, "enter", "down", "enter")
        self.assertIn("emulator/stop is done", terminal.screens[-1])
        self.assertEqual(self.built(), "x")

    def test_tests_page(self):
        self.configure(TESTS)
        terminal = self.run_keys(TestsPage, "enter")
        self.assertEqual(self.built(), "x")
        self.assertIn("the tests passed", terminal.screens[-1])

    def test_tests_page_asks_when_something_is_missing(self):
        self.configure(TOOL + TESTS)
        terminal = self.run_keys(TestsPage, "enter", "n")
        self.assertIn("Test anyway?", "".join(terminal.screens))
        self.assertEqual(self.built(), "")
        self.run_keys(TestsPage, "enter", "y")
        self.assertEqual(self.built(), "x")

    def test_empty_pages(self):
        self.assertIn("nothing to test",
                      self.run_keys(TestsPage, "enter").screens[-1])
        self.assertIn("nothing to build",
                      self.run_keys(BuildPage, "enter", "down").screens[-1])


class SuspendTest(unittest.TestCase):
    def test_restores_and_enters_again(self):
        events = []
        terminal = Terminal()

        def enter():
            events.append("enter")
            terminal._restore.append(lambda: events.append("restore"))

        with (mock.patch.object(terminal, "_enter", enter),
              mock.patch("sys.stdout"),
              mock.patch("builtins.input", side_effect=KeyboardInterrupt)):
            with terminal, terminal.suspended():
                events.append("job")
        self.assertEqual(events,
                         ["enter", "restore", "job", "enter", "restore"])


class ParseTest(unittest.TestCase):
    load = base.ConfigTest.load

    def test_versions(self):
        for found, wanted, expected in (
                ("3.10", ">=3.9", True), ("3.9", ">=3.10", False),
                ("4", "==4.0.0", True), ("4.2", ">=4,<5", True),
                ("5.0", ">=4,<5", False), ("4", ">4", False),
                ("4.0.1", ">4", True), ("4", "<=4.0", True)):
            with self.subTest(found=found, wanted=wanted):
                self.assertIs(version_matches(found, wanted), expected)

    def test_find_version(self):
        for text, version in (("cmake version 4.2.1-rc1", "4.2.1"),
                              ("Visual Studio 2026 18.0.1", "18.0.1"),
                              ("node v22", "22"), ("none", "")):
            self.assertEqual(find_version(text), version)

    def test_wrong_config(self):
        base_text = "[[requires]]\nname = 'x'\ncheck = ['x']\n"
        for text in (
                "requires = 1", "[requires]\nname = 'x'",
                "[[requires]]\nname = 'x'", "[[requires]]\ncheck = ['x']",
                "[[requires]]\nname = 'x'\ncheck = 'x --version'",
                "[[requires]]\nname = 'x'\ncheck = []",
                base_text + "version = '4'", base_text + "version = '>=a'",
                base_text + "platforms = ['dos']", base_text + "chek = 1",
                base_text + "install.windos = 'x'",
                base_text + "install.windows = 1", "build = 1",
                "[build]\ndefault = 'x'", "[build]\nprofiles = 1",
                "[build.profiles.x]", "[build.profiles.x]\nsteps = []",
                "[build.profiles.x]\nsteps = ['cmake']",
                "[build.profiles.x]\nsteps = [['a']]\nextra = 1",
                "[build.menus.x]", "[build.menus.x.profiles]",
                "[build]\nmenus = 1", "[build.menus.x]\nsteps = [['a']]",
                "[build.menus.x]\ndefault = 'y'\n[build.menus.x.profiles.y]"
                "\nsteps = [['a']]",
                "[build.menus.x.profiles.y]\nsteps = [['a']]\n"
                "[build.profiles.x]\nsteps = [['a']]",
                "[build.profiles.'a/b']\nsteps = [['a']]",
                "[build]\ndefault = 'y'\n[build.menus.x.profiles.y]"
                "\nsteps = [['a']]",
                "[deploy]\nprofiles = 1", "[deploy]\ncommand = ['a']",
                "tasks = 1", "[tasks]\nsteps = [['a']]",
                "[tasks]\ndefault = 'x'", "[tasks.menus.x]",
                "test = 1", "[test]\ncomand = ['a']",
                "[test]\ncommand = 'run tests'", "[test]\ncommand = []"):
            with self.subTest(text=text), self.assertRaises(ConfigError):
                self.load(text)


if __name__ == "__main__":
    unittest.main()
