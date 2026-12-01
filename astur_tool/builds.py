"""The build profiles of a project: the [build] section."""

from dataclasses import dataclass

from .config import ConfigError, check_names, command_setting, text_setting
from .process import CommandError, command_text, run_live
from .submodules import Result


@dataclass(frozen=True)
class Profile:
    name: str
    steps: tuple


@dataclass(frozen=True)
class Build:
    profiles: tuple = ()
    default: str = ""

    def find(self, name):
        return next((p for p in self.profiles if p.name == name), None)


def _profile(name, table):
    place = f"build.profiles.{name}"
    if not name.strip() or name.startswith("-"):
        raise ConfigError(f"{place} is not a valid name")
    check_names(table, place, {"steps"})
    steps = table.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ConfigError(f"{place}.steps must be a list of commands")
    return Profile(name, tuple(
        command_setting(step, f"{place}.steps[{index}]")
        for index, step in enumerate(steps, 1)))


def parse_build(table):
    check_names(table, "build", {"default", "profiles"})
    profiles = table.get("profiles", {})
    if not isinstance(profiles, dict):
        raise ConfigError("build.profiles must be a section")
    profiles = tuple(_profile(*item) for item in profiles.items())
    if "default" not in table:
        return Build(profiles, profiles[0].name if len(profiles) == 1 else "")
    build = Build(profiles, text_setting(table["default"], "build.default"))
    if not build.find(build.default):
        raise ConfigError(f"build.default: there is no profile {build.default}")
    return build


def run_build(project, profile):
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
    return Result(True, f"{profile.name} is built")
