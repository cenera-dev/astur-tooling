"""The check and build commands, without the full-screen pages."""

from .builds import run_build
from .git import defer_interrupts
from .output import (EXIT_FAILED, EXIT_OK, EXIT_USAGE, print_error, print_line)
from .requirements import check_all, install_all, installable, missing
from .terminal import is_interactive, pad_text, printable, text_width

NOTHING_REQUIRED = "There is nothing to check: no [[requires]], no submodules."
NO_PROFILES = "There is nothing to build: no [build.profiles] in asturtool.toml."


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


def add_build_arguments(parser):
    parser.add_argument("profile", nargs="?", metavar="PROFILE",
                        help="the profile to build (default: build.default)")
    parser.add_argument("--list", action="store_true",
                        help="show the profiles and build nothing")
    parser.add_argument("--no-check", action="store_true",
                        help="build also when something is missing")


def _find_profile(build, name):
    profile = build.find(name)
    if profile is None:
        reason = (f"no such profile: {name}." if name
                  else "there is no default profile.")
        names = ", ".join(p.name for p in build.profiles)
        print_error(f"{reason} Use one of: {names}")
    return profile


def _is_ready(project):
    failed = missing(_checks(project))
    if failed:
        _print_checks(failed)
        print_error("not built. Use asturtool check --install, or --no-check "
                    "to build anyway.")
    return not failed


def run_build_command(project, arguments):
    build = project.build
    if not build.profiles:
        print_error(NO_PROFILES)
        return EXIT_USAGE
    if arguments.list:
        for profile in build.profiles:
            mark = "  (default)" if profile.name == build.default else ""
            print(printable(profile.name + mark))
        return EXIT_OK
    profile = _find_profile(build, arguments.profile or build.default)
    if profile is None:
        return EXIT_USAGE
    if not arguments.no_check and not _is_ready(project):
        return EXIT_FAILED
    result = run_build(project, profile)
    print()
    style = "good" if result.ok else "bad"
    print_line(style, style, result.text)
    return EXIT_OK if result.ok else EXIT_FAILED
