"""Checks of the values in the configuration file."""


class ConfigError(Exception):
    pass


# A setting with a typing error must not silently become the default.
def check_names(table, place, known):
    if not isinstance(table, dict):
        raise ConfigError(f"{place} must be a section")
    for name in table:
        if name not in known:
            raise ConfigError(f"unknown setting: {place}.{name}")


def text_setting(value, place):
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{place} must be a text")
    return value


# A command is a list, so no shell changes its quotes or its spaces.
def command_setting(value, place):
    if (not isinstance(value, list) or not value
            or not all(isinstance(part, str) and part.isprintable()
                       for part in value) or not value[0].strip()):
        raise ConfigError(f'{place} must be a command, like ["cmake", '
                          '"--version"]')
    return tuple(value)
