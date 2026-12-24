"""``python -m suveryn_limits``: write the limits to limits.json, for the chat UI (``--check``: only compare)."""

import sys

from . import main

sys.exit(main(sys.argv[1:]))
