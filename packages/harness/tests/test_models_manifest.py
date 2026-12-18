"""The models manifest pins what is downloaded (suveryn-tracker#134).

A publisher replaced a model file under the same name on 11 November 2026: the checksum caught it, and every fresh
set-up stopped, because the file was fetched from the publisher's ``main``. Each model names the commit that holds it.
"""
import configparser
import importlib.util
import json
import re
from pathlib import Path

import pytest

MANIFEST = json.loads((Path(__file__).parents[3] / "models" / "manifest.json").read_text(encoding="utf-8"))
COMMIT = re.compile(r"\b[0-9a-f]{40}\b")


def test_every_model_names_the_publishers_commit():
    for model in MANIFEST["models"]:
        assert COMMIT.search(model.get("revision", "")), f"{model['id']}: no revision (a commit of {model['source']})"


LLMS = [m for m in MANIFEST["models"] if m["role"] == "llm"]


def test_every_language_model_is_described_in_full():
    """The manifest is the only place a model is named (suveryn-tracker#335): each language model has its name, its files
    (each with its size and checksum, a model may be several), and exactly one is the default."""
    assert LLMS, "no language model in the manifest"
    for model in LLMS:
        assert model.get("name"), model["id"]
        assert model["files"], model["id"]
        for f in model["files"]:
            assert re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) and f["size_bytes"] > 0 and f["file"].endswith(".gguf"), (model["id"], f)
    assert sum(bool(m.get("default")) for m in LLMS) == 1


def test_every_language_model_says_the_gpu_memory_it_needs():
    """suveryn-tracker#339: the installation refuses a card smaller than the default model needs; the number is here,
    beside the model, in MiB as nvidia-smi counts a card's memory. The default needs more than a 24 GB card has
    (an RTX 4090: 24,564 MiB) and fits the 32 GB minimum (an RTX 5090: 32,607 MiB)."""
    for model in LLMS:
        assert type(model.get("gpu_memory_mib")) is int and 4096 <= model["gpu_memory_mib"] <= 196608, model["id"]
    default = next(m for m in LLMS if m.get("default"))
    assert 24564 < default["gpu_memory_mib"] <= 32607


def _presets_module():
    spec = importlib.util.spec_from_file_location("presets", Path(__file__).parents[3] / "models" / "scripts" / "presets.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_router_presets_are_written_from_the_manifest():
    """One place for a model's files and settings (suveryn-tracker#133, #335): models/scripts/presets.py writes llama-server's
    presets from each model's options; a model of several files is given its first file."""
    ini = configparser.ConfigParser(interpolation=None)
    ini.read_string(_presets_module().presets(MANIFEST, "/models"))
    assert ini.sections() == [m["id"] for m in LLMS]
    for model in LLMS:
        preset = ini[model["id"]]
        assert preset["model"] == f"/models/{model['files'][0]['file']}"
        assert (preset.get("load-on-startup") == "true") == bool(model.get("default")), model["id"]


def test_a_mistake_in_a_models_options_stops_the_presets():
    """An option is named once, short or long; a switch takes no value, and a word that is neither stops the writing
    rather than becoming a setting llama-server would read wrongly. So does a value its presets reader would cut short."""
    options = _presets_module().options
    assert options("-c 65536 -kvu --flash-attn on -ngl 99") == [("c", "65536"), ("kvu", "true"), ("flash-attn", "on"),
                                                                 ("ngl", "99")]
    assert options("--kv-unified -fa on") == [("kv-unified", "true"), ("fa", "on")]
    for wrong in ("65536", "--a=1", "-c 1 2", "--alias 'a; b'", "--alias a#b"):
        with pytest.raises(ValueError):
            options(wrong)


def test_a_model_that_thinks_is_fast_by_default_and_ends_its_thinking_at_the_budget():
    """A model that can think (its ``thinking.switch``) starts *Fast*: its presets switch reasoning off the way the pinned
    llama.cpp supports (``reasoning: off``; ``enable_thinking`` through ``chat-template-kwargs`` is deprecated there,
    suveryn-tracker#369), and a request turns it on with the switch (``llm``). At the budget each request gives (``THINKING_TOKENS``, the harness's only, suveryn-tracker#320),
    llama-server ends its reasoning with the manifest's sentence, one value in the presets; the budget itself is not in
    the presets. A model that can't think has no switch set."""
    ini = configparser.ConfigParser(interpolation=None)
    ini.read_string(_presets_module().presets(MANIFEST, "/models"))
    for model in LLMS:
        preset = ini[model["id"]]
        assert "reasoning-budget" not in preset
        switch = (model.get("thinking") or {}).get("switch")
        if switch:
            assert preset["reasoning"] == "off" and "chat-template-kwargs" not in preset, model["id"]
            # llama-server's --reasoning sets this one switch, and a request turns it back on by the same name
            assert switch == "enable_thinking", model["id"]
            assert preset["jinja"] == "true" and preset["reasoning-budget-message"].strip(), model["id"]
        else:
            assert "reasoning-budget-message" not in preset, model["id"]
