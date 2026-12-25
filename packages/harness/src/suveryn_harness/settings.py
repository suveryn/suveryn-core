"""How every package's settings are read from the environment: pydantic-settings, the standard beside pydantic
(suveryn-tracker#187). The settings themselves are beside what they set (``config.py`` here, the reader's
``config.py``, the gateway's ``settings.py`` and the modules its stores are in)."""

import os
from typing import Annotated, Any, Self

from pydantic import BeforeValidator, Field
from pydantic_settings import BaseSettings, EnvSettingsSource, SettingsConfigDict


class Settings(BaseSettings):
    """What an office or an installer can set, as typed fields (pydantic-settings, the standard beside pydantic;
    suveryn-tracker#187). A field an environment variable sets names it in full (``env("SUVERYN_MAX_PAGES", ...)``).

    Built in code (``RagSettings(work_dir=...)``), it holds what it is given and reads nothing from the environment,
    so a test's settings don't depend on the machine. ``from_env()`` reads the environment: only the variables its
    fields name, in exactly that spelling; an empty variable counts as not set; a value that doesn't fit stops the
    service with a message that names the variable and never repeats the value. Unchangeable once made."""

    model_config = SettingsConfigDict(frozen=True, extra="forbid", case_sensitive=True, populate_by_name=True,
                                      env_ignore_empty=True, hide_input_in_errors=True)

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
        return (init_settings,)  # no environment, no .env file, no secrets folder: ``from_env`` asks for the first

    @classmethod
    def from_env(cls) -> Self:
        named = {f.validation_alias for f in cls.model_fields.values() if isinstance(f.validation_alias, str)}
        # a field without a variable of its own is never set from the environment, whatever a variable is called
        return cls(**{name: value for name, value in EnvSettingsSource(cls)().items() if name in named})


def env(variable: str, default: Any = None, **more: Any) -> Any:
    """A field the environment variable ``variable`` sets; ``default`` when it isn't set."""
    return Field(default, validation_alias=variable, **more)


def _from_text(read):
    return BeforeValidator(lambda v: read(v) if isinstance(v, str) else v)


def _is_on(text: str) -> bool:
    word = text.strip().lower()
    if word not in ("on", "off"):
        raise ValueError("a switch is 'on' or 'off'")
    return word == "on"


def _switch(on: bool):
    return _from_text(lambda text: _is_on(text) is on)


def switch_is_on(variable: str, default: bool = False) -> bool:
    """A switch that belongs to no settings class (a test's own), read from the environment by the same rule: on or
    off in any case; not set or empty: ``default``; any other word stops, naming the variable."""
    text = os.environ.get(variable, "")
    if not text.strip():
        return default
    try:
        return _is_on(text)
    except ValueError as e:
        raise ValueError(f"{variable}: {e}") from None


# How a variable's text is read, where pydantic's own reading would differ from what the variable means.
WithoutEndSlash = Annotated[str, _from_text(lambda v: v.rstrip("/"))]
# A switch has two words, in every setting: on and off (in any case). Any other word stops the service, naming the
# variable: pydantic's own yes and no ("true", "1", "no") are no switch words here, so none of them can turn
# sign-in or the reader's sandbox off by accident. One convention (the founder's decision of 25 December 2026).
Switch = Annotated[bool, _switch(True)]          # true when the variable says on
SwitchedOff = Annotated[bool, _switch(False)]    # true when the variable says off: a field named for the off state


def choice(default: str):
    """A choice written in any case, with spaces around; only spaces: the default."""
    return _from_text(lambda v: v.strip().lower() or default)
