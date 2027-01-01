"""Reading a document is a package of its own (suveryn-tracker#445): it can be used, tested and moved without the
database, the search or the gateway."""

import ast
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "suveryn_documents"
OURS = {"suveryn_documents", "suveryn_harness", "suveryn_limits"}  # the packages below this one, and itself


def test_reading_uses_only_the_packages_below_it():
    used = {}
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])
            for name in names:
                used.setdefault(name.partition(".")[0], path.name)
    assert not {n: f for n, f in used.items() if n.startswith("suveryn") and n not in OURS}
    assert not {"psycopg", "pgvector", "sentence_transformers", "fastapi"} & set(used)


def test_the_reader_starts_without_the_database_or_the_search():
    """In a fresh Python, as the reader's process is: what it has loaded once it can read."""
    import subprocess

    code = "import sys, suveryn_documents.isolation, suveryn_documents.extract; print(*{m.partition('.')[0] for m in sys.modules})"
    loaded = set(subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True).stdout.split())
    assert "suveryn_documents" in loaded and not loaded & {"suveryn_rag", "suveryn_api_gateway", "psycopg"}
