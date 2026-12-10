"""Profiles of steps, in optional submenus: the [build], [deploy] and [tasks]
sections."""

from dataclasses import dataclass

from .config import ConfigError, check_names, command_setting, text_setting
from .process import CommandError, command_text, run_live
from .submodules import Result

SEPARATOR = "/"


@dataclass(frozen=True)
class Profile:
    # The full name, with the submenus: "windows/release".
    name: str
    steps: tuple

    @property
    def short_name(self):
        return self.name.rpartition(SEPARATOR)[2]


@dataclass(frozen=True)
class Menu:
    """Profiles and submenus. The top menu has an empty name."""

    name: str = ""
    profiles: tuple = ()
    menus: tuple = ()

    @property
    def short_name(self):
        return self.name.rpartition(SEPARATOR)[2]

    def all_profiles(self):
        found = []
        for menu in self.menus:
            found += menu.all_profiles()
        return [*found, *self.profiles]

    def contains(self, name):
        return name.startswith(self.name + SEPARATOR) if self.name else True


@dataclass(frozen=True)
class Task:
    """What differs between the build, the deploy and the tasks."""

    section: str
    verb: str
    done: str

    @property
    def nothing(self):
        return (f"There is nothing to {self.verb}: no [{self.section}] "
                "profiles in asturtool.toml.")


BUILD = Task("build", "build", "built")
DEPLOY = Task("deploy", "deploy", "deployed")
TASKS = Task("tasks", "run", "done")


@dataclass(frozen=True)
class Profiles:
    menu: Menu = Menu()
    default: str = ""

    @property
    def profiles(self):
        return tuple(self.menu.all_profiles())

    def find(self, name):
        return next((p for p in self.profiles if p.name == name), None)


def _full_name(prefix, name, place):
    if (not name.strip() or name.startswith("-") or SEPARATOR in name
            or not name.isprintable()):
        raise ConfigError(f"{place} is not a valid name")
    return f"{prefix}{SEPARATOR}{name}" if prefix else name


def _profile(prefix, name, table, place):
    full = _full_name(prefix, name, place)
    check_names(table, place, {"steps"})
    steps = table.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ConfigError(f"{place}.steps must be a list of commands")
    return Profile(full, tuple(
        command_setting(step, f"{place}.steps[{index}]")
        for index, step in enumerate(steps, 1)))


def _section(table, place):
    if not isinstance(table, dict):
        raise ConfigError(f"{place} must be a section")
    return table


def _menu(name, table, place, known):
    check_names(table, place, known)
    profiles = _section(table.get("profiles", {}), f"{place}.profiles")
    menus = _section(table.get("menus", {}), f"{place}.menus")
    clashes = sorted(profiles.keys() & menus.keys())
    if clashes:
        raise ConfigError(f"{place}: {clashes[0]} is both a profile and a menu")
    menu = Menu(name, tuple(
        _profile(name, key, value, f"{place}.profiles.{key}")
        for key, value in profiles.items()), tuple(
        _menu(_full_name(name, key, f"{place}.menus.{key}"), value,
              f"{place}.menus.{key}", {"profiles", "menus"})
        for key, value in menus.items()))
    if name and not menu.all_profiles():
        raise ConfigError(f"{place} has no profiles")
    return menu


def parse_profiles(table, section):
    menu = _menu("", table, section, {"default", "profiles", "menus"})
    if "default" not in table:
        profiles = menu.all_profiles()
        return Profiles(menu, profiles[0].name if len(profiles) == 1 else "")
    found = Profiles(menu, text_setting(table["default"], f"{section}.default"))
    if not found.find(found.default):
        raise ConfigError(f"{section}.default: there is no profile "
                          f"{found.default}")
    return found


def run_profile(project, profile, done):
    count = len(profile.steps)
    for index, step in enumerate(profile.steps, 1):
        print(f"\n[{index}/{count}] {command_text(step)}", flush=True)
        try:
            code = run_live(step, project.root)
        except CommandError as error:
            return Result(False, f"step {index} of {count}: {error}")
        if code:
            return Result(False, f"step {index} of {count} failed "
                                 f"with exit code {code}")
    return Result(True, f"{profile.name} is {done}")
