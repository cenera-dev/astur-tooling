"""The full-screen pages that add and remove a submodule."""

import threading
from enum import Enum

from .changes import (add_problem, add_submodule, clean_path, default_path,
                      inspect_removal, remove_submodule)
from .git import GitError
from .screens import BACK_KEYS, help_line, title_lines, window_start, with_footer
from .submodules import Result, find_submodules, no_submodules_text, plural
from .terminal import pad_text, spinner, symbols


class Phase(Enum):
    EDIT = 1
    WORKING = 2
    CONFIRM = 3
    DONE = 4


class ChangePage:
    """A page that runs its work in a thread and shows one message."""

    def __init__(self, project):
        self._project = project
        self._phase = Phase.EDIT
        self._message = ""
        self._style = "warn"
        self._worker = None
        self._activity = ""
        self.finished = False

    @property
    def wants_text(self):
        return False

    def _start(self, activity, work, then):
        self._phase = Phase.WORKING
        self._activity = activity
        self._message = ""
        self._outcome = None

        def guarded():
            try:
                self._outcome = work()
            except Exception as error:
                self._outcome = Result(False, f"unexpected error: {error}")

        self._then = then
        self._worker = threading.Thread(target=guarded, daemon=True)
        self._worker.start()

    def update(self):
        if self._phase is Phase.WORKING and not self._worker.is_alive():
            self._phase = Phase.EDIT
            self._then(self._outcome)

    def _show(self, text, style="warn"):
        self._message = text
        self._style = style

    def _finish(self, result):
        self._show(result.text, "good" if result.ok else "bad")
        self._phase = Phase.DONE if result.ok else Phase.EDIT

    def on_key(self, key):
        if self._phase is Phase.EDIT:
            self._on_edit_key(key)
        elif self._phase is Phase.CONFIRM:
            if key == "y":
                self._apply()
            elif key == "n" or key in BACK_KEYS:
                self._phase = Phase.EDIT
        elif self._phase is Phase.DONE and (key == "enter"
                                            or key in BACK_KEYS):
            self.finished = True

    def _footer(self, question, entries):
        message = [("  " + self._message, self._style)]
        if self._phase is Phase.WORKING:
            return [[(f"  {spinner()} {self._activity}. Please wait.",
                      "accent")]]
        if self._phase is Phase.CONFIRM:
            return [[(f"  {question}  ", "bold"), ("y", "key"),
                     (" yes   ", "dim"), ("n", "key"), (" no", "dim")]]
        if self._phase is Phase.DONE:
            return [message, help_line(("enter", "back"))]
        return [message, help_line(*entries)]


class AddPage(ChangePage):
    LABELS = ("URL", "Path", "Branch")

    def __init__(self, project, arguments):
        super().__init__(project)
        self._values = ["", "", ""]
        self._field = 0

    @property
    def wants_text(self):
        return self._phase is Phase.EDIT

    def _request(self):
        url, path, branch = (value.strip() for value in self._values)
        return url, clean_path(path) or default_path(self._project, url), branch

    def _on_edit_key(self, key):
        last = len(self._values) - 1
        if isinstance(key, tuple):
            self._values[self._field] += key[1]
        elif key == "backspace":
            self._values[self._field] = self._values[self._field][:-1]
        elif key == "up":
            self._field = max(self._field - 1, 0)
        elif key in ("down", "tab"):
            self._field = min(self._field + 1, last)
        elif key == "enter" and self._field < last:
            self._field += 1
        elif key == "enter":
            self._ask()
        elif key in ("esc", "ctrl_c"):
            self.finished = True

    def _ask(self):
        problem = add_problem(self._project, *self._request())
        if problem:
            self._show(problem)
        else:
            self._show("")
            self._phase = Phase.CONFIRM

    def _apply(self):
        request = self._request()
        self._start("Downloading",
                    lambda: add_submodule(self._project, *request),
                    self._finish)

    def lines(self, columns, rows):
        body = title_lines("add a submodule", self._project.name, columns)
        body.append([("", "")])
        url, path, _ = self._request()
        hints = ("", path if url else "from the URL",
                 "the default branch of the remote")
        for index, label in enumerate(self.LABELS):
            current = index == self._field and self._phase is Phase.EDIT
            pointer = symbols()["pointer"] if current else " "
            value = self._values[index]
            # A long value shows its end, because the user types there.
            shown = value[-max(columns - 16, 1):]
            body.append([(f"  {pointer} ", "cursor"),
                         (pad_text(label, 8), "cursor" if current else ""),
                         (shown, ""), ("_" if current else "", "cursor"),
                         ("" if value else " " + hints[index], "dim")])
        arrows = symbols()["up"] + symbols()["down"]
        footer = self._footer(f"Add {path}?", (
            (arrows, "move"), ("enter", "next"), ("esc", "back")))
        return with_footer(body, footer, rows)


class RemovePage(ChangePage):
    def __init__(self, project, arguments):
        super().__init__(project)
        self._cursor = 0
        self._removal = None
        try:
            self._submodules = find_submodules(project.root, project.folder)
        except GitError as error:
            self._submodules = []
            self._show(str(error), "bad")

    def _on_edit_key(self, key):
        if key in BACK_KEYS:
            self.finished = True
        elif not self._submodules:
            return
        elif key in ("up", "k"):
            self._cursor = (self._cursor - 1) % len(self._submodules)
        elif key in ("down", "j"):
            self._cursor = (self._cursor + 1) % len(self._submodules)
        elif key == "enter":
            submodule = self._submodules[self._cursor]
            self._start("Checking",
                        lambda: inspect_removal(self._project, submodule),
                        self._checked)

    def _checked(self, removal):
        if isinstance(removal, Result):
            self._show(removal.text, "bad")
        elif removal.problem:
            self._show(removal.problem)
        else:
            self._removal = removal
            self._phase = Phase.CONFIRM

    # The question shows the number of ignored files, so yes includes them.
    def _apply(self):
        removal = self._removal
        self._start("Removing",
                    lambda: remove_submodule(self._project, removal, True),
                    self._finish)

    def _question(self):
        if self._removal is None:
            return ""
        text = f"Remove {self._removal.status.submodule.path}"
        if self._removal.ignored:
            text += f" and delete {plural(self._removal.ignored, 'ignored file')}"
        return text + "?"

    def lines(self, columns, rows):
        body = title_lines("remove a submodule", self._project.name, columns)
        body.append([("", "")])
        arrows = symbols()["up"] + symbols()["down"]
        footer = self._footer(self._question(), (
            (arrows, "move"), ("enter", "remove"), ("q", "back")))
        if not self._submodules:
            body.append([("  " + no_submodules_text(self._project.folder),
                          "dim")])
        room = max(min(len(self._submodules),
                       rows - len(body) - len(footer)), 1)
        start = window_start(self._cursor, len(self._submodules), room)
        for index in range(start, min(start + room, len(self._submodules))):
            current = index == self._cursor
            pointer = symbols()["pointer"] if current else " "
            body.append([(f"  {pointer} ", "cursor"),
                         (self._submodules[index].path,
                          "cursor" if current else "")])
        return with_footer(body, footer, rows)
