"""Command line and menu. A new command is one entry in COMMANDS."""

import argparse
import os
import sys
from dataclasses import dataclass
from typing import Callable

from .change_pages import AddPage, RemovePage
from .changes import (add_submodule, clean_path, default_path,
                      inspect_removal, remove_submodule)
from .git import GitError, defer_interrupts, repository_root
from .output import EXIT_FAILED, EXIT_INTERRUPTED, EXIT_OK, EXIT_USAGE
from .project import ConfigError, load_project
from .screens import MenuPage, SubmodulesPage, run_page
from .submodules import (Action, Target, bring_to_target, find_submodules,
                         inspect, make_plan, no_submodules_text)
from .builds import BUILD, DEPLOY, TASKS
from .task_commands import (add_check_arguments, add_test_arguments,
                            check_usage_error, profile_arguments,
                            profile_command, run_check, run_test_command)
from .task_pages import (BuildPage, CheckPage, DeployPage, TasksPage,
                         TestsPage)
from .terminal import (Terminal, enable_windows_codes, is_interactive, paint,
                       printable, symbols, text_width, use_utf8_output, uses_color)
from .update_page import UpdatePage
from .updates import run_update
from .version import VERSION


@dataclass
class Command:
    name: str
    title: str
    description: str
    add_arguments: Callable
    usage_error: Callable
    is_batch: Callable
    run_batch: Callable
    make_page: Callable
    needs_project: bool = True
    # Whether the menu shows it for this project.
    in_menu: Callable = lambda project: True


def add_submodule_arguments(parser):
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true",
                      help="fetch and show the state, change no files")
    mode.add_argument("--update", action="store_true",
                      help="update without the interactive page")
    parser.add_argument("--to", choices=[t.value for t in Target],
                        help="newest commit on the remote, or the commit that "
                             "the repository records (default: "
                             "submodules.target in asturtool.toml, or latest)")
    parser.add_argument("paths", nargs="*", metavar="PATH",
                        help="submodules to use (default: all)")


def submodule_usage_error(arguments):
    if arguments.paths and not (arguments.list or arguments.update):
        return "PATH needs --list or --update."
    return ""


def _run_one(root, submodule, target, only_list):
    status = inspect(root, submodule)
    plan = make_plan(status, target)
    if plan.possible and not only_list:
        result = bring_to_target(root, status, target)
        return result.text, *(("good", "good", True) if result.ok
                              else ("bad", "bad", False))
    if plan.action is Action.NONE:
        return plan.text, "good", "good", True
    if plan.action is Action.BLOCKED:
        return plan.text, "blocked", "warn", False
    return plan.text, "off", "accent", True


def run_submodules_batch(project, arguments):
    root = project.root
    target = Target(arguments.to) if arguments.to else project.target
    submodules = find_submodules(root, project.folder)
    wanted = [path.replace("\\", "/").rstrip("/") for path in arguments.paths]
    unknown = set(wanted) - {submodule.path for submodule in submodules}
    if unknown:
        print(f"asturtool: no such submodule: {', '.join(sorted(unknown))}",
              file=sys.stderr)
        return EXIT_USAGE
    if wanted:
        submodules = [s for s in submodules if s.path in wanted]
    if not submodules:
        print(printable(no_submodules_text(project.folder)))
        return EXIT_OK
    width = max(text_width(submodule.path) for submodule in submodules)
    color = uses_color() and sys.stdout.isatty()
    if color and os.name == "nt":
        enable_windows_codes()
    ok = True
    with defer_interrupts() as interrupted:
        for submodule in submodules:
            if interrupted.is_set():
                return EXIT_INTERRUPTED
            text, symbol, style, done = _run_one(root, submodule, target,
                                                 arguments.list)
            ok = ok and done
            mark = paint(symbols()[symbol], style, color)
            padding = " " * (width - text_width(submodule.path))
            print(f"{mark} {printable(submodule.path)}{padding}  "
                  f"{printable(text)}", flush=True)
        if interrupted.is_set():
            return EXIT_INTERRUPTED
    return EXIT_OK if ok else EXIT_FAILED


def _print_result(path, result):
    color = uses_color() and sys.stdout.isatty()
    if color and os.name == "nt":
        enable_windows_codes()
    symbol, style = ("good", "good") if result.ok else ("bad", "bad")
    print(f"{paint(symbols()[symbol], style, color)} {printable(path)}  "
          f"{printable(result.text)}")
    return EXIT_OK if result.ok else EXIT_FAILED


def add_add_arguments(parser):
    parser.add_argument("url", nargs="?", metavar="URL",
                        help="the repository to add (default: open the page)")
    parser.add_argument("path", nargs="?", metavar="PATH",
                        help="where to put it, from the repository root "
                             "(default: the name in the URL, in "
                             "submodules.folder of asturtool.toml)")
    parser.add_argument("--branch", default="", metavar="NAME",
                        help="the branch to follow (default: the default "
                             "branch of the remote)")


def add_usage_error(arguments):
    return "--branch needs URL." if arguments.branch and not arguments.url else ""


def run_add_batch(project, arguments):
    path = (clean_path(arguments.path) if arguments.path
            else default_path(project, arguments.url))
    with defer_interrupts():
        result = add_submodule(project, arguments.url, path, arguments.branch)
    return _print_result(path, result)


def add_remove_arguments(parser):
    parser.add_argument("path", nargs="?", metavar="PATH",
                        help="the submodule to remove (default: open the page)")
    parser.add_argument("--delete-ignored", action="store_true",
                        help="delete also the files that git ignores")


def remove_usage_error(arguments):
    if arguments.delete_ignored and not arguments.path:
        return "--delete-ignored needs PATH."
    return ""


def run_remove_batch(project, arguments):
    path = clean_path(arguments.path)
    submodule = next((s for s in find_submodules(project.root, project.folder)
                      if s.path == path), None)
    if submodule is None:
        print(f"asturtool: no such submodule: {printable(path)}", file=sys.stderr)
        return EXIT_USAGE
    with defer_interrupts() as interrupted:
        removal = inspect_removal(project, submodule)
        if interrupted.is_set():
            return EXIT_INTERRUPTED
        result = remove_submodule(project, removal, arguments.delete_ignored)
    if removal.ignored and not arguments.delete_ignored:
        result.text += ": use --delete-ignored"
    return _print_result(path, result)


COMMANDS = [
    Command("build", "Build", "Build the project",
            profile_arguments(BUILD), lambda arguments: "",
            lambda arguments: True, profile_command(BUILD), BuildPage),
    Command("test", "Run tests", "Run the tests of the project",
            add_test_arguments, lambda arguments: "",
            lambda arguments: True, run_test_command, TestsPage,
            in_menu=lambda project: bool(project.test)),
    Command("deploy", "Deploy", "Deploy the project",
            profile_arguments(DEPLOY), lambda arguments: "",
            lambda arguments: True, profile_command(DEPLOY), DeployPage,
            in_menu=lambda project: bool(project.deploy.profiles)),
    Command("run", "Run a task", "Run a task of the project",
            profile_arguments(TASKS), lambda arguments: "",
            lambda arguments: True, profile_command(TASKS), TasksPage,
            in_menu=lambda project: bool(project.tasks.profiles)),
    Command("check", "Check requirements",
            "Check and install what the project needs",
            add_check_arguments, check_usage_error,
            lambda arguments: True, run_check, CheckPage),
    Command("submodules", "Update submodules",
            "Download or update the git submodules",
            add_submodule_arguments, submodule_usage_error,
            lambda arguments: arguments.list or arguments.update,
            run_submodules_batch, SubmodulesPage),
    Command("add", "Add a submodule", "Add a git submodule and stage it",
            add_add_arguments, add_usage_error,
            lambda arguments: bool(arguments.url), run_add_batch, AddPage),
    Command("remove", "Remove a submodule",
            "Remove a git submodule and stage the removal",
            add_remove_arguments, remove_usage_error,
            lambda arguments: bool(arguments.path), run_remove_batch,
            RemovePage),
    Command("update", "Update asturtool", "Look for a newer version of this tool",
            lambda parser: None, lambda arguments: "",
            lambda arguments: True, run_update, UpdatePage,
            needs_project=False),
]


def parse_arguments(arguments):
    parser = argparse.ArgumentParser(
        prog="asturtool", description="asturtool developer tool. Without a command, "
                                  "it opens the menu.")
    parser.add_argument("--version", action="version",
                        version=f"asturtool {VERSION}")
    parser.add_argument("--repo", default=".", metavar="FOLDER",
                        help="a folder in the repository to use (default: the "
                             "current folder)")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    for command in COMMANDS:
        command_parser = commands.add_parser(
            command.name, help=command.description,
            description=command.description)
        command.add_arguments(command_parser)
    return parser.parse_args(arguments)


def run_interactive(project, command, arguments):
    with Terminal() as terminal:
        if command:
            run_page(terminal, command.make_page(project, arguments))
            return
        while True:
            menu = MenuPage([c for c in COMMANDS if c.in_menu(project)],
                            project.name)
            run_page(terminal, menu)
            if menu.choice is None:
                return
            run_page(terminal, menu.choice.make_page(
                project, parse_arguments([menu.choice.name])))


def run(arguments):
    command = next((c for c in COMMANDS if c.name == arguments.command), None)
    error = command.usage_error(arguments) if command else ""
    if error:
        print(f"asturtool: {error}", file=sys.stderr)
        return EXIT_USAGE
    # An update must also work when the project needs a newer version.
    needs_project = command is None or command.needs_project
    project = (load_project(repository_root(arguments.repo)) if needs_project
               else None)
    if command and command.is_batch(arguments):
        return command.run_batch(project, arguments)
    if not is_interactive():
        print("asturtool: the menu needs a terminal. For a command without it, "
              "see: asturtool COMMAND --help", file=sys.stderr)
        return EXIT_USAGE
    run_interactive(project, command, arguments)
    return EXIT_OK


def main():
    use_utf8_output()
    arguments = parse_arguments(sys.argv[1:])
    try:
        return run(arguments)
    except (GitError, ConfigError) as error:
        print(f"asturtool: {error}", file=sys.stderr)
        return EXIT_FAILED
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
