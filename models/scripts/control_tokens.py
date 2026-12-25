"""Each language model's control tokens, read from the model file itself (suveryn-tracker#412).

llama-server turns a model's control tokens in a prompt into real control tokens, wherever they stand. So document
text must never hold one: ``suveryn_harness.guard`` breaks every token listed in ``models/control-tokens/<id>.json``.
That list is not written by hand. It is read here from the vocabulary in the model file's header (GGUF's
``tokenizer.ggml.tokens`` and ``tokenizer.ggml.token_type``): every token of the types llama.cpp's tokenizer looks for
before anything else, which are control, user-defined and unknown (``cache_special_tokens`` in its ``llama-vocab.cpp``).

    python3 models/scripts/control_tokens.py --models-dir /path/to/models            # write each model's list
    python3 models/scripts/control_tokens.py --models-dir /path/to/models --check    # compare, change nothing

``--models-dir`` holds the files the manifest names. Only a model's first file is read: its header for the tokens,
and the whole of it for its checksum, which must be the manifest's, so a list is never read from another file than
the one the manifest pins. ``--check`` fails when a list differs from its model file: the GPU round runs it.

The header is read with Python's standard library, by GGUF's published layout (versions 2 and 3), so the appliance
and the round can run this from their copy of core. llama.cpp's own ``gguf`` package was looked at: it maps the whole
file and brings numpy and three more packages, for four fields of a header.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path
from typing import BinaryIO

MANIFEST = Path(__file__).parents[1] / "manifest.json"
LISTS = Path(__file__).parents[1] / "control-tokens"
# llama.cpp's token types (``llama_token_type``): the ones its tokenizer matches in a prompt as whole tokens.
UNKNOWN, CONTROL, USER_DEFINED = 2, 3, 4
SPECIAL = {UNKNOWN, CONTROL, USER_DEFINED}
_SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
_STRING, _ARRAY = 8, 9


def _read(f: BinaryIO, fmt: str):
    size = struct.calcsize("<" + fmt)
    data = f.read(size)
    if len(data) < size:
        raise ValueError("the file ends inside its header")
    return struct.unpack("<" + fmt, data)[0]


def _string(f: BinaryIO) -> str:
    length = _read(f, "Q")
    data = f.read(length)
    if len(data) < length:
        raise ValueError("the file ends inside its header")
    return data.decode("utf-8", errors="replace")


def _value(f: BinaryIO, kind: int):
    if kind in _SCALARS:
        return _read(f, _SCALARS[kind])
    if kind == _STRING:
        return _string(f)
    if kind == _ARRAY:
        item, count = _read(f, "I"), _read(f, "Q")
        return [_value(f, item) for _ in range(count)]
    raise ValueError(f"unknown value type {kind} in the header")


def header(path: Path, wanted: set[str]) -> dict:
    """The ``wanted`` fields of a GGUF file's header. Reading stops at the header's end, or once all are found."""
    with path.open("rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError("not a GGUF file")
        version = _read(f, "I")
        if version not in (2, 3):
            raise ValueError(f"GGUF version {version}: this reads versions 2 and 3")
        _read(f, "Q")  # the number of tensors
        found: dict = {}
        for _ in range(_read(f, "Q")):
            key, value = _string(f), _value(f, _read(f, "I"))
            if key in wanted:
                found[key] = value
                if len(found) == len(wanted):
                    break
        return found


def control_tokens(path: Path) -> list[str]:
    """The tokens of a model file that llama.cpp's tokenizer matches as whole tokens in a prompt, sorted."""
    fields = header(path, {"tokenizer.ggml.tokens", "tokenizer.ggml.token_type"})
    tokens, types = fields.get("tokenizer.ggml.tokens"), fields.get("tokenizer.ggml.token_type")
    if not tokens or not types or len(tokens) != len(types):
        raise ValueError("no vocabulary with token types in the header")
    return sorted({token for token, kind in zip(tokens, types) if kind in SPECIAL})


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 22):
            digest.update(block)
    return digest.hexdigest()


def listing(model: dict, tokens: list[str]) -> str:
    """A model's list as its file holds it: the model, the checksum of the file it was read from, the tokens."""
    return json.dumps({"model": model["id"], "read_from": model["files"][0]["file"],
                       "sha256": model["files"][0]["sha256"], "tokens": tokens}, ensure_ascii=False, indent=0) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--models-dir", type=Path, required=True, help="where the manifest's model files are")
    parser.add_argument("--check", action="store_true", help="compare each list with its model file, change nothing")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--lists", type=Path, default=LISTS)
    args = parser.parse_args(argv)
    failed = False
    for model in json.loads(args.manifest.read_text(encoding="utf-8"))["models"]:
        if model.get("role") != "llm":
            continue
        source, target = args.models_dir / model["files"][0]["file"], args.lists / f"{model['id']}.json"
        if not source.exists():
            if args.check:
                print(f"{model['id']}: not checked, {source.name} is not in {args.models_dir}")
                continue
            print(f"{model['id']}: {source.name} is not in {args.models_dir}", file=sys.stderr)
            failed = True
            continue
        if checksum(source) != model["files"][0]["sha256"]:
            print(f"{model['id']}: {source.name} IS NOT THE FILE THE MANIFEST PINS (its checksum differs): nothing read from it",
                  file=sys.stderr)
            failed = True
            continue
        text = listing(model, control_tokens(source))
        if args.check:
            same = target.exists() and target.read_text(encoding="utf-8") == text
            print(f"{model['id']}: {'the list matches the model file' if same else 'THE LIST DIFFERS FROM THE MODEL FILE'}")
            failed = failed or not same
        else:
            args.lists.mkdir(exist_ok=True)
            target.write_text(text, encoding="utf-8")
            print(f"{model['id']}: {len(json.loads(text)['tokens'])} control tokens written to {target}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
