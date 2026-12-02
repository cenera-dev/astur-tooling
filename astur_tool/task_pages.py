"""The full-screen pages that check the requirements, build and test."""

from .builds import run_build
from .change_pages import ChangePage, Phase
from .process import command_text
from .requirements import (Check, Requirement, check_all, install_all,
                           installable, missing)
from .screens import (BACK_KEYS, MAX_NAME_WIDTH, title_lines,
                      window_start, with_footer)
from .submodules import Result
from .task_commands import NO_PROFILES, NO_TESTS, NOTHING_REQUIRED
from .terminal import pad_text, printable, symbols, text_width
from .testing import run_tests

DETAIL_ROWS = 6


class TaskPage(ChangePage):
    """A list with details. Its job runs outside the full screen."""

    def __init__(self, project):
        super().__init__(project)
        self._cursor = 0
        self.job = None

    # The thread only checks, so leaving in the middle is safe.
    def on_key(self, key):
        if self._phase is Phase.WORKING and key in BACK_KEYS:
            self.finished = True
        else:
            super().on_key(key)

    def _start_checks(self, then):
        self._start("Checking", lambda: check_all(self._project), then)

    def _checks_of(self, outcome):
        if isinstance(outcome, Result):
            return [Check(Requirement("check"), False, outcome.text)]
        return outcome

    def _set_job(self, work, then):
        def job():
            try:
                result = work()
            except KeyboardInterrupt:
                result = Result(False, "interrupted")
            print("\n" + printable(result.text), flush=True)
            then(result)

        self._phase = Phase.EDIT
        self.job = job

    def _move_cursor(self, key, count):
        if count and key in ("up", "k"):
            self._cursor = (self._cursor - 1) % count
        elif count and key in ("down", "j"):
            self._cursor = (self._cursor + 1) % count

    def _page_lines(self, body, items, details, footer, columns, rows):
        room = max(min(len(items), rows - len(body) - len(footer)
                       - DETAIL_ROWS), 1)
        start = window_start(self._cursor, len(items), room)
        for index, spans in list(enumerate(items))[start:start + room]:
            pointer = symbols()["pointer"] if index == self._cursor else " "
            body.append([(f"  {pointer} ", "cursor"), *spans])
        if details:
            rule = symbols()["line"] * max(columns - 5, 0)
            body += [[("", "")], [("  " + rule, "dim")]]
            body += [[("  " + text, style)] for text, style in details]
        return with_footer(body, footer, rows)


class CheckPage(TaskPage):
    def __init__(self, project, arguments):
        super().__init__(project)
        self._checks = []
        self._queue = []
        self._start_checks(self._checked)

    def _checked(self, outcome):
        self._checks = self._checks_of(outcome)
        self._cursor = min(self._cursor, max(len(self._checks) - 1, 0))

    def _on_edit_key(self, key):
        self._move_cursor(key, len(self._checks))
        if key in BACK_KEYS:
            self.finished = True
        elif key == "r":
            self._start_checks(self._checked)
        elif key == "a":
            self._ask(installable(self._checks))
        elif key == "enter" and self._checks:
            self._ask(installable([self._checks[self._cursor]]))

    def _ask(self, queue):
        self._queue = queue
        if queue:
            self._show("")
            self._phase = Phase.CONFIRM
        else:
            self._show("There is no install command to run here.")

    def _apply(self):
        queue = self._queue
        self._set_job(lambda: install_all(self._project, queue),
                      self._installed)

    def _installed(self, result):
        self._start_checks(self._checked)
        self._show(result.text, "good" if result.ok else "bad")

    def _details(self):
        if not self._checks:
            return []
        requirement = self._checks[self._cursor].requirement
        entries = (("check", command_text(requirement.check)),
                   ("needs", requirement.version),
                   ("install", requirement.install_text))
        return [(f"{name}: {text}", "dim") for name, text in entries if text]

    def _row(self, index, width):
        check = self._checks[index]
        style = "good" if check.ok else "bad"
        return [(symbols()[style] + " ", style),
                (pad_text(check.requirement.name, width),
                 "cursor" if index == self._cursor else ""),
                (check.text, style)]

    def lines(self, columns, rows):
        body = title_lines("requirements", self._project.name, columns)
        body.append([("", "")])
        arrows = symbols()["up"] + symbols()["down"]
        footer = self._footer("Run these commands?", (
            (arrows, "move"), ("enter", "install"), ("a", "install all"),
            ("r", "refresh"), ("q", "back")))
        # The commands get the full page, so the user sees them before a yes.
        if self._phase is Phase.CONFIRM:
            body += [[("  " + check.requirement.install_text, "accent")]
                     for check in self._queue]
            return with_footer(body, footer, rows)
        if not self._checks:
            if self._phase is not Phase.WORKING:
                body.append([("  " + NOTHING_REQUIRED, "dim")])
            return with_footer(body, footer, rows)
        width = min(max(text_width(check.requirement.name)
                        for check in self._checks) + 2, MAX_NAME_WIDTH)
        items = [self._row(index, width) for index in range(len(self._checks))]
        return self._page_lines(body, items, self._details(), footer, columns,
                                rows)


class CheckedJobPage(TaskPage):
    """Checks the requirements, and asks before its job when one is missing."""

    def __init__(self, project):
        super().__init__(project)
        self._missing = []

    def _check_then_run(self):
        self._start_checks(self._checked)

    def _checked(self, outcome):
        self._missing = missing(self._checks_of(outcome))
        if self._missing:
            self._phase = Phase.CONFIRM
        else:
            self._apply()

    def _done(self, result):
        self._show(result.text, "good" if result.ok else "bad")

    def _missing_details(self):
        return [(f"{check.requirement.name}: {check.text}", "bad")
                for check in self._missing]


class BuildPage(CheckedJobPage):
    def __init__(self, project, arguments):
        super().__init__(project)
        self._build = project.build
        default = self._build.find(self._build.default)
        if default:
            self._cursor = self._build.profiles.index(default)

    def _on_edit_key(self, key):
        self._move_cursor(key, len(self._build.profiles))
        if key in BACK_KEYS:
            self.finished = True
        elif key == "enter" and self._build.profiles:
            self._check_then_run()

    def _apply(self):
        profile = self._build.profiles[self._cursor]
        self._set_job(lambda: run_build(self._project, profile), self._done)

    def _details(self):
        if self._phase is Phase.CONFIRM:
            return self._missing_details()
        steps = self._build.profiles[self._cursor].steps
        return [(f"{index}. {command_text(step)}", "dim")
                for index, step in enumerate(steps, 1)]

    def lines(self, columns, rows):
        body = title_lines("build", self._project.name, columns)
        body.append([("", "")])
        arrows = symbols()["up"] + symbols()["down"]
        footer = self._footer("Something is missing. Build anyway?", (
            (arrows, "move"), ("enter", "build"), ("q", "back")))
        if not self._build.profiles:
            body.append([("  " + NO_PROFILES, "dim")])
            return with_footer(body, footer, rows)
        items = [[(pad_text(profile.name, 24),
                   "cursor" if index == self._cursor else ""),
                  ("default" if profile.name == self._build.default else "",
                   "dim")]
                 for index, profile in enumerate(self._build.profiles)]
        return self._page_lines(body, items, self._details(), footer, columns,
                                rows)


class TestsPage(CheckedJobPage):
    def __init__(self, project, arguments):
        super().__init__(project)

    def _on_edit_key(self, key):
        if key in BACK_KEYS:
            self.finished = True
        elif key == "enter" and self._project.test:
            self._check_then_run()

    def _apply(self):
        self._set_job(lambda: run_tests(self._project), self._done)

    def lines(self, columns, rows):
        body = title_lines("tests", self._project.name, columns)
        body.append([("", "")])
        footer = self._footer("Something is missing. Test anyway?", (
            ("enter", "run the tests"), ("q", "back")))
        if not self._project.test:
            body.append([("  " + NO_TESTS, "dim")])
            return with_footer(body, footer, rows)
        body.append([("  " + command_text(self._project.test), "dim")])
        if self._phase is Phase.CONFIRM:
            body.append([("", "")])
            body += [[("  " + text, style)]
                     for text, style in self._missing_details()]
        return with_footer(body, footer, rows)
