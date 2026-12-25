"""The language models, as ``models/manifest.json`` describes them: the only place a model is named (suveryn-tracker#335).

What the harness needs to know about a model, it reads here: its id, the name a person sees, its files (a model may
be several, llama-server is given the first), whether it can think before answering and how a request turns that on,
and which model is the default. Nothing in code names a model, so a model is added, replaced or removed by editing the
manifest (and its test), never the code.

``SUVERYN_MODELS_MANIFEST`` points at another manifest (tests use a fictional one); by default it is the repository's.
A manifest that can't be read gives no models: nothing then thinks, and the default comes from the settings alone.
That is logged as a warning (its path, once), because the chat then shows file names and never offers *Thorough*.

Beside the manifest, ``control-tokens/<id>.json`` holds each model's control tokens, read from the model file by
``models/scripts/control_tokens.py`` (suveryn-tracker#412): ``control_tokens`` gives them all to the guard.
"""

from __future__ import annotations

import json
import logging
import shlex
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from .settings import Settings, env

log = logging.getLogger("suveryn.harness")

MANIFEST = Path(__file__).resolve().parents[4] / "models" / "manifest.json"


@dataclass(frozen=True)
class LanguageModel:
    id: str                       # the router preset's name, and what a request sends as ``model``
    name: str                     # what a person sees ("Qwen4 35B-A3B")
    files: tuple[str, ...]        # the model's files, the first one given to llama-server
    thinking_switch: str | None   # the chat template's switch that turns thinking on and off; None: it can't think
    default: bool = False
    # The most one request may hold, prompt and answer together, in tokens: llama-server's ``--kv-unified-per-slot``
    # (suveryn-tracker#187). None: the manifest sets no limit per request, and nothing is counted.
    slot_tokens: int | None = None
    # llama-server's shared cache (``-c``), which the requests at work share, and how many run at once (``-np``):
    # the pool the gateway shares out by the load (``pool.TokenPool``). None when the manifest doesn't say.
    pool_tokens: int | None = None
    slots: int | None = None

    @property
    def thinks(self) -> bool:
        return self.thinking_switch is not None


class ModelsSettings(Settings):
    manifest: Path = env("SUVERYN_MODELS_MANIFEST", MANIFEST)  # another manifest than the one core comes with


def manifest_path() -> Path:
    return ModelsSettings.from_env().manifest


@lru_cache(maxsize=8)
def _load(path: str) -> tuple[LanguageModel, ...]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("models manifest %s can't be read (%s): no model is described", path, type(e).__name__)
        return ()
    out = []
    for m in data.get("models", []):
        if m.get("role") != "llm":
            continue
        out.append(LanguageModel(id=m["id"], name=m.get("name") or m["id"], files=tuple(f["file"] for f in m.get("files", [])),
                                 thinking_switch=(m.get("thinking") or {}).get("switch"), default=bool(m.get("default")),
                                 slot_tokens=_slot_tokens(m.get("llama_server_args") or ""),
                                 pool_tokens=_option(m.get("llama_server_args") or "", "-c", "--ctx-size"),
                                 slots=_option(m.get("llama_server_args") or "", "-np", "--parallel")))
    return tuple(out)


def _option(args: str, *names: str) -> int | None:
    """A whole-number option in a model's llama-server options, by any of its names (``-c 65536``, ``--ctx-size=65536``):
    its value. None without it, or unreadable."""
    try:
        words = shlex.split(args)
    except ValueError:
        return None
    for i, w in enumerate(words):
        value = words[i + 1] if w in names and i + 1 < len(words) else \
            w.split("=", 1)[1] if w.startswith(tuple(f"{n}=" for n in names if n.startswith("--"))) else None
        if value is not None:
            return int(value) if value.isdigit() and int(value) > 0 else None
    return None


def _slot_tokens(args: str) -> int | None:
    """``--kv-unified-per-slot N`` (or ``=N``) in a model's llama-server options: N. None without it, or unreadable."""
    return _option(args, "--kv-unified-per-slot")


def language_models() -> tuple[LanguageModel, ...]:
    """The manifest's language models, in its order."""
    return _load(str(manifest_path()))


def find(name: str | None) -> LanguageModel | None:
    """The model a name stands for: its id, or one of its files (llama-server in single-model mode reports the file it
    was started with, as a path). Case doesn't matter. None for a model the manifest doesn't know."""
    if not name:
        return None
    key = PurePosixPath(name).name.casefold()
    for m in language_models():
        if key == m.id.casefold() or key in (f.casefold() for f in m.files):
            return m
    return None


@lru_cache(maxsize=8)
def _control_tokens(path: str) -> frozenset[str]:
    out: set[str] = set()
    for m in _load(path):
        listed = Path(path).parent / "control-tokens" / f"{m.id}.json"
        try:
            # two characters or longer: a token is broken by a zero-width space inside it, and one character has no inside
            out.update(t for t in json.loads(listed.read_text(encoding="utf-8"))["tokens"] if isinstance(t, str) and len(t) >= 2)
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("control tokens of model %s can't be read from %s (%s): the guard breaks the common ones only",
                        m.id, listed, type(e).__name__)
    return frozenset(out)


def control_tokens() -> frozenset[str]:
    """Every control token of every language model in the manifest, as each model's own file lists them
    (``control-tokens/<id>.json`` beside the manifest). A model without a readable list adds none, and that is
    logged as a warning (the model and the path, once): the guard then breaks only the tokens it knows by shape."""
    return _control_tokens(str(manifest_path()))


def default_id() -> str:
    """The manifest's default model's id; with none marked, its first language model; with none at all, ``""``."""
    models = language_models()
    return next((m.id for m in models if m.default), models[0].id if models else "")
