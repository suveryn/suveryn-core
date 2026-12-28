# The review workbook

What a native speaker reads before a pilot (suveryn-tracker#148, #121): every sentence of sūveryn, and Keycloak's
own words on the pages a notary meets, in one Excel workbook per language, English included. Made by
`npm run translations:export` (`scripts/translations-export.mjs`), and taken back in by `npm run translations:import`
(`scripts/translations-import.mjs`). Nothing here is part of the chat; the screens don't import it.

Out:

- `read.ts` reads every part for one language from the checkouts side by side (core, suveryn-appliance,
  suveryn-packs, the pinned Keycloak's theme jars) and stops at a part that gives nothing.
- `sources.ts` reads each place's format: the chat's and the web setup's tables with their notes, a pack's text files
  and calendar, the sign-in theme's `.properties` over Keycloak's, the console installer's and the gateway's JSON.
- `variants.ts` turns a message with a plural or a choice into one row per option either language has, each with the
  numbers it is shown for in the reviewed language, values as `[name]`.
- `workbook.ts` makes the rows, their IDs (the file and the key, as a JSON Pointer) and the sheets.
- `tabs.json` says which tab a chat entry goes to; `keycloak.json` which of Keycloak's words are on the pages;
  `words/<lang>.json` holds the workbook's own words (tabs, columns, the guide, the reviewer's record), under the
  product's copy rules.

Back in:

- `returned.ts` decides, row by row, what is taken and what is listed with why, and makes the files' new texts.
- `rebuild.ts` puts a message together again from its rows, in its place's own notation, and reads it back to check it.
- `edit.ts` replaces one sentence in a file (TypeScript, JSON, `.properties`, a pack's calendar) and leaves the rest.
- `record.ts` keeps which sentences were read, by which role and place, on what date (`docs/texts-reviewed/<lang>.json`).

How it is used, what it holds and what it leaves out: [docs/translations.md](../../../../docs/translations.md),
"A native speaker's review".
