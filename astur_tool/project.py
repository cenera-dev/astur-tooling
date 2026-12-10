"""The repository to work on, and its settings from asturtool.toml."""

import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from .builds import Profiles, parse_profiles
from .config import ConfigError, check_names, text_setting
from .requirements import parse_requirements, version_matches
from .submodules import Target
from .testing import parse_test
from .version import VERSION

CONFIG_NAME = "asturtool.toml"
KNOWN_SECTIONS = {"asturtool", "project", "submodules", "requires", "build",
                  "deploy", "test", "tasks"}
KNOWN_SETTINGS = {"asturtool": {"version"}, "project": {"name"},
                  "submodules": {"folder", "target"}}


@dataclass(frozen=True)
class Project:
    root: Path
    name: str
    folder: str = ""
    target: Target = Target.LATEST
    requirements: tuple = ()
    build: Profiles = Profiles()
    deploy: Profiles = Profiles()
    test: tuple = ()
    tasks: Profiles = Profiles()


def _read(path):
    try:
        # Some Windows editors write a byte order mark, and TOML refuses it.
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(str(error)) from None


# This comes before every other check. A newer file can have settings that this
# version does not know, and an unknown setting would hide the real reason.
def _check_version(config):
    section = config.get("asturtool", {})
    if not isinstance(section, dict):
        raise ConfigError("asturtool must be a section")
    if "version" not in section:
        return
    wanted = text_setting(section["version"], "asturtool.version")
    if not version_matches(VERSION, wanted):
        raise ConfigError(f"this project needs asturtool {wanted}, and you "
                          f"have {VERSION}. See: asturtool update")


def _check_config(config):
    for section in config:
        if section not in KNOWN_SECTIONS:
            raise ConfigError(f"unknown section: {section}")
    for section, known in KNOWN_SETTINGS.items():
        settings = config.get(section, {})
        check_names(settings, section, known)
        for setting, value in settings.items():
            text_setting(value, f"{section}.{setting}")


def _folder(value):
    path = PurePosixPath(value.replace("\\", "/"))
    if path.is_absolute() or PureWindowsPath(value).anchor or (
            ".." in path.parts):
        raise ConfigError("submodules.folder must be inside the repository")
    return "/".join(path.parts)


def _target(value):
    try:
        return Target(value)
    except ValueError:
        choices = " or ".join(target.value for target in Target)
        raise ConfigError(f"submodules.target must be {choices}") from None


def load_project(root):
    try:
        config = _read(root / CONFIG_NAME)
        _check_version(config)
        _check_config(config)
        submodules = config.get("submodules", {})
        return Project(root, config.get("project", {}).get("name", root.name),
                       _folder(submodules.get("folder", "")),
                       _target(submodules.get("target", Target.LATEST.value)),
                       parse_requirements(config.get("requires", [])),
                       parse_profiles(config.get("build", {}), "build"),
                       parse_profiles(config.get("deploy", {}), "deploy"),
                       parse_test(config.get("test", {})),
                       parse_profiles(config.get("tasks", {}), "tasks"))
    except ConfigError as error:
        raise ConfigError(f"{CONFIG_NAME}: {error}") from None
