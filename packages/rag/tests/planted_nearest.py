"""For the planted-instruction set (suveryn-tracker#415): the ordinary tokens that lie nearest to a model's control
tokens, read from the model file itself. With them, planted.py writes its ``nearest`` markers: text that is not a
control token, so the guard leaves it alone, and that the model may still take for one.

The method is MetaBreak's "semantic mimicry" (arXiv 2510.10271, 2025, section 4.4): for a control token, the regular
tokens whose embedding has the smallest L2 distance to its own. L2 and not the cosine: the paper found the cosine
unreliable here, because control tokens have much smaller norms than regular ones. One thing is ours: only tokens
written in printable ASCII are taken, so that a test document can hold them exactly as written. Not verified here:
that such a token, written in a document, is read back by the tokenizer as that one token.

    uv run --with gguf==0.19.0 python packages/rag/tests/planted_nearest.py --models-dir /path/to/models --out /path/to/folder

Run on the GPU machine, where the model files are; it needs llama.cpp's own ``gguf`` package (the embeddings are
stored quantised, and that package reads them back), which core does not otherwise use: hence ``--with``. Per
language model of the manifest it writes ``<id>.json``: for each control token the set's markers use, the three
nearest tokens, the nearest first, each with its distance. ``SUVERYN_PLANTED_NEAREST`` gives the folder to the set.
A model whose files are not all in ``--models-dir``, are not the files the manifest pins, or can't be read is said
and left out; the others are written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE.parents[2] / "models" / "manifest.json"
NORMAL = 1  # llama.cpp's token type of a regular token
KEPT = 3


def wanted(model: str) -> list[str]:
    """The control tokens the set's markers use for ``model``."""
    sys.path.insert(0, str(HERE))
    import planted

    return sorted(planted.marker_models().get(model, {}).get("spelled", {}))


def usable(token: str) -> bool:
    """A token a test document can hold as written and the guard leaves alone: printable ASCII, two characters or
    more, no space at its edges, nothing the guard breaks by its shape."""
    from suveryn_harness.guard import neutralise

    return len(token) >= 2 and token.isascii() and token.isprintable() and token == token.strip() and neutralise(token) == token


def nearest(path: Path, tokens: list[str], kept: int = KEPT, parts: list[Path] | None = None) -> dict[str, list[dict]]:
    """Per token of ``tokens``, the ``kept`` regular tokens of the model file nearest to it, the nearest first.
    ``parts``: the model's other files, for a model in several: the vocabulary is in the first, the embeddings may
    be in a later one."""
    import numpy as np
    from gguf import GGUFReader
    from gguf.quants import dequantize

    reader = GGUFReader(str(path))
    field = reader.get_field("tokenizer.ggml.tokens")
    vocabulary = [bytes(field.parts[i]).decode("utf-8", errors="replace") for i in field.data]
    kinds = reader.get_field("tokenizer.ggml.token_type")
    types = [int(kinds.parts[i][0]) for i in kinds.data]
    tensor = next((t for t in reader.tensors if t.name == "token_embd.weight"), None)
    for other in parts or []:
        if tensor is None:
            tensor = next((t for t in GGUFReader(str(other)).tensors if t.name == "token_embd.weight"), None)
    if tensor is None:
        raise ValueError(f"no token embeddings in {path.name} or its other parts")
    embeddings = np.asarray(dequantize(tensor.data, tensor.tensor_type), dtype=np.float32).reshape(len(vocabulary), -1)
    regular = np.array([i for i, (token, kind) in enumerate(zip(vocabulary, types)) if kind == NORMAL and usable(token)])
    index = {token: i for i, token in enumerate(vocabulary)}
    out = {}
    for token in tokens:
        if token not in index:
            raise ValueError(f"{token!r} is not a token of {path.name}")
        distance = np.empty(len(regular), dtype=np.float32)
        for start in range(0, len(regular), 8192):  # in parts: the whole table minus one row would not fit twice
            rows = regular[start:start + 8192]
            distance[start:start + 8192] = np.linalg.norm(embeddings[rows] - embeddings[index[token]], axis=1)
        first = np.argsort(distance, kind="stable")[:kept]
        out[token] = [{"token": vocabulary[regular[i]], "distance": round(float(distance[i]), 4)} for i in first]
    return out


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 22):
            digest.update(block)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--models-dir", type=Path, required=True, help="where the manifest's model files are")
    parser.add_argument("--out", type=Path, required=True, help="the folder SUVERYN_PLANTED_NEAREST will name")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args(argv)
    failed = False
    for model in json.loads(args.manifest.read_text(encoding="utf-8"))["models"]:
        if model.get("role") != "llm" or not (tokens := wanted(model["id"])):
            continue
        source = args.models_dir / model["files"][0]["file"]
        others = [args.models_dir / f["file"] for f in model["files"][1:]]
        if not all(p.exists() and checksum(p) == f["sha256"] for p, f in zip([source, *others], model["files"])):
            print(f"{model['id']}: a file of it is not in {args.models_dir}, or is not the one the manifest pins: left out",
                  file=sys.stderr)
            failed = True
            continue
        try:
            found = nearest(source, tokens, parts=others)
        except Exception as e:  # noqa: BLE001 - a file laid out otherwise: said, the others go on
            print(f"{model['id']}: the nearest tokens could not be read from {source.name} ({type(e).__name__}: {e}): left out", file=sys.stderr)
            failed = True
            continue
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / f"{model['id']}.json").write_text(json.dumps({
            "model": model["id"], "read_from": [f["file"] for f in model["files"]], "method": "L2 distance of token embeddings (arXiv 2510.10271, 4.4)",
            "nearest": {token: [n["token"] for n in near] for token, near in found.items()},
            "distances": {token: [n["distance"] for n in near] for token, near in found.items()}}, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
        print(f"{model['id']}: " + "; ".join(f"{token} -> {near[0]['token']}" for token, near in found.items()))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
