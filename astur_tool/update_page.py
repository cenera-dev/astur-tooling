"""The full-screen page that looks for a newer version."""

import textwrap

from .change_pages import ChangePage, Phase
from .git import GitError
from .screens import BACK_KEYS, title_lines, with_footer
from .updates import Update, find_update
from .version import VERSION


def _find():
    try:
        return find_update()
    except GitError as error:
        return Update(str(error))


class UpdatePage(ChangePage):
    def __init__(self, project, arguments):
        super().__init__(project)
        self._update = None
        self._look()

    def _look(self):
        self._start("Looking for a newer version", _find, self._found)

    def _found(self, outcome):
        # An unexpected error gives a Result, which also has a text.
        self._update = Update(outcome.text,
                              getattr(outcome, "commands", ()))

    # The thread only reads, so leaving in the middle is safe.
    def on_key(self, key):
        if key in BACK_KEYS:
            self.finished = True
        elif key == "r" and self._phase is Phase.EDIT:
            self._look()

    def lines(self, columns, rows):
        body = title_lines("update", VERSION, columns)
        body.append([("", "")])
        if self._update and self._phase is Phase.EDIT:
            body += [[("  " + line, "")] for line
                     in textwrap.wrap(self._update.text, max(columns - 4, 1))]
            body += [[("", "")]] if self._update.commands else []
            body += [line for command in self._update.commands
                     for line in self._wrapped(command, columns)]
        footer = self._footer("", (("r", "look again"), ("q", "back")))
        return with_footer(body, footer, rows)

    # The user copies the command, so no part of it can be cut.
    def _wrapped(self, command, columns):
        room = max(columns - 6, 1)
        return [[("    " + command[start:start + room], "accent")]
                for start in range(0, len(command), room)]
