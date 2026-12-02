"""The tests of a project: the [test] section."""

from .config import check_names, command_setting
from .process import CommandError, command_text, run_live
from .submodules import Result


# An empty tuple means that the project has no tests.
def parse_test(table):
    check_names(table, "test", {"command"})
    if not table:
        return ()
    return command_setting(table.get("command"), "test.command")


def run_tests(project, extra=()):
    command = (*project.test, *extra)
    print(f"\n{command_text(command)}", flush=True)
    try:
        code = run_live(command, project.root)
    except CommandError as error:
        return Result(False, str(error))
    if code:
        return Result(False, f"the tests failed with exit code {code}")
    return Result(True, "the tests passed")
