"""`${VAR}` placeholders in configuration values, filled from the environment."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

_PLACEHOLDER = re.compile(r"\$\{([A-Z0-9_]+)\}")


class MissingVariableError(KeyError):
    """A placeholder names a variable that is not set (the message never shows values)."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name

    def __str__(self) -> str:
        return f"environment variable {self.name} is not set"


def expand(template: str, env: Mapping[str, str] | None = None) -> str:
    """Replace every `${NAME}` with its value; a missing or empty variable is an error."""
    env = os.environ if env is None else env

    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        if not env.get(name):
            raise MissingVariableError(name)
        return env[name]

    return _PLACEHOLDER.sub(value, template)
