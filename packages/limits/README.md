# suveryn-limits

The limits register: every number in sūveryn that bounds something (a size, a count, a time, a budget), known in one place (the handbook's principle 6; the founder's decision of 23 December 2026, suveryn-tracker#187).

It is a package of its own, below every other, so that each can read it: the playbooks package, the harness, the reader, the gateway, and the chat UI through a generated copy.

```python
from suveryn_limits import limits

limits.pool.stop_hold_seconds
```

## How it works

- Each limit is a field of its area's model (pydantic): typed, with what it bounds and where its value comes from. Its name ends in what it counts.
- Code reads a limit here and never types the number. Four tests look for a number typed in code (`tests/test_limits.py`): at module level, inside a call, in a pattern, a length check or a schema, and in a cut (`name[:40]`); one found fails unless the test lists it with why. Each test's own text says what it doesn't see.
- `uv run python -m suveryn_limits` writes `limits.json` beside this README, and the web setup's four field lengths to the harness's `setup-limits.json`, which the setup screen and the appliance's setup service read. The chat UI's `npm run generate` writes `src/generated/limits.ts` from it. A limit that changes changes both files in the same PR.

## What is not here

The head of `src/suveryn_limits/__init__.py` says what stays out and why: what describes one model (`models/manifest.json`), a setting's value on an installation, facts of a file format or a method, a series or a scale, and the messages module, which the appliance reads with the standard library only.

## Layout

| Path | What it is |
|---|---|
| `src/suveryn_limits/__init__.py` | The register |
| `limits.json` | Its values, for the chat UI's generator (generated) |
| `tests/test_limits.py` | The tests that keep numbers out of the code |
