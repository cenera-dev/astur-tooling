<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img src="assets/logo-light.svg" alt="asturtool" width="560">
  </picture>
</p>

<p align="center">
  A terminal tool that builds any project, checks what it needs, and manages
  its git submodules.
</p>

<p align="center">
  <a href="https://github.com/cenera-dev/astur-tooling/actions/workflows/ci.yml"><img src="https://github.com/cenera-dev/astur-tooling/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
</p>

```
  asturtool submodules  to the newest commit on the remote
  ───────────────────────────────────────────────────────────────────────

    ✔ dependencies/json     4f1c2a9  up to date
  ❯ ◉ dependencies/testing  4f1c2a9  2 new commits

  ───────────────────────────────────────────────────────────────────────
  4f1c2a9 → b83d07e   branch main
  b83d07e  Add fixtures  2 hours ago
  91aa5c0  Fix the runner on Windows  3 days ago

  ↑↓ move   space select   a all   enter update
  m use recorded   r refresh   q back
```

- **Interactive or scripted.** Use the full-screen pages, or one command in a
  script.
- **Careful.** It refuses a change when it could lose your local work.
- **Configured per project.** One small `asturtool.toml` in each repository.
- **No dependencies.** Only Python 3.11 or later, and git.

## Install

You need Python 3.11 or later, git, and one of
[pipx](https://pipx.pypa.io) or [uv](https://docs.astral.sh/uv/):

```
pipx install git+https://github.com/cenera-dev/astur-tooling.git@v0.5.0
```

```
uv tool install git+https://github.com/cenera-dev/astur-tooling.git@v0.5.0
```

To update it, run `asturtool update`. It looks for a newer release and shows the
command that installs it. `pipx upgrade` and `uv tool upgrade` stay on the
release that you installed. The tool looks for updates only when you ask.

To remove it, use `pipx uninstall asturtool` or `uv tool uninstall asturtool`.

## Use

In a folder of your project, open the menu:

```
asturtool
```

After you clone a project that uses asturtool, get it ready and build it:

```
asturtool submodules --update --to recorded
asturtool check --install
asturtool build
```

The tool uses the repository of the current folder. Inside a submodule, that is
the submodule. To use another repository, put `--repo` before the command:

```
asturtool --repo path/to/project submodules --list
```

## Configure a project

Put an `asturtool.toml` in the root of the project repository, and commit it:

```toml
[asturtool]
version = ">=0.4,<1"

[project]
name = "my-project"

[submodules]
folder = "dependencies"
target = "latest"
```

| Setting | Meaning | Default |
| --- | --- | --- |
| `asturtool.version` | Versions of asturtool that can use this file | All versions |
| `project.name` | Name that the tool shows | Name of the root folder |
| `submodules.folder` | Use only the submodules below this folder | All submodules |
| `submodules.target` | `latest` or `recorded`; `--to` overrides it | `latest` |

Every setting is optional, and so is the file. An unknown setting is an error.

### Requirements

Write one `[[requires]]` for each program that the project needs:

```toml
[[requires]]
name = "CMake"
check = ["cmake", "--version"]
version = ">=3.24,<5"
install.windows = ["winget", "install", "--id", "Kitware.CMake", "-e"]
install.linux = "See https://cmake.org/download"

[[requires]]
name = "Visual Studio"
platforms = ["windows"]
check = ["{python}", "tools/check_vs.py"]
version = ">=18.0"
```

| Setting | Meaning |
| --- | --- |
| `name` | Name that the tool shows |
| `check` | Command that exits with 0 when the program is there |
| `version` | Conditions on the version that the check prints (optional) |
| `platforms` | `windows`, `linux`, `macos` (default: all) |
| `install.<platform>` | A command to run, or a text to show (optional) |

The version is the first number with points in the output. For a special case,
let `check` run a script of the project. A submodule that is not downloaded also
counts as missing.

### Build

```toml
[build]
default = "debug"

[build.profiles.debug]
steps = [
    ["cmake", "--preset", "vs2026"],
    ["cmake", "--build", "--preset", "debug"],
]
```

The steps run in order in the root of the project, and the first failure stops
the build.

#### Submenus

When a project builds more than one target, put the profiles of each target in a
submenu. The page shows each submenu as a line that opens with enter, and `q`
goes back up:

```toml
[build]
default = "windows/release"

[build.menus.windows.profiles.release]
steps = [["cmake", "--build", "--preset", "windows-release"]]

[build.menus.android.profiles.debug]
steps = [["{python}", "tools/build_android.py", "--debug"]]

[build.profiles.clean]
steps = [["cmake", "--build", "--preset", "debug", "--target", "clean"]]
```

The full name of a profile has its submenus, like `windows/release`. Use it for
`default` and on the command line. A submenu can have profiles, other submenus,
or both. Without `menus`, the build works as before.

A command is a list, and it runs without a shell. A name without a folder comes
from the `PATH`. A name with a folder is relative to the project. `{python}` is
the Python that runs the tool. With pipx or uv, that Python has only the
standard library.

### Deploy

```toml
[deploy]
default = "staging"

[deploy.profiles.staging]
steps = [["{python}", "tools/deploy.py", "--to", "staging"]]

[deploy.profiles.production]
steps = [["{python}", "tools/deploy.py", "--to", "production"]]
```

`[deploy]` works like `[build]`: profiles of steps, with optional
[submenus](#submenus) and a `default`. A step is a command, or a script of the
project with `{python}`. Without `[deploy]`, the menu does not show **Deploy**.

### Tasks

```toml
[tasks.menus.emulator.profiles.start]
steps = [["{python}", "tools/emulator.py", "start"]]

[tasks.menus.emulator.profiles.stop]
steps = [["{python}", "tools/emulator.py", "stop"]]
```

`[tasks]` is for the other jobs of a project, like starting a device or
cleaning a cache. It works like `[build]`: profiles of steps, with optional
[submenus](#submenus) and a `default`. Without `[tasks]`, the menu does not show
**Run a task**.

### Tests

```toml
[test]
command = ["{python}", "tools/run_tests.py"]
```

The command runs in the root of the project, like a build step, and the tests
pass when it exits with 0. The project provides the script. Without `[test]`,
the menu does not show **Run tests**.

> [!WARNING]
> `check`, `build`, `deploy`, `test` and `run` run the commands of `asturtool.toml`. Use them
> only in a repository that you trust. The other commands do not run anything from it.

## Commands

| Command | What it does |
| --- | --- |
| `asturtool` | Open the menu, with a page for each command |
| `asturtool check` | Show what is missing or too old |
| `asturtool check --install` | Ask, then run the install commands |
| `asturtool check --install --yes` | Install without a question |
| `asturtool build` | Check, then build the default profile |
| `asturtool build PROFILE` | Build this profile |
| `asturtool build --no-check` | Build also when something is missing |
| `asturtool build MENU/PROFILE` | Build this profile of a submenu |
| `asturtool build --list` | Show the profiles |
| `asturtool deploy` | Check, then deploy the default profile |
| `asturtool deploy PROFILE` | Deploy this profile |
| `asturtool deploy --no-check` | Deploy also when something is missing |
| `asturtool deploy --list` | Show the profiles |
| `asturtool test` | Check, then run the test command |
| `asturtool test -- ARGUMENTS` | Add these arguments to the test command |
| `asturtool test --no-check` | Test also when something is missing |
| `asturtool run` | Check, then run the default task |
| `asturtool run MENU/PROFILE` | Run this task |
| `asturtool run --no-check` | Run also when something is missing |
| `asturtool run --list` | Show the tasks |
| `asturtool submodules` | Open the submodules page |
| `asturtool submodules --list` | Fetch and show the state |
| `asturtool submodules --update` | Update to the configured target |
| `asturtool submodules --update PATH` | Update only this submodule |
| `asturtool submodules --update --to recorded` | Use the recorded commits |
| `asturtool add` | Open the page to add a submodule |
| `asturtool add URL` | Add it below `submodules.folder` |
| `asturtool add URL PATH --branch NAME` | Choose the path and the branch |
| `asturtool remove` | Open the page to remove a submodule |
| `asturtool remove PATH` | Remove this submodule |
| `asturtool remove PATH --delete-ignored` | Delete its ignored files too |
| `asturtool update` | Look for a newer version of asturtool |
| `asturtool --version` | Show the version |

`PATH` is the path from the repository root, as in `.gitmodules`.

| Exit code | Meaning |
| --- | --- |
| 0 | Success |
| 1 | Failed or blocked |
| 2 | Wrong usage |
| 130 | Interrupted |

Set `NO_COLOR` to turn off colors, and `ASTURTOOL_ASCII` to use only ASCII symbols.

## What it protects

The tool never commits. `add` and `remove` stage their change, and you commit
it. After an update, use `git add` to record the new commit.

**Update** changes only a submodule that is clean, complete and published, and
the same for each of its nested submodules. Nested submodules move to the
commits that the new commit records, and missing ones are downloaded. It
refuses a commit that removes a downloaded nested submodule. It reports every
other state and leaves the files unchanged.

**Add** puts everything back when it fails. It refuses a URL that contains a
password, because `.gitmodules` would publish it.

**Remove** refuses when the submodule has uncommitted changes, or a commit that
the remote does not have. This includes other branches, stashes, tags and the
reflog. It asks the remote, so a downloaded submodule needs the network.

> [!WARNING]
> `remove` deletes the folder of the submodule and its repository in
> `.git/modules`. The hooks and local settings of that repository are lost.

## Development

| Path | Content |
| --- | --- |
| `astur_tool/app.py` | Command line and menu |
| `astur_tool/project.py` | Settings of `asturtool.toml` |
| `astur_tool/submodules.py` | Inspect and update |
| `astur_tool/changes.py` | Add and remove |
| `astur_tool/requirements.py`, `builds.py` | Check, install and build |
| `astur_tool/testing.py` | Run the tests of a project |
| `astur_tool/updates.py`, `version.py` | Releases and the version |
| `astur_tool/process.py` | Runs the commands of a project |
| `astur_tool/task_commands.py` | Command line of check and build |
| `astur_tool/screens.py`, `change_pages.py`, `task_pages.py`, `update_page.py` | Full-screen pages |
| `astur_tool/git.py`, `terminal.py` | Access to git and to the terminal |

A new command is one entry in `COMMANDS` in `app.py`. If it has settings, add
them to `project.py`.

To work on the tool, install it from a clone. Your changes apply immediately:

```
git clone https://github.com/cenera-dev/astur-tooling.git
pip install -e astur-tooling
```

Or run it without installation: `python path/to/astur-tooling/asturtool.py`.

Run the tests, which use temporary repositories and no network:

```
python -m unittest discover tests
```

### Release

1. Change `VERSION` in `astur_tool/version.py`, and the two tags in Install.
   Before 1.0, raise the middle number when an `asturtool.toml` that worked can
   stop working, and the last number for other changes.
2. Merge it, and wait until CI passes on `main`.
3. Make the tag on that commit, and push it:

```
git switch main
git pull
git tag v0.5.0
git push origin v0.5.0
```

GitHub Actions tests it again and creates the release. Users get a version as
soon as its tag exists. Do not move a tag: release the next version instead.

## License

[MIT](LICENSE)
