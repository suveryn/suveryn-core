"""llama-server's router presets, written from models/manifest.json (suveryn-tracker#133).

Each language model's ``llama_server_args`` in the manifest is llama-server's own options. On the command line they
are used as they are; for llama-server in router mode, where people choose the model per conversation, this writes
them as its presets file: one section per model, each option under its name without the dashes (short or long, as
llama.cpp's ``--models-preset`` format takes either), an option without a value as ``true``. So a model's file and
settings are written in one place, the manifest.

    python3 models/scripts/presets.py --models-dir /path/to/models [--models-max 1] [--memory-mib N] > /path/to/presets.ini
    llama-server --models-preset /path/to/presets.ini --models-max 1 --host 127.0.0.1 --port 8080

Each model's prompt cache (``-cram``, in system memory) is fitted to the machine (``fit_cache_ram``, suveryn-tracker#140):
the manifest's value is the ceiling. ``--args <model id>`` prints that model's options for the command line, fitted the
same way (scripts/gpu-round.sh).

Python's standard library only, so the appliance can run it from its copy of core.
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from pathlib import Path

MANIFEST = Path(__file__).parents[1] / "manifest.json"
_OPTION = re.compile(r"--?[a-z][a-z0-9-]*")
_NUMBER = re.compile(r"-?[0-9.]+")
_CACHE = re.compile(r"(?<!\S)(-cram|--cache-ram)\s+(-?[0-9]+)(?!\S)")

# The prompt cache is llama-server's copy of earlier prompts in system memory (-cram, MiB, per process: each model a
# process of its own in router mode). With a cap above zero it grows to the cap (llama.cpp b13171,
# tools/server/server-slot-sched.cpp), and a 32 GB cap got the model server killed on a 31 GB machine (#140).
RESERVE_MIB = 12288  # everything else on the machine: it peaked at 9,017 MiB on an L40S, 18 December, both models
# loaded and the reader working, the caches not yet full (#193); a starting value, to check on a 31 GB machine (#140)
CACHE_MIN_MIB = 1024  # a smaller share turns the cache off: answers stay right, a repeated long prompt is slower


CGROUP_LIMITS = ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes")  # cgroup v2, v1


def memory_mib(meminfo: str = "/proc/meminfo", cgroup_limits: tuple[str, ...] = CGROUP_LIMITS) -> int:
    """The memory this machine gives us in MiB: Linux's MemTotal, or a container's limit when that is lower (in a
    container, such as a rented GPU pod, MemTotal is the host's), the way the JVM's container support reads it."""
    total = next((int(line.split()[1]) // 1024 for line in Path(meminfo).read_text().splitlines()
                  if line.startswith("MemTotal:")), None)
    if total is None:
        raise ValueError(f"no MemTotal in {meminfo}")
    for path in cgroup_limits:
        try:
            limit = Path(path).read_text().strip()
        except OSError:
            continue
        if limit.isdigit():  # "max" (v2), or v1's near 2**63 for none, is no limit: MemTotal is lower anyway
            total = min(total, int(limit) // 2**20)
    return total


def fit_cache_ram(args: str, memory: int, models_max: int = 1) -> tuple[str, int, str]:
    """A model's llama-server options with its prompt cache fitted to the machine: the lowest of the manifest's value
    and an even share of the memory left beside everything else (``RESERVE_MIB``) for the models loaded at once; below
    ``CACHE_MIN_MIB`` the cache is off (0). Returns the options, the value and a sentence saying why."""
    if models_max < 1:
        raise ValueError("models_max is at least 1")
    found = _CACHE.findall(args)
    if len(found) != 1:  # without one, llama.cpp picks its own per model type: the manifest says it, once
        raise ValueError(f"the prompt cache (-cram) is to be given once: {args!r}")
    ceiling = int(found[0][1])
    share = (memory - RESERVE_MIB) // models_max
    shown = f"{memory:,} MiB of memory, {models_max} model{'s' if models_max > 1 else ''} at once"
    if ceiling == 0:
        value, why = 0, "prompt cache off, as the manifest says"
    elif 0 < ceiling <= share:  # the manifest's own value, small or not, fits
        value, why = ceiling, f"prompt cache {ceiling:,} MiB, the manifest's ({shown})"
    elif share >= CACHE_MIN_MIB:  # the machine's share is the limit (-1, no limit, too)
        value, why = share, f"prompt cache {share:,} MiB, what this machine has room for ({shown})"
    else:
        value, why = 0, f"prompt cache off: {shown}, under {RESERVE_MIB + CACHE_MIN_MIB * models_max:,} MiB"
    return _CACHE.sub(lambda m: f"{m.group(1)} {value}", args), value, why


def options(args: str) -> list[tuple[str, str]]:
    """``-c 65536 -kvu --flash-attn on`` as ``[("c", "65536"), ("kvu", "true"), ("flash-attn", "on")]``. A word that is
    neither an option nor the value right after one is refused, so a mistake in the manifest stops the writing; so is a
    value with ``;`` or ``#``, where llama-server's presets reader would end it."""
    words, out, i = shlex.split(args), [], 0
    while i < len(words):
        if not _OPTION.fullmatch(words[i]):
            raise ValueError(f"not an option: {words[i]!r} in {args!r}")
        name = words[i].lstrip("-")
        has_value = i + 1 < len(words) and (not words[i + 1].startswith("-") or _NUMBER.fullmatch(words[i + 1]))
        if has_value and any(c in words[i + 1] for c in ";#"):
            raise ValueError(f"a value llama-server's presets would cut at ';' or '#': {words[i + 1]!r}")
        out.append((name, words[i + 1] if has_value else "true"))
        i += 2 if has_value else 1
    return out


def presets(manifest: dict, models_dir: str, memory: int | None = None, models_max: int = 1) -> str:
    """The presets file for every language model in the manifest; the default one loads at start. With the machine's
    ``memory`` (MiB), each model's prompt cache is fitted to it (``fit_cache_ram``)."""
    folder = Path(models_dir).resolve()  # llama-server reads a relative path from where it runs: always absolute
    out = ["; Written by models/scripts/presets.py from suveryn-core's models/manifest.json; change the manifest.", ""]
    for model in (m for m in manifest["models"] if m.get("role") == "llm"):
        args = model["llama_server_args"]
        if memory is not None:
            args, _, why = fit_cache_ram(args, memory, models_max)
            out.append(f"; {why}")
            print(f"{model['id']}: {why}", file=sys.stderr)  # said where it is run, not only in the file
        # a model of several files: llama-server is given the first and finds the others beside it (suveryn-tracker#335)
        out += [f"[{model['id']}]", f"model = {folder / model['files'][0]['file']}"]
        out += [f"{key} = {value}" for key, value in options(args)]
        if model.get("default"):
            out.append("load-on-startup = true")
        out.append("")
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--models-dir", help="the folder that holds the model files")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--memory-mib", type=int, help="the machine's memory (default: /proc/meminfo's MemTotal)")
    parser.add_argument("--models-max", type=int, default=1, help="models loaded at once (llama-server's --models-max)")
    parser.add_argument("--args", metavar="MODEL_ID", help="print this model's options for the command line, fitted")
    a = parser.parse_args()
    if a.models_max < 1:
        parser.error("--models-max is at least 1")
    manifest = json.loads(a.manifest.read_text(encoding="utf-8"))
    try:
        memory = a.memory_mib if a.memory_mib is not None else memory_mib()
    except (OSError, ValueError):
        parser.error("this machine's memory is unknown (no /proc/meminfo): give the GPU machine's with --memory-mib")
    if a.args:
        model = next((m for m in manifest["models"] if m["id"] == a.args), None)
        if model is None:
            parser.error(f"no model {a.args!r} in the manifest")
        args, _, why = fit_cache_ram(model["llama_server_args"], memory, a.models_max)
        print(why, file=sys.stderr)
        print(args)
        return
    if not a.models_dir:
        parser.error("--models-dir is needed to write the presets")
    sys.stdout.write(presets(manifest, a.models_dir, memory, a.models_max))


if __name__ == "__main__":
    main()
