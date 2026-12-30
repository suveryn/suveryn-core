# suveryn-core

The engine of sūveryn: private AI for work that can't leave the premises. This repository holds the harness around the model, the API gateway, document ingestion and retrieval, the chat UI, and the official playbooks (deed intake, the one public reference playbook; the certified packs are in the private suveryn-packs repository and load from `SUVERYN_PACKS_DIR`). AGPL-3.0-or-later. The runtime services (PostgreSQL, Keycloak, llama-server) are installed by [suveryn-appliance](https://github.com/suveryn/suveryn-appliance), not here.

Start with the private [suveryn-handbook](https://github.com/suveryn/suveryn-handbook/blob/main/context/development-context.md#start-here), its *Start here*: the design principles, the project's words, and how a change reaches `main`. Its synthesis says what sūveryn is, what is decided and what is open. Then:

| To understand | Read |
|---|---|
| What exists, data flow, where confidential data lives, invariants, decisions with evidence, known limitations, the review checklist | [docs/architecture.md](docs/architecture.md) |
| The grounded prompt, injection handling, server-side calculation, citation checks | [docs/harness.md](docs/harness.md) |
| The design notes: the screens, cases, playbooks, the platform, answer checks, the codes the server says and how things are named | [docs/README.md](docs/README.md) lists them |
| Languages and copy rules | [docs/translations.md](docs/translations.md) |
| Each package | its `README.md` under `packages/` |

## Before you start

<!-- shared: copied from suveryn-handbook/context/claude-md-shared.md; change it there, never here -->

1. **Read the handbook's [*Start here*](https://github.com/suveryn/suveryn-handbook/blob/main/context/development-context.md#start-here)** before any work: the design principles, the project's words, how a change reaches `main`. If you can't open it, stop and say so. In a long session, read it again when the conversation has been summarised.
2. **One issue, one branch, one PR.** The change has an issue in suveryn-tracker and the branch is named for it. No branch is built on an unmerged branch. A coding agent never pushes: it delivers its commits as a branch fetched from a git bundle into the founder's local clone, never switching the branch that clone or another session is on, and checks the result is identical to what it built. Before it is delivered, a fresh session that did not build it reviews it ([the reviewer's brief](https://github.com/suveryn/suveryn-handbook/blob/main/context/review-brief.md)). Only the founder pushes and merges. No commit, PR, ticket or comment carries a mark of the AI tool: no `Co-Authored-By` or session line in a commit, no "Generated with" line or session link in a PR, no "(Claude)" in a ticket or comment.
3. **Before you ask for a merge**, say which design principle the change bends, if any, and why. A bent principle needs the founder's decision in the handbook before the merge.

<!-- /shared -->

## Rules

The handbook's [design principles](https://github.com/suveryn/suveryn-handbook/blob/main/context/development-context.md#the-design-principles) and its *How a change reaches `main`* hold here and are not repeated. These are the places in this code where they live:

- **The model:** everything that goes to it or checks what comes back passes through `suveryn_harness` (the prompt, citations, calculations, the thinking fallback); no second path, no `eval`, nothing tuned to one model.
- **Sources:** only uploaded documents are sources; every document records its `origin`, and sūveryn never cites its own output.
- **Offline:** no CDN asset in the chat UI; FastAPI's `/docs` stays off by default.
- **Confidential data:** fictional test documents only (`trap_deed.py`); the access log records kinds, ids and pages, never text.
- **All or nothing:** several writes to one store go in `PgStore.transaction()`; a change across stores is made of steps that are safe to repeat (`delete_case_everywhere`).
- **Failures and warnings:** a code of the registry (`suveryn_harness/messages.json`), never a sentence: `raise Problem(code, …)` for one that takes the answer's place, `message(code, …)` for one inside an answer or stored; the gateway answers Problem Details, anything unplanned gets a reference, and the page words the code in the reader's language (`lib/messages.ts`, `i18n/`; the appliance's web setup says the `setup` area's codes, worded in `setup/i18n/`). A code is named, and once released kept, as [docs/design/names.md](docs/design/names.md) says. [docs/design/messages.md](docs/design/messages.md); a test fails on a plain `HTTPException` in the gateway (`test_problems.py`). The appliance's helpers (backups, the clock) say the same registry's codes and the gateway passes them on (`messages.stored`).
- **Words at the edge:** the server stores what happened (a turn's kind, step, facts, values), never a sentence for the screen; the screen words it in the viewer's language, and the server writes words only into documents, in their document language. Dates, numbers, amounts and lists are formatted in one module (`packages/chat-ui/src/i18n/format.ts`; a test fails on `Intl`, `toLocale…` or `toFixed` elsewhere). The handbook's [decision of 12 November](https://github.com/suveryn/suveryn-handbook/blob/main/decisions/2026-11-12-meaning-on-the-server.md); the code catches up issue by issue (suveryn-tracker#126 to #131).
- **Screens:** built from the kit in `packages/chat-ui/src/ui/` (React Aria underneath); product components never import React Aria directly, and icons come through the kit. The end-to-end scenarios find every control by its role and name. A screen follows its design board (the handbook's [decision of 6 November](https://github.com/suveryn/suveryn-handbook/blob/main/decisions/2026-11-06-design-to-code.md)); a change to it updates its preview (`packages/chat-ui/src/preview/`, the README's *Screen previews*) and, once the board agrees, its baseline screenshot (the label *remake the baselines* on the PR; CI commits it) in the same PR; CI fails a screen that moved without one.
- **Brand:** copied from suveryn-brand at a pinned commit (`brand-lock.json`, `npm run brand:sync`); colours are `oklch(from var(--token) …)`, text sizes the brand's named styles, and spacing is on the brand's 4 px grid (`--space-*` tokens where one exists; the guidelines' *Spacing: a 4 px grid*). `npm test` fails on a colour or corner that isn't the brand's (`stylelint.config.mjs`, stylesheets only), a font-size literal, or a spacing value off the grid (`src/styles/grid.test.ts`).
- **Copy and languages:** [docs/translations.md](docs/translations.md) says where every string lives; a language file holds text, never code: a sentence with a value or a plural is ICU MessageFormat and nothing of our own (`m(…)`, `src/i18n/message.ts`; a screen gives the values by name, chooses between two messages when a value may be missing, and gives a list as text with its count). No sentence is glued from pieces: a reason is a whole sentence, a word that depends on a value is chosen inside the message, and no screen changes a text's case. An entry that chooses by a word has a note for the translator (`src/i18n/notes.ts`). `src/i18n/rules.ts` checks each against the brand's wording rules, and a missing language fails the build. Words a package reads or writes itself follow the same rule: the harness's (numbers in words, months, abbreviations), the rag's and the gateway's are in each package's `lang/<lang>.json`, none in the code, and a test fails on one in any package (`harness/tests/test_language.py`; the chat UI's `src/i18n/words-in-code.test.ts`).
- **One place:** each thing is known in one place: one reader of amounts and dates (`values.py`), one marking, one list of languages. A number that bounds something (a size, a count, a time, a budget) is a field of the limits register (`packages/limits`, a package below every other), read there (`limits.pool.stop_hold_seconds`) and never typed in code; the chat UI's copy is generated (`uv run python -m suveryn_limits`, then `npm run generate`). What stays out, and why, is in the head of the package. A setting an office or an installer can give is a typed field of a `Settings` class (`suveryn_harness/settings.py`, pydantic-settings) that names its variable, never an `os.environ` read; a switch is `on` or `off` in every setting (`Switch`), and any other word stops the service; a test lists the modules that still read by hand, each with why. The gateway describes itself in `packages/api-gateway/openapi.json` (written by `python -m suveryn_api_gateway.description`; a route or a model that changes changes the file in the same PR), its operations named by [docs/design/names.md](docs/design/names.md). Where the browser must know what the server knows, one shared case file tests both. Code nothing uses is removed.

## Verify

```bash
uv sync --all-packages --dev && uv run pytest -q          # Python (ruff: uvx ruff check --select F,E9 .)
cd packages/chat-ui && npm ci && npm run typecheck && npm test && npm run build
```

The end-to-end suite ([e2e/README.md](e2e/README.md)) runs on every PR in CI; locally, `uv run python e2e/stack.py up` then `uv run pytest e2e/tests`. A change to a screen or a flow that a scenario walks through changes the scenario in the same PR.

Before asking for a merge, walk the review checklist in [architecture.md §8](docs/architecture.md). The appliance pins this repository by commit; when and how that pin moves is the handbook's [*How a change reaches `main`*](https://github.com/suveryn/suveryn-handbook/blob/main/context/development-context.md#how-a-change-reaches-main), item 5.
