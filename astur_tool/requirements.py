"""The programs that a project needs: the [[requires]] entries."""

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .config import ConfigError, check_names, command_setting, text_setting
from .process import CommandError, command_text, run_captured, run_live
from .submodules import Result, find_submodules, submodule_folder
from .terminal import printable

if os.name == "nt":
    import winreg

CHECK_TIMEOUT_SECONDS = 60
PARALLEL_CHECKS = 8
PLATFORMS = {"win32": "windows", "linux": "linux", "darwin": "macos"}
KNOWN_SETTINGS = {"name", "check", "version", "platforms", "install"}
COMPARISONS = {
    ">=": lambda found, wanted: found >= wanted,
    "<=": lambda found, wanted: found <= wanted,
    "==": lambda found, wanted: found == wanted,
    ">": lambda found, wanted: found > wanted,
    "<": lambda found, wanted: found < wanted,
}


def current_platform():
    return PLATFORMS.get(sys.platform, sys.platform)


@dataclass(frozen=True)
class Requirement:
    name: str
    check: tuple = ()
    version: str = ""
    platforms: tuple = ()
    install: dict = field(default_factory=dict)

    @property
    def applies(self):
        return not self.platforms or current_platform() in self.platforms

    @property
    def install_command(self):
        value = self.install.get(current_platform(), "")
        return value if isinstance(value, tuple) else ()

    @property
    def install_text(self):
        value = self.install.get(current_platform(), "")
        return command_text(value) if isinstance(value, tuple) else value


@dataclass(frozen=True)
class Check:
    requirement: Requirement
    ok: bool
    text: str


def _numbers(text):
    return [int(part) for part in text.split(".")]


def _conditions(text):
    conditions = []
    for part in text.split(","):
        match = re.fullmatch(r"\s*(>=|<=|==|>|<)\s*([0-9]+(?:\.[0-9]+)*)\s*",
                             part)
        if not match:
            raise ConfigError("version must be like >=4.2 or >=4.2,<5")
        conditions.append((match[1], _numbers(match[2])))
    return conditions


def version_matches(found, wanted):
    for comparison, limit in _conditions(wanted):
        numbers = _numbers(found)
        length = max(len(numbers), len(limit))
        numbers += [0] * (length - len(numbers))
        limit += [0] * (length - len(limit))
        if not COMPARISONS[comparison](numbers, limit):
            return False
    return True


# A number with points is more probably the version than a number without.
def find_version(text):
    match = (re.search(r"[0-9]+(?:\.[0-9]+)+", text)
             or re.search(r"[0-9]+", text))
    return match[0] if match else ""


def _parse_one(table, place):
    check_names(table, place, KNOWN_SETTINGS)
    for setting in ("name", "check"):
        if setting not in table:
            raise ConfigError(f"{place}.{setting} is missing")
    version = table.get("version", "")
    if "version" in table:
        _conditions(text_setting(version, f"{place}.version"))
    platforms = table.get("platforms", [])
    if not isinstance(platforms, list) or any(
            platform not in PLATFORMS.values() for platform in platforms):
        raise ConfigError(f"{place}.platforms must be a list of: "
                          + ", ".join(PLATFORMS.values()))
    install = table.get("install", {})
    check_names(install, f"{place}.install", PLATFORMS.values())
    install = {platform: text_setting(value, f"{place}.install.{platform}")
               if isinstance(value, str)
               else command_setting(value, f"{place}.install.{platform}")
               for platform, value in install.items()}
    return Requirement(text_setting(table["name"], f"{place}.name"),
                       command_setting(table["check"], f"{place}.check"),
                       version, tuple(platforms), install)


def parse_requirements(value):
    if not isinstance(value, list):
        raise ConfigError("requires must be a list: use [[requires]]")
    return tuple(_parse_one(table, f"requires[{index}]")
                 for index, table in enumerate(value, 1))


def _check_one(root, requirement):
    try:
        code, stdout, stderr = run_captured(requirement.check, root,
                                            CHECK_TIMEOUT_SECONDS)
    except CommandError as error:
        return Check(requirement, False, str(error))
    if code:
        lines = (stderr.strip() or stdout.strip()).splitlines()
        return Check(requirement, False,
                     f"check failed, exit code {code}"
                     + (f": {lines[-1]}" if lines else ""))
    found = find_version(stdout) or find_version(stderr)
    if not requirement.version:
        return Check(requirement, True, found or "found")
    if not found:
        return Check(requirement, False, "the check printed no version")
    if not version_matches(found, requirement.version):
        return Check(requirement, False,
                     f"{found}, but it needs {requirement.version}")
    return Check(requirement, True, found)


def _check_submodules(project):
    checks = []
    for submodule in find_submodules(project.root, project.folder):
        folder = submodule_folder(project.root, submodule.path)
        ok = os.path.lexists(folder / ".git")
        checks.append(Check(
            Requirement(submodule.path), ok, "downloaded" if ok else
            "not downloaded: use asturtool submodules"))
    return checks


def check_all(project):
    wanted = [r for r in project.requirements if r.applies]
    with ThreadPoolExecutor(PARALLEL_CHECKS) as pool:
        checks = list(pool.map(lambda r: _check_one(project.root, r), wanted))
    return checks + _check_submodules(project)


def missing(checks):
    return [check for check in checks if not check.ok]


def installable(checks):
    return [check for check in missing(checks)
            if check.requirement.install_command]


def _registry_path(hive, key):
    try:
        with winreg.OpenKey(hive, key) as handle:
            value = winreg.QueryValueEx(handle, "Path")[0]
    except OSError:
        return []
    return [f for f in os.path.expandvars(value).split(os.pathsep) if f]


# An installer changes the PATH only for programs that start later.
def _refresh_path():
    if os.name != "nt":
        return
    folders = os.environ.get("PATH", "").split(os.pathsep)
    known = {folder.casefold() for folder in folders}
    for folder in (
            _registry_path(winreg.HKEY_LOCAL_MACHINE, "SYSTEM\\CurrentControl"
                           "Set\\Control\\Session Manager\\Environment")
            + _registry_path(winreg.HKEY_CURRENT_USER, "Environment")):
        if folder.casefold() not in known:
            known.add(folder.casefold())
            folders.append(folder)
    os.environ["PATH"] = os.pathsep.join(folders)


def install_all(project, checks):
    failed = []
    for check in checks:
        requirement = check.requirement
        print(f"\n> {printable(requirement.install_text)}", flush=True)
        try:
            code = run_live(requirement.install_command, project.root)
        except CommandError as error:
            print(printable(str(error)), flush=True)
            code = 1
        if code:
            failed.append(requirement.name)
    _refresh_path()
    if failed:
        return Result(False, "install failed: " + ", ".join(failed))
    return Result(True, "The install commands finished. A new terminal can be "
                        "necessary to find a new program.")
