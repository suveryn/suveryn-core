# sūveryn-core (AGPL-3.0-or-later)

Website: [suveryn.com](https://www.suveryn.com)

Engine, chat, RAG, API gateway and the official playbooks, and the [models manifest](models/manifest.json)
(metadata only; weights are never committed here).

**Start here:** the handbook's [*Start here*](https://github.com/suveryn/suveryn-handbook/blob/main/context/development-context.md#start-here) (private), then [CLAUDE.md](CLAUDE.md), [docs/architecture.md](docs/architecture.md) and the design notes in [docs/design/](docs/README.md).

Stack: Python 3.12, FastAPI, managed as a [uv](https://docs.astral.sh/uv/) workspace; React and TypeScript for the chat UI. Models are served by [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`).

Related repositories: [suveryn-docs](https://github.com/suveryn/suveryn-docs) (administration, the [hardware benchmark](https://github.com/suveryn/suveryn-docs/blob/main/benchmarks/2026-10-hardware-benchmark.md)), [suveryn-appliance](https://github.com/suveryn/suveryn-appliance) (OS image and runtime services: PostgreSQL, Keycloak, the model server), [suveryn-brand](https://github.com/suveryn/suveryn-brand) (mark, fonts, tokens), [suveryn-connector-sdk](https://github.com/suveryn/suveryn-connector-sdk) and [suveryn-connectors-registry](https://github.com/suveryn/suveryn-connectors-registry) (connectors).

> Read [The Sūveryn Manifesto](https://github.com/suveryn/suveryn-docs/blob/main/MANIFESTO.md) to understand why this project exists.

## Packages

| Package | Status |
|---|---|
| [`packages/harness`](packages/harness/README.md) | Everything around the model ([docs/harness.md](docs/harness.md)): the grounded prompt with numbered citations (`[n]` → `citations[n-1]`), document text kept from acting as instructions, the llama-server client, server-side calculations, each citation checked against its passage, and a playbook's facts read from its answer, JSON held to the facts' shape |
| [`packages/api-gateway`](packages/api-gateway/README.md) | FastAPI app: `POST /v1/conversations/{id}/questions`, `GET /v1/models`, `/v1/documents`, `/v1/conversations`, `/v1/cases` (with their playbooks), `/v1/me/avatar` and `GET /v1/users/{sub}/avatar`, `/v1/usage`, and Administration's `/v1/admin/users`, `/v1/admin/status`, `/v1/admin/backups`, `/v1/admin/cases` and its settings, `/v1/admin/playbooks`, `/v1/admin/usage`; `GET /health`; sign-in with Keycloak (`/auth/...`) and rate limits |
| [`packages/documents`](packages/documents/README.md) | Reading uploaded files (`ocr_fast` extraction for PDFs, LibreOffice for Word) in an isolated reader process |
| [`packages/rag`](packages/rag/README.md) | Document ingestion (the upload queue, integrity checks, chunking, bge-m3 embeddings, PostgreSQL + pgvector) and retrieval with page-level citations |
| [`packages/chat-ui`](packages/chat-ui/README.md) | The chat interface (React, TypeScript, Vite) in English, Dutch and French; answers to Word or Markdown, tables to Excel or CSV. Also the appliance's first-boot web setup |
| [`packages/limits`](packages/limits/README.md) | The limits register: every number that bounds something (a size, a count, a time, a budget), in one place, read by every other package and by the chat UI |
| [`packages/playbooks`](packages/playbooks/README.md) | The official playbooks as manifest files (deed intake first) and their loader: each one's routine, facts, identity and words; the gateway's runtime walks them in a case as a conversation ([docs/design/playbooks.md](docs/design/playbooks.md)) |
| `packages/mcp-host`, `connectors` | Placeholders for later phases |

## Run locally

1. Start llama-server on the GPU machine in **router mode**, so people can choose the model per conversation. Its presets are written from [models/manifest.json](models/manifest.json), which is the only place a model is named: its files with their sources and checksums, its display name, whether and how it thinks, and llama-server's options. Today: Qwen4 35B-A3B (the default) and Mistral Small 3.2 24B ([models/README.md](models/README.md)). Swapping a model is a change to that file, not to the code:
   ```bash
   python3 models/scripts/presets.py --models-dir /path/to/models --models-max 1 > /path/to/presets.ini
   llama-server --models-preset /path/to/presets.ini --models-max 1 --host 127.0.0.1 --port 8080
   ```
   `--models-max 1`: the GPU holds one of these models at a time; give `presets.py` the same number. Each model's prompt cache (`-cram`, in the machine's own memory) is fitted to the machine it runs on: the manifest's value at most, otherwise what is left beside 12 GiB for everything else, shared by the models loaded at once, and off below 1 GiB (suveryn-tracker#140). Written on another machine than the GPU one, give that one's memory: `--memory-mib`. The minimum card is 32 GB (an RTX 5090, suveryn-tracker#338): what Qwen4 takes with the document reader beside it is in the manifest (`gpu_memory_mib`; measured: [models/README.md](models/README.md)). The presets are named by the models' ids (the chat shows each model's name from the manifest); the gateway's default model (`SUVERYN_LLM_DEFAULT_MODEL`) must be one of them. A single-model llama-server (`llama-server -m <file> …`) still works; the chat then shows just that model.
2. If llama-server runs on a remote GPU box, forward its port to your machine:
   ```bash
   ssh -N -L 8080:127.0.0.1:8080 root@<gpu-host> -p <ssh-port>
   ```
3. Install and start the gateway. `uv sync` installs only what the gateway needs; on the GPU machine, `uv sync --all-packages` adds `rag` with Docling and PyTorch:
   ```bash
   uv sync
   uv run suveryn-gateway
   ```
   It listens on `http://127.0.0.1:8000`. Settings come from environment variables: `SUVERYN_LLM_BASE_URL` (default `http://127.0.0.1:8080`), `SUVERYN_HOST`, `SUVERYN_PORT`, `SUVERYN_LLM_TIMEOUT_S`.

   The interactive API pages (`/docs`, `/redoc`) are off by default, because FastAPI loads them from public CDNs, which doesn't work air-gapped and contacts third parties. Set `SUVERYN_API_DOCS=on` to turn on `/docs` on a connected development machine. The schema at `/openapi.json` is always available and is served locally.
4. Run the tests as [CLAUDE.md](CLAUDE.md#verify), *Verify*, says; no GPU is needed. The whole stack in a browser, with a stand-in model server, is [`e2e/`](e2e/README.md); CI runs it on every pull request.
5. For sign-in, run a development Keycloak as described in [packages/api-gateway/keycloak](packages/api-gateway/keycloak/README.md), or set `SUVERYN_AUTH=off` to work without it on your own machine.
6. Run the chat UI (see [packages/chat-ui](packages/chat-ui/README.md)):
   ```bash
   cd packages/chat-ui && npm ci && npm run dev
   ```

## API

`GET /health` returns 200 when the model backend is ready, and 503 when it is loading or unreachable. It is public, so it gives states only, no addresses or error texts (those are in the server log):

```json
{"status": "ok", "backend": {"reachable": true, "status": "ok", "url": null, "model": "qwen4-35b-a3b", "detail": null}, "documents": {"status": "ready", "detail": null}, "auth": {"status": "ready", "detail": null}, "history": {"status": "ready", "detail": null}, "usage": {"status": "ready", "detail": null}, "cases": {"status": "ready", "detail": null}, "directory": {"status": "ready", "detail": null}}
```

`documents.status` is `ready`, `starting`, `failed` or `unavailable` (no database or `rag` not installed); it doesn't affect the status code. `auth.status` is `unavailable` while Keycloak doesn't answer or can't sign anyone in (its database down); both are asked again at most every 15 s.

Every `/v1/...` request needs a signed-in user, and every `/v1/admin/...` request an administrator (403 before the body is read): the session cookie from `/auth/login` (a Keycloak access token as `Authorization: Bearer` only where `SUVERYN_AUTH_BEARER=on`, as in the end-to-end stack). Without one the answer is 401.

`GET /v1/models` lists the installed models: `[{"id": "qwen4-35b-a3b", "name": "Qwen4 35B-A3B", "files": ["Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf", …], "loaded": true, "default": true, "thinks": true}, …]`; `name`, `files` and `thinks` come from the manifest; `thinks` says the model can reason before it answers (the chat shows a brain on the model chip).

A question is asked in a conversation the server keeps (suveryn-tracker#251): `POST /v1/conversations/{id}/questions` under an id the client chose (a UUID), with `{"text": "...", "document_ids": ["<uuid>"], "model": "<id>", "thinking": false, "after": <seq>}`. `model` is optional (default: the appliance's default model); `document_ids` too: without it the answer is not grounded in any document. `after` is the number of the answer the question follows, needed once the conversation has one: the model reads the turns the server stored on the way to it.

The answer comes as Server-Sent Events: one `stored` event with the question's number, one or more `status` events naming what the server is doing (`searching`, `loading_model`, `reading`, `writing`), for a grounded answer one `sources` event, `delta` events (`{"text": "..."}`) as the answer is generated, one more `stored` with the answer's number too, then one `done` event with the whole answer, or an `error` event: a message of the registry, `{kind, code, params}` and an English `detail` ([docs/design/messages.md](docs/design/messages.md)). The whole answer:

```json
{"id": "...", "model": "Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf", "answer": "... [1] ...", "citations": [{"text": "...", "source": {"document_id": "...", "page": 3, "location": "p. 3 · Artikel 2"}}], "calculations": [], "finish_reason": "stop", "usage": {"prompt_tokens": 48, "completion_tokens": 62}}
```

**Citations.** With `document_ids`, `citations` holds the passages the model was given, in order, and the marker `[n]` in `answer` refers to `citations[n-1]`; clients show only the cited ones. Without `document_ids`, `citations` is `[]`: the answer is unsourced and must be shown as unverified. A citation with `source: null` is unsourced too.

**Calculations.** Totals and other arithmetic in a grounded answer are computed by the server, not the model; `calculations` lists each one (`expression`, `result`, `error`). What the checks found is in `warnings`, codes of the registry: a figure in the answer text that is in no passage and no calculation's result (`answer.figure_unverified`), a calculation's figure in no cited passage or a calculation that couldn't be made (`calc.*`); clients must show and flag them. See [docs/harness.md](docs/harness.md#4-the-checks).

Documents: `POST /v1/documents` (multipart upload of a PDF, Word or other file, the types in the [gateway's README](packages/api-gateway/README.md); returns a job; 429 when too many of the caller's documents are waiting), `GET /v1/documents/jobs/{id}`, `GET /v1/documents`, `GET /v1/documents/{id}/conversations`, `DELETE /v1/documents/{id}?conversations=clean|delete`. Conversations: `GET`/`DELETE /v1/conversations`, `GET`/`PATCH`/`DELETE /v1/conversations/{id}` (`PATCH` renames), `POST /v1/conversations/{id}/questions`, `POST /v1/conversations/{id}/turns/{seq}/document` (an answer saved to its case), `PUT /v1/conversations/{id}/pin`, `POST /v1/conversations/{id}/move` (into a case) and `POST /v1/conversations/{id}/share` (with its case). See [packages/api-gateway](packages/api-gateway/README.md).

## Licence

`suveryn-core` is licensed under the GNU Affero General Public License, version 3 or (at your option) any later version: SPDX `AGPL-3.0-or-later`. The full text is in [LICENSE](LICENSE).

Not covered by it:

- the sūveryn name and mark ([trademark policy](https://github.com/suveryn/suveryn-brand/blob/main/TRADEMARK_POLICY.md)); the copies in `packages/chat-ui` are explained in [its brand README](packages/chat-ui/src/brand/README.md);
- third-party software and models, each under its own licence ([UI notices](packages/chat-ui/public/THIRD-PARTY-NOTICES.txt), [models](models/manifest.json); [the name recogniser](packages/harness/THIRD-PARTY-NOTICES.md), whose Dutch and French pipelines are CC BY-SA 4.0 and LGPL-LR). On a GPU machine, PyTorch installs NVIDIA's CUDA libraries, which are proprietary and redistributed under NVIDIA's licence; see [docs/architecture.md](docs/architecture.md#5-decisions-and-their-evidence).
