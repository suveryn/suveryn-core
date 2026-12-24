"""Engine settings, read from environment variables."""

import os
from dataclasses import dataclass, field

from . import models
from suveryn_limits import limits


@dataclass(frozen=True)
class LLMSettings:
    """How to reach the model server. Immutable; build with ``from_env()``."""

    # OpenAI-compatible llama.cpp server. In development this is usually an SSH tunnel to the GPU box.
    base_url: str = "http://127.0.0.1:8080"
    # The model a request without one gets, and the label when the backend doesn't report a name: the manifest's
    # default (``models``), unless ``SUVERYN_LLM_DEFAULT_MODEL`` says otherwise.
    default_model: str = field(default_factory=models.default_id)
    # How long the model may stay silent: every answer streams (suveryn-tracker#270), so this waits for its
    # first piece (a queue, reading the prompt) or for a stall, never caps an answer that is still being written.
    # A whole-document summary of a 60-page deed took ~60 s in the benchmark; 300 s leaves room for a queue
    # of several requests before the first piece.
    timeout_s: float = limits.model.silent_seconds

    @classmethod
    def from_env(cls) -> "LLMSettings":
        """Read ``SUVERYN_LLM_BASE_URL``, ``SUVERYN_LLM_DEFAULT_MODEL`` and ``SUVERYN_LLM_TIMEOUT_S``."""
        return cls(
            base_url=os.environ.get("SUVERYN_LLM_BASE_URL", cls.base_url).rstrip("/"),
            default_model=os.environ.get("SUVERYN_LLM_DEFAULT_MODEL") or models.default_id(),
            timeout_s=float(os.environ.get("SUVERYN_LLM_TIMEOUT_S", cls.timeout_s)),
        )
