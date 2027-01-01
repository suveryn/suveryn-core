# Messages: what the server says when something goes wrong, or needs checking

The handbook's decision of 12 November 2026, [*Messages are codes*](https://github.com/suveryn/suveryn-handbook/blob/main/decisions/2026-11-12-messages-are-codes.md),
as it is built here (suveryn-tracker#139; the appliance's web setup, #141). In one line: **the server sends, stores and logs a code with parameters,
never a sentence, and each screen words the code in its reader's language.**

## The four kinds

By what the person can do, not by how bad it is.

| Kind | Meaning | The person | Travels |
|---|---|---|---|
| `refused` | Nothing was done, nothing changed | Fixes the input, waits, or asks someone with the right | Instead of the answer, HTTP 4xx |
| `unavailable` | A known part is down (the database, the model, sign-in, a disk) | Waits, or tells the administrator which part | Instead of the answer, HTTP 5xx; or stored as a run's or an upload's error |
| `internal` | Nobody planned for it: a bug, a file that should be there | Reports the reference | Instead of the answer, HTTP 500, with a reference |
| `warning` | It was done, and something should be checked | Checks it | Inside the answer, never as an error |

## The registry

[`packages/harness/src/suveryn_harness/messages.json`](../../packages/harness/src/suveryn_harness/messages.json) lists
every code. It is the contract: the server may only use a listed code, the chat UI's build fails on a listed code
without words in every language, the appliance's web setup reads it from the core on the appliance and keeps no list
of its own, and a partner gets it with the API. A line:

```json
"upload.too_large": {"kind": "refused", "status": 413, "title": "The file is larger than `max_mb`.",
                     "params": {"max_mb": {"type": "number"}}, "since": "0.2.0"}
```

- **Name:** `area.condition`, lower case, two levels, named by the convention in [names.md](names.md): the
  condition states a fact about what is wrong, the thing first, and ends in one of a list of endings that each have
  one meaning. The areas are a short fixed list at the top of the file. The kind is not in the name.
- **`kind`** is chosen by what the person can do, never by how the message travels: `refused` (nothing was done),
  `unavailable` (a known part is down), `internal` (nobody planned for it), `warning` (done, check something).
  It fixes the status range when the code takes an answer's place: `refused` 4xx, `unavailable` 5xx, `internal`
  500. A refusal or a part that is down can also be an upload's or a run's stored error, or an answer's (the stream's
  `error` event and the stored turn, as `answer.empty`): such a code has no status
  and keeps its kind (`document.password_protected` is refused). A warning never has a status.
- **`title`:** English, for a developer reading the registry or an answer. Never shown to a person.
- **`params`:** each with a type (`number`, `string`, `id`). Raw values only: the reader's locale formats a number or
  a date, and an id becomes a label on the screen. `"private": true` marks client data (a file name, a case
  reference): it is never logged (`messages.loggable`).
- **`retry`:** trying again can help.
- **`since`:** the gateway version the code arrived in.

**A released code stays as it is** ([names.md](names.md), *Released*): a wrong name is retired and a new code
added. Many refusals are one situation seen from a screen that is out of date ("the run isn't waiting", "this step takes no answer"):
those share one code. A code is added for what a person can meet and act on, not for every sentence.

## On the server

`suveryn_harness.messages` is the one way to use a code:

- `message(code, **params)` gives `{kind, code, params}`, for a message inside an answer or stored (a calculation
  that couldn't be done carries its `code`).
- `raise Problem(code, detail, **params)` takes the answer's place. `detail` is English, for developers.
- A code that isn't listed, or a parameter it doesn't have, is a programming error at once.

The gateway (`problems.py`) answers every refusal and failure as Problem Details (RFC 9457,
`application/problem+json`):

```json
{"type": "urn:suveryn:problem:upload.too_large", "title": "The file is larger than `max_mb`.", "status": 413,
 "detail": "The file is larger than 100 MB.", "kind": "refused", "code": "upload.too_large", "params": {"max_mb": 100}}
```

`type` is a URN, a name and not an address: an appliance is offline. Three ways lead to this one shape:

1. A `Problem`: its own code.
2. A plain `HTTPException`, which only the framework raises (an unknown address): the general code of its status
   (`request.conflict`, `request.not_found` …; the registry's `general`, which the chat UI reads too), its English
   detail kept for developers. The page shows the general
   code's words, never the detail.
3. Anything unplanned: `system.internal` with a reference such as `7F3K-92QD` in `params.ref`. The log line has the
   reference, the request, the exception's type and where it was raised; never the exception's message, which may
   quote a document or name a file.

A request that doesn't validate is `request.invalid` with `errors` (where and what, never the values sent).

## On the screen

`packages/chat-ui/src/lib/messages.ts` words a message from the language tables (`messages`, `messageAreas`,
`messageKinds` in `src/i18n/<lang>.ts`): the code's own words, else its area's, else its kind's. So a code newer than
the screen still gets a sentence in the reader's language. The tables are typed from the registry, and
`messages.test.ts` fails on a code, area or kind without words in a language. An answer that isn't the gateway's (a
proxy's 502) gets its status's general code, from the registry's `general`.

A refresh the screen makes by itself (a list read again, the running playbooks every 15 s) never fails in silence
(suveryn-tracker#272). When the gateway can't be reached, the connection check speaks. When it refused or failed,
the line above the conversation says so once ("The screen couldn't be brought up to date. …" with the gateway's
words and reference), and what the screen shows stays. Each refresh has a name, so the line goes once every
refresh that failed works again, and a failure that goes on keeps it up without flickering (`refresh` in `App.tsx`,
`afterRefresh` in `lib/messages.ts`). A dialog says it in its own error line. `messages.test.ts` refuses
`.catch(() => {})` and `.catch(() => undefined)`.

**A screen acts on the code and its kind, never on the status** (suveryn-tracker#156). It keeps a failure itself (the
gateway's error, or a sentence of its own; its own words around a failure as `new Error(words, { cause })`), reads
what it means by its code (`failureOf` in `lib/messages.ts`: a conflict over a case's reference is
`case.reference_exists`, not a 409), and shows it through `components/FailureNotice.tsx` (a dialog through
`dialogFailure`, the line above the conversation through `FailureBanner`). Where a screen has a line of its own, a
failed answer's or the sign-in page's, the same rule decides it. How it reads follows the kind, as the founder chose on
4 December 2026 ("Icon + ink, calm when down"; the brand has no red and no yellow, so the icon and the ink carry it,
`noticeOf`):

| Kind | Icon | Ink | Try again |
|---|---|---|---|
| `refused` | alert circle | full | where the registry's `retry` says so |
| `unavailable` | cloud off | dimmed: nothing the person did is wrong | where the registry's `retry` says so |
| `internal` | alert circle | full, with its reference | where the registry's `retry` says so |
| `warning` | triangle | full | never |

Try again is offered only where the screen has something to try again (a list it reads; a dialog's own button is
its Try again). Beside that control, and beside *Regenerate* under a failed answer, the sentence leaves trying
again to it: a code whose own words say "try again" has words without it for that place (`messagesBesideRetry` in
each language file; `besideRetry`), and keeps what is more than that (a reference to pass on, the seconds to wait,
"ask your administrator to look at Status"). A thing is said once ([chat-ui.md](chat-ui.md) §1). A screen's own sentence about a failure keeps that failure behind it (`said`), or says its kind
(`failureAs`: a service that didn't answer is down); a sentence with nothing behind it reads as a refusal. One sentence per
situation: a refusal is said in its code's words, never in a second sentence of the screen's own.
`lib/codesNotStatus.test.ts` fails on a comparison of a status with a number outside the code that calls the gateway
(`api.ts`: 401 signs out, 429 slows down, 2xx is an answer), and names the two lines that stand for that code
elsewhere.

## The appliance's web setup

The setup's API is not the gateway: it is a small service in suveryn-appliance (`setup/suveryn-setup`) that runs
before there is a database or a sign-in. It says the same thing in the same shape (suveryn-tracker#141):

- Its codes are the registry's `setup` area, said through this package's `messages.py`, which the service loads
  from the pinned core at `/opt/suveryn/core` (the module uses the standard library only, and must stay so): one
  list, and the same Problem Details as the gateway's. A setup code is added, renamed or removed here first, and the
  change reaches the appliance when its pin moves, in the same PR as the appliance's service that says it. An answer refused field by field is `request.invalid`
  with `fields`: `{"password": {"kind": "refused", "code": "setup.password_too_short", "params": {"min": 15}}}`.
- What is stored or travels inside an answer is a message, `{kind, code, params}`: a share's test, why a restore's
  check failed, the step where provisioning stopped (`setup.provisioning_failed`, its `step` an id the screen names).
- Anything unplanned is `system.internal` with a reference, logged by the service with the request, the exception's
  type and where it was raised, never its message. The screen says the reference instead of "HTTP 500".

Two screens word codes, each for its own reader. The chat's tables (`src/i18n/<lang>.ts`) word every code but the
`setup` area; the setup's tables (`src/setup/i18n/<lang>.ts`) word that area in full sentences that speak of the
appliance and the partner, and its own `messageKinds` say anything else. Both meet the backup service's codes
(Administration › Backups; a restore in the setup): those are worded once, in `src/i18n/backups/<lang>.ts`, which
both tables take, and the setup says five its own way (`backup.damaged` among them, with the dates of the backups a
restore tried, suveryn-tracker#166; and `backup.file_system_unsupported` without Administration's "format it", since a
restore's disk holds the backups). `setup/screens.test.ts` fails on a `setup` or `backup` code
without words in a language, and on words for a code the registry doesn't list.

## The appliance's helpers: backups and the clock

The backup service and the clock helper are small programs in suveryn-appliance that run as root and answer through
files the gateway reads (suveryn-tracker#154). They keep no list of their own: they say codes of the registry's
`backup` and `clock` areas, loaded from the pinned core as the web setup does, and write them as they are.

- A helper writes a message where it wrote a word: `failure`, `{code, params}`, in a backup's status
  (`last_error`), a key test's result, an answer to a request; `fields`, a message per field, for a form it refuses.
- The gateway passes it on and decides nothing: `messages.stored` reads it against the registry as it is today (its
  kind comes from the registry, not from the file), and a code the registry doesn't know becomes `system.internal`.
  A playbook run's stored failure is read back by the same function.
- One code for one situation, whoever meets it: `backup.key_mismatch` is the key test's answer in Administration and
  the restore's in the web setup.
- A backup that fails on something nobody planned for (the database can't be dumped, encryption fails) is
  `system.internal` with a reference the backup's own log has.
  A failure the administrator can be told about has a code of its own: a link in a settings folder that a restore
  would refuse is `backup.link_unsafe` (a VM regression found the page saying "an unexpected error" for it).
- The gateway's own refusals for these pages are codes too: `backup.unavailable`, `backup.busy`, `clock.synced`,
  `clock.busy`, `clock.measurement_too_slow`, `clock.unavailable`.

## Which code a refusal gets

- Every refusal in the gateway is a `Problem`: `api-gateway/tests/test_problems.py` fails on a plain
  `HTTPException` anywhere in it.
- **By what the person can do.** A refusal a person can meet and act on gets a code of its own (a run
  is paused: `run.paused`; it has ended: `run.ended`; only the case manager confirms: `run.manager_only`).
  The many refusals that are one situation, a screen that is behind the run, share one (`run.moved_on`). What only
  a programming error or a deleted thing leads to takes the general code (`request.invalid`, `request.not_found`),
  written as a `Problem` so its English detail is still there for a developer.
- **What catches a refusal catches a `Problem`.** Two places act on a refusal from a shared check instead of passing
  it on (a conversation in a case the caller may not see reads as missing; a contributor may delete their own
  noticed upload). They catch `Problem` and read its `status`.
- **A failed reading says why as a code** (#152). A job that failed carries `failure`, `{kind, code, params}`,
  the code the reader raised (`suveryn_documents.reading.Unreadable`; it keeps no list of its own, #158):
  a reason the reader knows is **refused** (`document.password_protected`, `document.pages_too_many` with `pages` and `max`
  …: nothing was read, the person gives another file), and a crash nobody planned for is **internal**:
  `system.internal` with a reference, logged with the exception's type and where it was raised, never its message,
  whether it was raised in the gateway or in the isolated reader (which sends its type and place, `ReaderCrashed`).
  The English `error` stays beside it for developers: the reader's own sentence for a reason it knows, only the
  exception's type for anything else, whose message may quote the document.
- **What a reading noticed is a warning of the registry** (#152). The document was read and something should be
  checked: `document.page_coverage_low`, `document.layout_failed`, `document.instruction_like_text`,
  `document.text_recovered`, `document.text_layer_recovered`, `document.reading_order_recovered` (a line the layout put in
  another paragraph, moved back: #349), `document.header_footer_recovered`, each with its `page`; and for a Word file,
  which has no pages, `document.equation_unsupported`, `document.field_unsupported`, `document.numbers_unverified` and
  `document.symbol_unsupported` (#442), and for an Excel file `document.formulas_unverified` (#443).
  They are stored with the document and sent as `{kind, code, params}` (and `detail`, English, for developers),
  as every message is. The page says each code once for all its pages, in the code's own sentence; the card and
  the overview have shorter forms of their own, and a warning newer than the page is still said, by its kind's
  words. Only missing text (`page_coverage_low`, `layout_failed`) and text addressed to an AI put a document on
  *To check*; recovered text is said and leaves it *Ready* (#93). A document stored before this keeps its status and shows no notes until it is read again.
- **What only the page says isn't in the registry.** "This page lost track of the upload" is the page's own
  sentence (`uploadLost`), said when an upload's job is gone; the server never sends it.
- **An answer that fails says why as a message** (#153). The stream's `error` event is `{kind, code, params}`
  (and `detail`, English): `model.unavailable`, `document.unavailable`, `answer.document_not_found`,
  `answer.empty` (the model finished without a word: never an answer with nothing in it, #234), or
  `system.internal` with a reference. The page keeps the message with the turn, so a saved failure is worded again
  in the reader's language of the day it is shown. "The connection closed before the answer was complete" is the
  page's own sentence: the server never says it.
- **A run that failed stores why as a message** (#153): `failure`, `{kind, code, params}`, kept as its code and
  parameters (rule 6). By what the person can do: `model.unavailable`, `document.unavailable`,
  `system.database_unavailable` and `run.interrupted` (a part was down: try again), `run.no_document`, `run.answer_unreadable` and `run.too_many`
  (nothing could be read), `system.internal` with a reference (nobody planned for it). `run.interrupted` is only
  for a reading a restart or the sweep ended: one that fails while it starts, reads or goes on fails at once, with
  the code of the part that is down, else as `system.internal` (#259, #275).
- **One code for one situation.** The model that can't be reached is `model.unavailable` wherever it is met:
  asking, a stream, a playbook's reading, an answer given in words. It answers 503 everywhere. So is a model that
  goes while it answers, however the connection ends, and one whose answer ends before it said it had finished (no
  finish reason and no `[DONE]`): half an answer is never handed on as a whole one (#92). A model that answers
  with something that can't be read isn't down: that is an unplanned failure, `system.internal` with a reference.
  Its sentence is the one the playbook's board shows (P04) and the banner uses: "The model isn't available right now."
- **An unplanned failure is logged alike everywhere**: `suveryn_harness.messages.unplanned` gives the reference and
  where the exception was raised, for an HTTP answer, a stream, a run and a reading. The log line has the
  exception's type, never its message.
- **What an answer's checks found is a warning of the registry** (#157). The answer was given and something should
  be checked: `answer.figure_unverified` (a figure in no passage and no calculation's result), `answer.citation_mismatch`
  (a cited passage doesn't contain an item of the claim, by its marker; `written_as` and one warning per `found_in`),
  `answer.source_instruction_like` (a passage given to the model addresses an AI), and `calc.*` (a calculation that
  couldn't be made, or `calc.figure_unverified`, by its place in the answer's calculations). They travel as one list,
  `warnings`, in the stream's `done` event, a stored turn, a saved answer and a playbook run (its reading's passages
  that address an AI, stored as codes too), made in one place (`suveryn_harness.support.answer_warnings`). The page
  reads from that one list both the lines under the answer and the marks in it (`lib/answer.ts`). A citation's
  finding is worded from the registry's values by name; the figures to check are said once for the whole list, in the
  code's own sentence (as a document's pages are), and a citation's `written_as` and `found_in` choose the page's
  sentence for that case. The Word, Markdown and Excel files say the same. An answer stored before is
  read as one stored today, by the gateway (`conversations.current_answer`), until migrations carry it forward (#32).
- Still under their own names: a few lists a part keeps for itself (#158).
- The appliance's console (its installer, and its screen after installation) says the registry's codes too
  (suveryn-tracker#160; the founder's decision of 15 November 2026): the areas `network` (a network setting it
  refuses, the appliance's name among them) and `bundle` (a bundle on the stick it can't trust), named for what they are about, since the installer
  and the installed appliance meet the same situations. An installation that stops on something nobody planned for
  is `system.internal` with a reference the installer's log has. Its words stay in suveryn-appliance's
  `installer-text/<lang>.json`, the console's language files: the chat and the web setup don't word these two areas.
- **An administrator finds a reference** (#294; the decision's rule 5). Every reference handed out on an installed
  appliance is handed over as one file, `<ref>.json` in `SUVERYN_REFERENCES_DIR` (`/var/lib/suveryn/references` on
  the appliance), holding `{ref, at, part, code}` and its log line, and nothing else, mode `0640` whatever the writer's umask (#299; a file takes its
  writer's group unless the folder is setgid, so the appliance makes the folder setgid in a group the gateway is in): `at` with its time zone, `part` one of
  `messages.PARTS` (what was being done: `request`, `answer`, `document`, `playbook`, `administration`,
  `background`, and the appliance's tools' `backup`, `restore`, `setup`, `clock`, `console`), `code` a listed code
  of kind `internal`. The log line is what *Copy* on Status takes along (#300; the decision's rule 5): `version` the
  appliance's at that moment (`messages.version`, as Status shows it), `request` the request being answered as its
  method and route template (`PUT /v1/cases/{case_id}/members/{user}`, OpenTelemetry's `http.route`: never a value
  sent in it; the gateway sets `messages.REQUEST` for each request, and work a request started carries it on),
  `error` the exception's type and `where` where it was raised, as the log line has them (the reader's own, for a
  failure in the reader); never the exception's message. Before a request is routed, only its method. Each part is
  kept only with its shape (`messages.log_line`), where it is written and again where it is read, and is null
  otherwise or where it isn't known (a request's shape is its characters: that it is the route template is what
  the gateway's writer guarantees); a file from before has none and is still taken in. `messages.unplanned(exc, part)` hands it over, written whole (a temporary name renamed into
  place); the appliance's tools use the same function (#295), and `messages.hand_over` for a reference they make
  themselves. Handing over never fails what it reports: the log line still has the reference, and a folder that
  can't be written to is said once in the log. Every service and tool is given the folder (`SUVERYN_REFERENCES_DIR`);
  the tools write to it, and the gateway reads and removes in it, so the appliance gives the gateway's user the
  right to remove there (#295). The gateway takes the files into its database (`failure_references`) every minute
  and when the list is read, keeps each 30 days, and lists the newest 500 to administrators
  (`GET /v1/admin/references`, `find` for one), each with its log line. A database that is down is planned for: the files wait, and no
  reference is made for it. A file that isn't one is set aside as `.unreadable` and goes after 30 days; one a
  writer left half written (`.<ref>.json.part`) goes after an hour. Status lists them (#296; docs/design/admin.md, *Status*). The support request that sends them to
  Sūveryn Labs comes with the appliance's support (#35).

Keycloak's own pages and e-mails keep Keycloak's message files; this is for what sūveryn's server says.
