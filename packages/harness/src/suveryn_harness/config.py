"""Engine settings, read from environment variables."""

from pydantic import Field

from . import models
from .settings import Settings, Switch, WithoutEndSlash, env
from suveryn_limits import limits


class LibreOfficeSettings(Settings):
    """Where LibreOffice is: for Word files (``suveryn_documents.word``), old PowerPoint files (``old_office``) and
    the calculator (``spreadsheet``)."""

    program: str = env("SUVERYN_SOFFICE", "soffice")  # by name or by path
    # A Python with LibreOffice's module ``uno``, which gives a Word file's numbers: Ubuntu's own has it with LibreOffice.
    python: str = env("SUVERYN_SOFFICE_PYTHON", "/usr/bin/python3")


class CalculatorSettings(LibreOfficeSettings):
    """The calculator's process (``spreadsheet``)."""

    # A command prefix: the appliance's sandbox. Unset, LibreOffice still never runs with a network (``libreoffice``).
    wrapper: str = env("SUVERYN_CALCULATOR_WRAPPER", "")


class LLMSettings(Settings):
    """How to reach the model server. Immutable; build with ``from_env()``."""

    # OpenAI-compatible llama.cpp server. In development this is usually an SSH tunnel to the GPU box.
    base_url: WithoutEndSlash = env("SUVERYN_LLM_BASE_URL", "http://127.0.0.1:8080")
    # The model a request without one gets, and the label when the backend doesn't report a name: the manifest's
    # default (``models``), unless ``SUVERYN_LLM_DEFAULT_MODEL`` says otherwise.
    default_model: str = Field(default_factory=models.default_id, validation_alias="SUVERYN_LLM_DEFAULT_MODEL")
    # How long the model may stay silent: every answer streams (suveryn-tracker#270), so this waits for its
    # first piece (a queue, reading the prompt) or for a stall, never caps an answer that is still being written.
    # A whole-document summary of a 60-page deed took ~60 s in the benchmark; 300 s leaves room for a queue
    # of several requests before the first piece.
    timeout_s: float = env("SUVERYN_LLM_TIMEOUT_S", limits.model.silent_seconds, gt=0)
    # A measurement aid for the GPU round, not a defence (suveryn-tracker#415; ``grounding.SPOTLIGHT_NOTE``): the
    # excerpts' spaces marked, to see whether a model then follows planted text less. Nothing on an appliance sets it.
    spotlight: Switch = env("SUVERYN_SPOTLIGHT", False)
