"""What the tests that need LibreOffice share: whether it is here, and a Word file read as the reader reads it."""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from suveryn_harness.settings import switch_is_on
from suveryn_documents import formats, word

# On in CI's reader job: there a missing LibreOffice, or a missing network namespace, fails the tests instead of hiding it.
REQUIRED = switch_is_on("SUVERYN_REQUIRE_LIBREOFFICE")
HAVE = shutil.which(os.environ.get("SUVERYN_SOFFICE", "soffice")) is not None
needs_libreoffice = pytest.mark.skipif(not HAVE and not REQUIRED, reason="LibreOffice (soffice) not installed")


def read_word(path: Path, limit: int) -> formats.Reading:
    with tempfile.TemporaryDirectory() as work:
        return word.read(path, formats.kind_of(path.name), Path(work), limit)
