"""The full-screen pages that check the requirements, build, deploy, test and
run the tasks."""

from .builds import BUILD, DEPLOY, TASKS, Menu, run_profile
from .change_pages import ChangePage, Phase
from .process import command_text
from .requirements import (Check, Requirement, check_all, install_all,
                           installable, missing)
from .screens import (BACK_KEYS, MAX_NAME_WIDTH, title_lines,
                      window_start, with_footer)
from .submodules import Result
from .task_commands import NO_TESTS, NOTHING_REQUIRED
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


class ProfilesPage(CheckedJobPage):
    """The profiles of a menu. Enter opens a submenu, and q goes back up."""

    TASK = BUILD

    def __init__(self, project, arguments):
        super().__init__(project)
        self._profiles = getattr(project, self.TASK.section)
        self._menus = [self._profiles.menu]
        self._cursor = self._index_of(self._profiles.default)

    @property
    def _items(self):
        menu = self._menus[-1]
        return [*menu.menus, *menu.profiles]

    # The default profile, or the submenu that contains it.
    def _index_of(self, name):
        return next((index for index, item in enumerate(self._items)
                     if item.name == name
                     or isinstance(item, Menu) and item.contains(name)), 0)

    def _on_edit_key(self, key):
        items = self._items
        self._move_cursor(key, len(items))
        if key in BACK_KEYS and len(self._menus) > 1:
            left = self._menus.pop()
            self._cursor = self._items.index(left)
        elif key in BACK_KEYS:
            self.finished = True
        elif key == "enter" and items and isinstance(items[self._cursor],
                                                     Menu):
            self._menus.append(items[self._cursor])
            self._cursor = self._index_of(self._profiles.default)
        elif key == "enter" and items:
            self._check_then_run()

    def _apply(self):
        profile = self._items[self._cursor]
        self._set_job(lambda: run_profile(self._project, profile,
                                          self.TASK.done), self._done)

    def _details(self):
        if self._phase is Phase.CONFIRM:
            return self._missing_details()
        item = self._items[self._cursor]
        if isinstance(item, Menu):
            return [(profile.name, "dim") for profile in item.all_profiles()]
        return [(f"{index}. {command_text(step)}", "dim")
                for index, step in enumerate(item.steps, 1)]

    def _row(self, index, item):
        current = index == self._cursor
        default = self._profiles.default
        if isinstance(item, Menu):
            return [(pad_text(item.short_name + " " + symbols()["submenu"],
                              24), "cursor" if current else "bold"),
                    ("default" if item.contains(default) else "", "dim")]
        return [(pad_text(item.short_name, 24), "cursor" if current else ""),
                ("default" if item.name == default else "", "dim")]

    def lines(self, columns, rows):
        task = self.TASK
        place = self._menus[-1].name
        body = title_lines(task.section, self._project.name
                           + (f"  {place}" if place else ""), columns)
        body.append([("", "")])
        items = self._items
        opens = items and isinstance(items[self._cursor], Menu)
        arrows = symbols()["up"] + symbols()["down"]
        footer = self._footer(
            f"Something is missing. {task.verb.capitalize()} anyway?",
            ((arrows, "move"), ("enter", "open" if opens else task.verb),
             ("q", "up" if len(self._menus) > 1 else "back")))
        if not items:
            body.append([("  " + task.nothing, "dim")])
            return with_footer(body, footer, rows)
        return self._page_lines(
            body, [self._row(index, item) for index, item in enumerate(items)],
            self._details(), footer, columns, rows)


class BuildPage(ProfilesPage):
    TASK = BUILD


class DeployPage(ProfilesPage):
    TASK = DEPLOY


class TasksPage(ProfilesPage):
    TASK = TASKS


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
