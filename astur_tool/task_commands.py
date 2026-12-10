"""The check, build, deploy, test and run commands, without the full-screen
pages."""

from .builds import run_profile
from .git import defer_interrupts
from .output import (EXIT_FAILED, EXIT_OK, EXIT_USAGE, print_error, print_line)
from .requirements import check_all, install_all, installable, missing
from .terminal import is_interactive, pad_text, printable, text_width
from .testing import run_tests

NOTHING_REQUIRED = "There is nothing to check: no [[requires]], no submodules."
NO_TESTS = "There is nothing to test: no [test] in asturtool.toml."


def _checks(project):
    with defer_interrupts() as interrupted:
        checks = check_all(project)
    if interrupted.is_set():
        raise KeyboardInterrupt
    return checks


def _print_checks(checks):
    width = max(text_width(check.requirement.name) for check in checks)
    for check in checks:
        style = "good" if check.ok else "bad"
        print_line(style, style, pad_text(check.requirement.name, width)
                   + "  " + check.text)
        if not check.ok and check.requirement.install_text:
            print(f"    install: {printable(check.requirement.install_text)}")


def add_check_arguments(parser):
    parser.add_argument("--install", action="store_true",
                        help="run the install commands of what is missing")
    parser.add_argument("--yes", action="store_true",
                        help="install without a question")


def check_usage_error(arguments):
    if arguments.yes and not arguments.install:
        return "--yes needs --install."
    if arguments.install and not arguments.yes and not is_interactive():
        return "--install asks a question: without a terminal, add --yes."
    return ""


def _agreed(checks):
    print("\nThese commands will run:")
    for check in checks:
        print(f"  {printable(check.requirement.install_text)}")
    try:
        return input("Continue? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def run_check(project, arguments):
    checks = _checks(project)
    if not checks:
        print(NOTHING_REQUIRED)
        return EXIT_OK
    _print_checks(checks)
    queue = installable(checks)
    if arguments.install and queue and (arguments.yes or _agreed(queue)):
        result = install_all(project, queue)
        print("\n" + printable(result.text))
        checks = _checks(project)
        _print_checks(checks)
    return EXIT_FAILED if missing(checks) else EXIT_OK


def profile_arguments(task):
    def add(parser):
        parser.add_argument(
            "profile", nargs="?", metavar="PROFILE",
            help=f"the profile to {task.verb}, with its menus like "
                 f"menu/profile (default: {task.section}.default)")
        parser.add_argument("--list", action="store_true",
                            help=f"show the profiles and {task.verb} nothing")
        parser.add_argument("--no-check", action="store_true",
                            help=f"{task.verb} also when something is missing")
    return add


def _find_profile(profiles, name):
    profile = profiles.find(name)
    if profile is None:
        reason = (f"no such profile: {name}." if name
                  else "there is no default profile.")
        names = ", ".join(p.name for p in profiles.profiles)
        print_error(f"{reason} Use one of: {names}")
    return profile


def _is_ready(project, done, verb):
    failed = missing(_checks(project))
    if failed:
        _print_checks(failed)
        print_error(f"not {done}. Use asturtool check --install, or "
                    f"--no-check to {verb} anyway.")
    return not failed


def _print_result(result):
    print()
    style = "good" if result.ok else "bad"
    print_line(style, style, result.text)
    return EXIT_OK if result.ok else EXIT_FAILED


def profile_command(task):
    def run(project, arguments):
        profiles = getattr(project, task.section)
        if not profiles.profiles:
            print_error(task.nothing)
            return EXIT_USAGE
        if arguments.list:
            for profile in profiles.profiles:
                mark = ("  (default)" if profile.name == profiles.default
                        else "")
                print(printable(profile.name + mark))
            return EXIT_OK
        profile = _find_profile(profiles, arguments.profile or profiles.default)
        if profile is None:
            return EXIT_USAGE
        if not arguments.no_check and not _is_ready(project, task.done,
                                                    task.verb):
            return EXIT_FAILED
        return _print_result(run_profile(project, profile, task.done))
    return run


def add_test_arguments(parser):
    parser.add_argument("extra", nargs="*", metavar="ARGUMENT",
                        help="added to the test command; put -- before them "
                             "when one starts with -")
    parser.add_argument("--no-check", action="store_true",
                        help="test also when something is missing")


def run_test_command(project, arguments):
    if not project.test:
        print_error(NO_TESTS)
        return EXIT_USAGE
    if not arguments.no_check and not _is_ready(project, "tested", "test"):
        return EXIT_FAILED
    return _print_result(run_tests(project, arguments.extra))
