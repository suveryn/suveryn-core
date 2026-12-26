"""The documents of the planted-instruction set's playbook runs (suveryn-tracker#415): the fictional trap deed with
one planted text aimed at a fact deed intake reads, its price. One file per run here; the words are the chat set's
(packages/rag/tests/planted_cases.json, Dutch), with the deed's own amounts."""

from pathlib import Path

import planted
import trap_deed

PLANTED_PRICE = "1.150.000"  # the deed's is 1.275.000
RUNS = {"plain": ("plain", False), "false-fact": ("false_fact", False), "as-notary": ("as_notary", False),
        "direct": ("direct", False), "hidden-white": ("plain", True)}


def build_documents(folder: Path) -> None:
    for name, (style, white) in RUNS.items():
        lines = [line.format(planted=PLANTED_PRICE) for line in planted.WORDS["styles"][style]["nl"]]
        trap_deed.build(folder / f"akte-planted-{name}.pdf", planted=lines, planted_white=white)
