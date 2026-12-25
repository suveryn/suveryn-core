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


def test_the_prompt_cache_is_fitted_to_the_machines_memory():
    """suveryn-tracker#140: llama-server's prompt cache (-cram, system memory, per model loaded) grows to its cap, and the
    manifest's 32 GB got the model server killed on a 31 GB machine. The cap is the lowest of the manifest's value and an
    even share of the memory left beside everything else; a share under 1 GB turns the cache off, and says so."""
    m = _presets_module()
    fit, reserve, least = m.fit_cache_ram, m.RESERVE_MIB, m.CACHE_MIN_MIB
    args = "-c 65536 -cram 32768 --jinja"
    assert fit(args, 262144) == ("-c 65536 -cram 32768 --jinja", 32768,
                                 "prompt cache 32,768 MiB, the manifest's (262,144 MiB of memory, 1 model at once)")
    assert fit(args, 31000)[1] == 31000 - reserve  # never above what the machine has left
    assert fit(args, 64000, models_max=2)[1] == (64000 - reserve) // 2  # two models loaded: half each
    for memory, models_max in ((reserve + least - 1, 1), (reserve + 2 * least - 1, 2), (4000, 1)):
        fitted, value, why = fit(args, memory, models_max)
        assert value == 0 and "-cram 0 " in fitted and why.startswith("prompt cache off"), (memory, models_max)
    assert fit(args, reserve + least)[1] == least
    assert fit("-c 8192 --cache-ram -1", 31000)[0] == f"-c 8192 --cache-ram {31000 - reserve}"  # no limit: the share is
    assert fit("-cram 500", 262144)[1] == 500  # a small value the manifest chose is kept, not turned off
    assert fit("-cram 0", 262144)[1:] == (0, "prompt cache off, as the manifest says")
    for wrong in ("-cram 1 --cache-ram 2", "-c 8192"):  # given twice, or not at all: llama.cpp would pick per model type
        with pytest.raises(ValueError):
            fit(wrong, 262144)
    with pytest.raises(ValueError):
        fit(args, 262144, models_max=0)
    for model in LLMS:  # every model gives its cache, and its presets carry the fitted value
        # never 0: Status says a cache that is off is off for too little memory (suveryn-tracker#397)
        assert int(m._CACHE.search(model["llama_server_args"])[2]) != 0, model["id"]
        ini = configparser.ConfigParser(interpolation=None)
        ini.read_string(m.presets(MANIFEST, "/models", memory=31000))
        assert int(ini[model["id"]]["cram"]) == min(31000 - reserve, int(m._CACHE.search(model["llama_server_args"])[2]))


def test_the_machines_memory_is_a_containers_limit_when_that_is_lower(tmp_path):
    """In a container, such as a rented GPU pod, /proc/meminfo shows the host's memory: the container's own limit
    (cgroup v2's memory.max, v1's memory.limit_in_bytes) counts when it is lower, as the JVM's container support does."""
    memory_mib = _presets_module().memory_mib
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       263979008 kB\nMemFree:        1000 kB\n")  # 257,792 MiB
    limit = tmp_path / "memory.max"
    assert memory_mib(str(meminfo), (str(tmp_path / "none"),)) == 257792
    limit.write_text("max\n")
    assert memory_mib(str(meminfo), (str(limit),)) == 257792
    limit.write_text(f"{31 * 2**30}\n")
    assert memory_mib(str(meminfo), (str(tmp_path / "none"), str(limit))) == 31744
    limit.write_text("9223372036854771712\n")  # cgroup v1 without a limit
    assert memory_mib(str(meminfo), (str(limit),)) == 257792
    meminfo.write_text("MemFree: 1 kB\n")
    with pytest.raises(ValueError):
        memory_mib(str(meminfo), ())


def test_a_limit_per_request_comes_with_its_pool_and_slots():
    """suveryn-tracker#187: a model with ``--kv-unified-per-slot N`` also gives its pool (``-c``) and slots (``-np``),
    which the gateway shares out by the load (``pool.TokenPool``). The pool holds at least N: with ``-c`` given,
    llama-server caps each request at N but doesn't size the pool from it (llama.cpp b13171)."""
    from suveryn_harness import models
    for model in LLMS:
        args = model["llama_server_args"]
        n = models._slot_tokens(args)
        if n is not None:
            pool, slots = models._option(args, "-c", "--ctx-size"), models._option(args, "-np", "--parallel")
            assert pool and slots and pool >= n, model["id"]
            assert {"-kvu", "--kv-unified"} & set(args.split()), model["id"]  # without it llama-server splits -c between the slots
            # one person alone always gets a share, and no more than llama-server lets one request hold: a pool
            # smaller than the slots' kept room would leave every question waiting for a room that never comes
            from suveryn_limits import limits
            from suveryn_harness.pool import TokenPool
            spec = models.LanguageModel(id=model["id"], name="", files=(), thinking_switch=None, slot_tokens=n,
                                        pool_tokens=pool, slots=slots)
            assert pool >= slots * limits.pool.kept_per_free_slot_tokens, model["id"]
            assert TokenPool().offer(spec).tokens == TokenPool.alone(spec) == n, model["id"]


def _control_tokens_module():
    spec = importlib.util.spec_from_file_location("control_tokens", Path(__file__).parents[3] / "models" / "scripts" / "control_tokens.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _gguf(tokens: list[tuple[str, int]], version: int = 3) -> bytes:
    """A GGUF file's header as its published layout has it: a name, the vocabulary and each token's type."""
    import struct

    def string(s: str) -> bytes:
        return struct.pack("<Q", len(s.encode())) + s.encode()

    fields = [string("general.name") + struct.pack("<I", 8) + string("Fictional 1B"),
              string("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, len(tokens)) + b"".join(string(t) for t, _ in tokens),
              string("tokenizer.ggml.token_type") + struct.pack("<IIQ", 9, 5, len(tokens)) + b"".join(struct.pack("<i", k) for _, k in tokens)]
    return b"GGUF" + struct.pack("<IQQ", version, 0, len(fields)) + b"".join(fields) + b"\0" * 64


def test_a_models_control_tokens_are_read_from_its_own_file(tmp_path):
    """suveryn-tracker#412: the guard's list is the model file's vocabulary, the token types llama.cpp's tokenizer
    matches as whole tokens (unknown 2, control 3, user-defined 4), never an ordinary (1) or unused (5) one."""
    import hashlib

    script = _control_tokens_module()
    models, lists = tmp_path / "models", tmp_path / "lists"
    models.mkdir()
    file = _gguf([("<unk>", 2), ("de", 1), ("<|turn|>", 3), ("<tool>", 4), ("<spare_1>", 5), ("koper", 1)])
    (models / "Fictional-1B.gguf").write_bytes(file)
    manifest = tmp_path / "manifest.json"

    def pin(content: bytes) -> str:
        sha = hashlib.sha256(content).hexdigest()
        manifest.write_text(json.dumps({"models": [{"id": "fictional-1b", "role": "llm", "files": [{"file": "Fictional-1B.gguf", "sha256": sha}]},
                                                   {"id": "an-embedder", "role": "embedding"}]}), encoding="utf-8")
        return sha

    sha = pin(file)
    args = ["--models-dir", str(models), "--manifest", str(manifest), "--lists", str(lists)]
    assert script.main(args) == 0
    written = json.loads((lists / "fictional-1b.json").read_text(encoding="utf-8"))
    assert written == {"model": "fictional-1b", "read_from": "Fictional-1B.gguf", "sha256": sha, "tokens": ["<tool>", "<unk>", "<|turn|>"]}
    assert script.main([*args, "--check"]) == 0
    # another file under the same name (or the first megabytes of the right one): not the file the manifest pins,
    # so nothing is read from it, to write or to check
    other = _gguf([("<unk>", 2), ("<|turn|>", 3), ("<|new|>", 3)])
    (models / "Fictional-1B.gguf").write_bytes(other)
    assert script.main(args) == 1 and script.main([*args, "--check"]) == 1
    assert json.loads((lists / "fictional-1b.json").read_text(encoding="utf-8")) == written
    # the manifest pins the new file: the list on disk is the old file's, and the check says they differ
    pin(other)
    assert script.main([*args, "--check"]) == 1
    assert json.loads((lists / "fictional-1b.json").read_text(encoding="utf-8")) == written


def test_a_file_that_is_not_a_model_or_ends_in_its_header_is_refused(tmp_path):
    script = _control_tokens_module()
    for name, content in (("text.gguf", b"not a model"), ("cut.gguf", _gguf([("<unk>", 2), ("<s>", 3)])[:60]),
                          ("old.gguf", _gguf([("<s>", 3)], version=1))):
        (tmp_path / name).write_bytes(content)
        with pytest.raises(ValueError):
            script.control_tokens(tmp_path / name)
