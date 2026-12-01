"""The full-screen pages of the tool. A page draws lines and handles keys."""

import threading
from enum import Enum

from .git import GitError
from .submodules import (Action, Result, Status, Target, bring_to_target,
                         find_submodules, inspect, make_plan,
                         no_submodules_text, plural)
from .terminal import pad_text, spinner, symbols, text_width

BACK_KEYS = ("q", "esc", "ctrl_c")
KEY_WAIT_SECONDS = 0.08
PARALLEL_FETCHES = 8
MAX_NAME_WIDTH = 36


def run_page(terminal, page):
    while not page.finished:
        columns, rows = terminal.size()
        terminal.draw(page.lines(columns, rows))
        key = terminal.read_key(KEY_WAIT_SECONDS,
                                getattr(page, "wants_text", False))
        page.update()
        if key:
            page.on_key(key)
        job = getattr(page, "job", None)
        if job:
            page.job = None
            with terminal.suspended():
                job()


def title_lines(title, detail, columns):
    return [[("", "")],
            [("  asturtool ", "title"), (title, "bold"), ("  " + detail, "dim")],
            [("  " + symbols()["line"] * max(columns - 5, 0), "dim")]]


def help_line(*entries):
    spans = [("  ", "")]
    for key, text in entries:
        spans += [(key, "key"), (f" {text}   ", "dim")]
    return spans


def with_footer(body, footer, rows):
    room = max(rows - len(footer), 0)
    body = body[:room]
    return body + [[("", "")]] * (room - len(body)) + footer


def window_start(cursor, count, room):
    return max(0, min(cursor - room // 2, count - room))


class MenuPage:
    def __init__(self, entries, repository_name):
        self._entries = entries
        self._detail = repository_name
        self._cursor = 0
        self.finished = False
        self.choice = None

    def update(self):
        pass

    def lines(self, columns, rows):
        body = title_lines("developer tool", self._detail, columns)
        body.append([("", "")])
        for index, entry in enumerate(self._entries):
            current = index == self._cursor
            pointer = symbols()["pointer"] if current else " "
            body.append([(f"  {pointer} ", "cursor"),
                         (pad_text(entry.title, 24),
                          "cursor" if current else ""),
                         (entry.description, "dim")])
        arrows = symbols()["up"] + symbols()["down"]
        footer = [help_line((arrows, "move"), ("enter", "open"),
                            ("q", "quit"))]
        return with_footer(body, footer, rows)

    def on_key(self, key):
        if key in BACK_KEYS:
            self.finished = True
        elif key in ("up", "k"):
            self._cursor = (self._cursor - 1) % len(self._entries)
        elif key in ("down", "j"):
            self._cursor = (self._cursor + 1) % len(self._entries)
        elif key == "enter":
            self.choice = self._entries[self._cursor]
            self.finished = True


class Phase(Enum):
    LOADING = 1
    BROWSE = 2
    CONFIRM = 3
    APPLYING = 4


class SubmodulesPage:
    def __init__(self, project, arguments):
        self._project = project
        self._root = project.root
        self._target = (Target(arguments.to) if arguments.to
                        else project.target)
        self._cursor = 0
        self._log_offset = 0
        self._selected = set()
        self._results = {}
        self._message = ""
        self.finished = False
        self._submodules = []
        self._statuses = {}
        self._load()

    def _load(self):
        self._phase = Phase.LOADING
        self._message = ""
        self._statuses = {}
        self._active = ""
        try:
            self._submodules = find_submodules(self._root,
                                               self._project.folder)
        except GitError as error:
            self._submodules = []
            self._message = str(error)
        self._cursor = min(self._cursor, max(len(self._submodules) - 1, 0))
        self._start(self._inspect_all)

    def _start(self, work):
        self._error = ""

        def guarded():
            try:
                work()
            except Exception as error:
                self._error = f"unexpected error: {error}"

        self._worker = threading.Thread(target=guarded, daemon=True)
        self._worker.start()

    # Daemon threads: leaving the page must not wait for a slow remote.
    def _inspect_all(self):
        statuses = self._statuses
        slots = threading.Semaphore(PARALLEL_FETCHES)

        def inspect_one(submodule):
            with slots:
                if not self.finished:
                    statuses[submodule.path] = inspect(self._root, submodule)

        threads = [threading.Thread(target=inspect_one, args=(submodule,),
                                    daemon=True)
                   for submodule in self._submodules]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def _apply_all(self):
        for path in self._queue:
            self._active = path
            self._results[path] = bring_to_target(
                self._root, self._statuses[path], self._target)
        self._active = ""

    def update(self):
        if self._phase not in (Phase.LOADING, Phase.APPLYING):
            return
        if self._worker.is_alive():
            return
        self._active = ""
        if self._error:
            self._message = self._error
        for submodule in self._submodules:
            if submodule.path not in self._statuses:
                self._statuses[submodule.path] = Status(
                    submodule, error="the check failed: refresh")
        if self._phase is Phase.APPLYING and not self._error:
            self._load()
            return
        self._phase = Phase.BROWSE
        self._select_all_possible()

    def _plan(self, path):
        return make_plan(self._statuses[path], self._target)

    def _possible_paths(self):
        return [submodule.path for submodule in self._submodules
                if self._plan(submodule.path).possible
                and self._results.get(submodule.path, Result(True, "")).ok]

    def _select_all_possible(self):
        self._selected = set(self._possible_paths())

    def _current_path(self):
        if not self._submodules:
            return None
        return self._submodules[self._cursor].path

    def on_key(self, key):
        if self._phase is Phase.BROWSE:
            self._on_browse_key(key)
        elif self._phase is Phase.CONFIRM:
            self._on_confirm_key(key)
        elif self._phase is Phase.LOADING and key in BACK_KEYS:
            self.finished = True

    def _on_browse_key(self, key):
        if key in BACK_KEYS:
            self.finished = True
        elif key in ("up", "k"):
            self._move_cursor(-1)
        elif key in ("down", "j"):
            self._move_cursor(1)
        elif key == "page_down":
            self._log_offset += 5
        elif key == "page_up":
            self._log_offset = max(self._log_offset - 5, 0)
        elif key == "r":
            self._results = {}
            self._load()
        elif key in ("m", "tab"):
            self._switch_target()
        elif key == "a":
            self._toggle_all()
        elif key == "space":
            self._toggle_current()
        elif key == "enter":
            self._ask()

    def _on_confirm_key(self, key):
        if key in ("y", "enter"):
            self._queue = self._selected_in_order()
            self._results = {}
            self._phase = Phase.APPLYING
            self._start(self._apply_all)
        elif key == "n" or key in BACK_KEYS:
            self._phase = Phase.BROWSE

    def _move_cursor(self, step):
        if self._submodules:
            self._cursor = (self._cursor + step) % len(self._submodules)
            self._log_offset = 0

    def _switch_target(self):
        self._target = (Target.RECORDED if self._target is Target.LATEST
                        else Target.LATEST)
        self._results = {}
        self._message = ""
        self._log_offset = 0
        self._select_all_possible()

    def _toggle_all(self):
        possible = {path for path in self._statuses
                    if self._plan(path).possible}
        self._selected = set() if self._selected == possible else possible

    def _toggle_current(self):
        path = self._current_path()
        if path is None:
            return
        plan = self._plan(path)
        if plan.possible:
            self._message = ""
            self._selected ^= {path}
        else:
            self._message = f"{path}: {plan.text}"

    def _ask(self):
        if self._selected:
            self._message = ""
            self._phase = Phase.CONFIRM
        else:
            self._message = "Nothing is selected."

    def _selected_in_order(self):
        return [submodule.path for submodule in self._submodules
                if submodule.path in self._selected]

    def lines(self, columns, rows):
        detail = ("to the newest commit on the remote"
                  if self._target is Target.LATEST
                  else f"to the commit that {self._project.name} records")
        body = title_lines("submodules", detail, columns)
        body.append([("", "")])
        footer = self._footer(columns)
        room = max(rows - len(body) - len(footer), 1)
        if not self._submodules and self._phase is not Phase.LOADING:
            body.append([("  " + no_submodules_text(self._project.folder),
                          "dim")])
            return with_footer(body, footer, rows)
        list_room = max(min(len(self._submodules), room - 6), 1)
        start = window_start(self._cursor, len(self._submodules), list_room)
        visible = range(start, min(start + list_room, len(self._submodules)))
        body += [self._row(index) for index in visible]
        body += self._detail_lines(columns, room - list_room)
        return with_footer(body, footer, rows)

    def _row(self, index):
        path = self._submodules[index].path
        current = index == self._cursor
        pointer = symbols()["pointer"] if current else " "
        width = min(max(text_width(s.path) for s in self._submodules) + 2,
                    MAX_NAME_WIDTH)
        # One read: the worker thread can remove or add the entry between two.
        status = self._statuses.get(path)
        mark, mark_style = self._mark(path, status)
        text, style = self._state_text(path, status)
        head = status.head[:7] if status and status.head else ""
        return [(f"  {pointer} ", "cursor"), (mark + " ", mark_style),
                (pad_text(path, width), "cursor" if current else ""),
                (pad_text(head, 9), "dim"), (text, style)]

    def _mark(self, path, status):
        if status is None or path == self._active:
            return spinner(), "accent"
        if self._phase is Phase.APPLYING:
            if path in self._results:
                ok = self._results[path].ok
                return symbols()["good" if ok else "bad"], (
                    "good" if ok else "bad")
            if path in self._queue:
                return symbols()["on"], "dim"
        plan = make_plan(status, self._target)
        if plan.action is Action.NONE:
            return symbols()["good"], "good"
        if plan.action is Action.BLOCKED:
            return symbols()["blocked"], "warn"
        if path in self._selected:
            return symbols()["on"], "accent"
        return symbols()["off"], "dim"

    def _state_text(self, path, status):
        result = self._results.get(path)
        if status is None:
            return "checking the remote", "dim"
        if path == self._active:
            return "updating", "accent"
        if result:
            return result.text, "good" if result.ok else "bad"
        plan = make_plan(status, self._target)
        style = {Action.NONE: "good", Action.BLOCKED: "warn"}.get(
            plan.action, "accent")
        return plan.text, style

    def _detail_lines(self, columns, room):
        path = self._current_path()
        status = self._statuses.get(path)
        if status is None or room < 4:
            return []
        rule = symbols()["line"] * max(columns - 5, 0)
        lines = [[("", "")], [("  " + rule, "dim")]]
        notes = self._notes(status)
        lines += [[("  " + text, style)] for text, style in notes]
        log = status.move_to(self._target).log
        log_room = max(room - len(lines) - 1, 0)
        self._log_offset = min(self._log_offset, max(len(log) - log_room, 0))
        shown = log[self._log_offset:self._log_offset + log_room]
        for commit, age, subject in shown:
            lines.append([("  " + commit + "  ", "accent"),
                          (subject + "  ", ""), (age, "dim")])
        hidden = len(log) - self._log_offset - len(shown)
        if hidden > 0 and log_room:
            lines.append([(f"  {hidden} more: page down", "dim")])
        return lines[:room]

    def _notes(self, status):
        if status.error:
            return [(status.error, "bad")]
        arrow = symbols()["arrow"]
        if not status.present:
            notes = [("Downloads the recorded commit "
                      f"{status.recorded[:7]}.", "dim")]
            if self._target is Target.LATEST:
                notes.append(("Then moves to the newest commit on the remote.",
                              "dim"))
            return notes
        move = status.move_to(self._target)
        notes = []
        if status.fetch_error:
            notes.append((status.fetch_error, "bad"))
        if move.commit and move.commit != status.head:
            notes.append((f"{status.head[:7]} {arrow} {move.commit[:7]}   "
                          f"branch {status.branch}", "bold"))
        else:
            notes.append((f"branch {status.branch}", "dim"))
        if status.head != status.recorded:
            notes.append((f"{self._project.name} records {status.recorded[:7]}. To record "
                          f"{status.head[:7]}: git add "
                          f"{status.submodule.path}", "warn"))
        if status.changed_files:
            notes.append((plural(status.changed_files, "uncommitted change"),
                          "warn"))
        if status.unpushed:
            notes.append((plural(status.unpushed, "local commit") +
                          " not pushed", "warn"))
        return notes

    def _footer(self, columns):
        if self._phase is Phase.CONFIRM:
            count = plural(len(self._selected), "submodule")
            return [[(f"  Update {count}?  ", "bold"), ("y", "key"),
                     (" yes   ", "dim"), ("n", "key"), (" no", "dim")]]
        if self._phase is Phase.APPLYING:
            return [[(f"  {spinner()} Updating. Please wait.", "accent")]]
        if self._phase is Phase.LOADING:
            done = len(self._statuses)
            return [[(f"  {spinner()} Checking {done} of "
                      f"{len(self._submodules)}   ", "accent"),
                     ("q", "key"), (" back", "dim")]]
        message = [("  " + self._message, "warn")]
        arrows = symbols()["up"] + symbols()["down"]
        other = ("recorded" if self._target is Target.LATEST else "latest")
        entries = [(arrows, "move"), ("space", "select"), ("a", "all"),
                   ("enter", "update"), ("m", f"use {other}"),
                   ("r", "refresh"), ("q", "back")]
        single = help_line(*entries)
        if sum(text_width(text) for text, _ in single) < columns:
            return [message, single]
        return [message, help_line(*entries[:4]), help_line(*entries[4:])]
