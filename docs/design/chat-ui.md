# The chat UI

The spec for the chat UI (`packages/chat-ui`): the left column, the overview pages, the conversation
pane and everything around a question, first decided with the founder on 18 and 19 October 2026 in a
design canvas (artboards 01 to 25). *Administration* has its own spec, [admin.md](admin.md). This
file was `sidebar.md` until 28 October 2026.
The column is a collapsible rail with a flat menu, pinned items with their children underneath and
an account row at the bottom, and keeps sūveryn's brand and the UI
kit in `packages/chat-ui/src/ui/` (React Aria, Lucide, the light product theme).

This file says what the app does now; what is not built yet is named as such, and section 9 lists
it. Where an artboard and this file disagree, this file wins; say so and the canvas gets fixed.

The artboards are pictures, not code, and they are drawn in Dutch. Their HTML uses literal colour
values: build with the tokens (`tokens.css` from suveryn-brand) and the UI kit, never by copying a
hex value from an artboard. In a stylesheet, `npm test` refuses any colour but a token or a token made
see-through, any corner that isn't the brand's, a token given another value, and a token
that doesn't exist (`packages/chat-ui/stylelint.config.mjs`). An exception for one line is named beside it,
with why; those that hold everywhere (circles, avatars, corners under 5 px, a badge's own background) are in
that file. It can't see a token used for the wrong thing, a font, nor a colour in a component.

Interface text is quoted here in English, as `en.ts` has it or as proposed; the strings themselves
are in `src/i18n/` (*Strings*, below).

## 1. Colour and copy rules

These apply to every screen below.

- **Orange means action, nothing else**: *New*, send, primary buttons (one per view), and text
  actions in `accent-ink` (links, "Check now", "Remove", "Copy", "Undo", "try again"). Quiet
  controls stay ink: secondary outline buttons, icon buttons, row menus, switches.
- **Teal means a system status, nothing else** (suveryn-brand guidelines, "What each colour
  means", tokens v3.4): what the system vouches for or is doing. The assistant mark,
  citation markers and the cited passage, "Covered", "Working", "Enough", "Ready", "Confirmed",
  "Reachable", "Signature checked", "Loaded", "Backed up", a passed key test, done steps, and
  progress bars and spinners of system work; plus `focus` and `case-surface`. A check icon on its
  own always means such a status, so it is never used as a bullet (use numbers) or on an attribute
  ("Administrator: Yes", "Account: On" are plain text).
- **A person's choice has its own marks, in ink** (suveryn-tracker#290): a choice of several is a
  box with a tick inside (`Checkbox`, the document picker); a choice of one shows an ink dot on the
  chosen option (`Select`, the combobox, a menu with a selection: `Chosen`) or is a radio button.
  Never a check on its own.
- **Everything else is ink on neutral surfaces**:
  - avatars: ink initials on `surface-alt`, with a finer `line` border of `max(1.5px, 5%)` of the
    side;
  - overlay icons on an avatar (the administrator's shield, the manager's folder, the owner's speech
    bubble): ink, as suveryn-brand's *Overlay icons* sets out (tokens v3.5);
  - active filters: `surface-alt` with a darker border;
  - chips: the composer's playbook chip and model chip are ink text on `surface-alt`, never teal or
    orange, whatever they lead to; inside the playbook menu only "Covered" is teal (a status); a
    running playbook's own chip is teal while it runs (a system status) and ink when paused;
  - the `brain` icon and the pins;
  - the current conversation's dot.
- **Violet is the second brand colour, for two things only**: a strictly confidential case
  (`confidential`: its band, and its exports' watermark, light; section 11) and the first chart series.
- **Charts use their own four colours**, always in this order, and nothing else does: chart-1 violet
  `oklch(0.52 0.16 300)`, chart-2 ochre `oklch(0.76 0.14 82)`, chart-3 sky blue
  `oklch(0.62 0.12 230)`, chart-4 moss green `oklch(0.62 0.13 150)`; dark theme 0.58, 0.66, 0.64,
  0.63 at the same hues. Validated for colour-blind separation in both themes. Ochre on white is
  only 2.2:1, so every chart has a legend and *Show table*. A fifth series becomes "Other".
- **Tables** (tokens v3.6), one in an answer too: the header and a footer on `band`, the header's text
  dimmed, rows on the page colour without stripes, a hovered row `row-hover` (a cool blue-grey). A
  selected row has an ink bar on its left.
  A row is never teal and never warm: its only teal is keyboard focus. A footer holds only what
  belongs to the whole table: the totals under Administration › Usage's per-user table, "Kept 180
  days." under the sign-in log with *Show all*, a link in ink (it takes you somewhere, it doesn't
  act). A table with nothing that belongs to the whole of it has no footer.
- **Depth is the brand's three levels, and nothing between them** (suveryn-brand, "Depth", tokens v3.8):
  `shadow-raised` with a `line-raised` border for the composer, a playbook's cards that ask for an answer
  and the page that says sūveryn didn't load (without the border, board L01); `shadow-overlay` for menus,
  pop-ups, choice lists and a chart's tip; `shadow-dialog` for dialogs, sheets and drawers, which have no
  line around them (boards D01, G14, G15). Everything else is flat, a message too. The composer keeps its
  shadow under the focus ring. A shadow written out in a stylesheet fails a test (`styles/depth.test.ts`).
- **High-contrast colours** (Windows) draw no shadow and one background, so what has no line of its own, a
  person's message and a dialog, has a transparent border: there it gets a colour, and the edge shows.
- **Focus looks the same on every control**: the field's, a 1 px `focus` border with a 3 px glow
  against it, no gap (`--focus-ring` in `ui.css`; a control with its own border turns that border
  teal). A row draws it inside. On an orange or teal fill (the main action, send, a citation
  marker, a running playbook's chip) and on `surface-alt` chips, a 2 px gap in `bg` comes first
  (`--focus-ring-gap`), so the teal never touches orange or teal and the lighter line of tokens
  v3.7 keeps its 3:1.
- **A thing is said once.** On one screen, what a line says in full is not also a short word on the chip, the
  button or the label beside it: one place says it, and an icon may tie the two. Where two texts overlap in part,
  the second says only what is new. A dialog's title and its button share their verb (§12), and a summary at the
  top of a page (*Needs attention*) may repeat a row further down.
- **Tooltips name, they don't tell.** A tooltip only names an icon-only control (it may add the control's keyboard
  shortcut) or shows text that was cut off. It never carries something a person needs: touch has no hover, so what
  matters is on the screen as text. A control's tooltip is the control's own label, the same words a screen reader
  says, so each is written and translated once. The kit's buttons draw it (`ui/tooltip.tsx`, React Aria's): on
  hover and on keyboard focus; it stays while the pointer is on it (unless it covers a control with a tooltip of its own, as a row in a list:
  that one then takes its place) but never takes a click, and Escape closes it
  and still does what it does on the screen; ink reversed in the caption style. Text that is cut off isn't a
  control and keeps the browser's `title`.
- **As few colours as possible.** Each colour does only what the brand guidelines' table says
  (suveryn-brand, "What each colour means", tokens v3.6); a new use fits that table or the table
  changes first. There is no danger colour (section 12).
- **Navigation is never orange**: the active tab is underlined in ink, the active item of a side
  menu has an ink bar on its left and bold text.
- **One notice box everywhere**: `surface-alt` (light) or `surface` (dark, one step lighter than
  the page and a dialog) with a `line` border, `radius-notice` (8 px, for notices only), an icon on the left.
  The icon and the colour of the text carry the meaning (teal for a system status, ink otherwise),
  never the box: no white variant, no heavier border for errors.
- **Warnings and errors are ink with their own icon** (triangle, cross, circle-alert). The brand has
  no red and no yellow. They never block, unless the action is impossible.
- **Copy** follows the brand voice (suveryn-brand, "Tone of voice", "Wording and spelling") and
  reuses the strings already in `i18n/*.ts` as they are.
  - Copy is sober and exact. It says what happens, with no "we", no exclamation marks and no hype:
    "Trying again in 10 seconds.", not "We're trying to reconnect".
  - **Short.** One sentence where one will do, and often none. Say the outcome, not the mechanism.
    Don't repeat what the title or the button already says. A hint only when the field isn't clear
    on its own. Explain a consequence only when it is irreversible or surprising. Dialog bodies are
    one or two short sentences; status details a few words ("3 waiting", not "3 documents are
    waiting to be read").
  - Roles follow cases.md: **administrator** is the office's system role, and **manager** is a
    case's manager. *Administration* is the name of the menu item.
  - Case access: "Whole office", "Members only".
  - The tagline stays in English in every language, the sign-in screens included: a brand line, not
    a translation gap.
  - Every answer, also one without documents, addresses the person formally (u, uw; vous).

## 2. The left column

**Top strip.** The lockup (30 px mark, 22 px wordmark) with two `IconButton`s on the right:

- Search: one search across conversations, cases and documents, shown in the main area.
- Collapse.

**Collapsed rail.** The rail is 60 px wide, and the collapsed state is remembered per browser
(`.sidebar[data-collapsed]`). From top to bottom:

1. The mark, which also expands the column.
2. Search.
3. *New*.
4. One icon per navigation row.
5. The avatar.

Every icon-only button has an `aria-label`, which is also its tooltip.

***New*** is one orange button with a downward chevron. It opens a `Menu` with two items (three in an open case):

- In an open case, for its contributors, first: *New conversation in case 123*, "Answers from its
  documents".
- *New chat*: personal, outside a case. When a case is open, the item says so.
- *New case*.

**Navigation rows**: *Conversations*, *Cases* (with the count) and *Documents*, in that order
everywhere, the rail included.

- A click opens the overview in the main area (section 4).
- They have no icon on the right and do not expand in the column.

**Chevrons open something.** A chevron appears only on a row that expands in place: a pinned case.

- It sits on the left, before the case icon. It points right when closed and down when open: a 90°
  rotation over 150 ms, none under `prefers-reduced-motion`. The row carries `aria-expanded`.
- The case icon also shows the state: `folder` when closed, `folder-open` when open, `lock` for a
  closed case.
- A downward chevron on a button (*New*, the model chip) means a menu, not a panel.

***Pinned*** lists pinned cases first, then pinned personal conversations.

- A pinned case shows its reference in bold and its name dim. Opened, it lists the person's own
  conversations in the case (and, for the open case, those shared with it) on a hairline aligned
  with the case icon. The current conversation has an ink dot.
- A pinned personal conversation has a conversation icon and no chevron, aligned with the case
  icons.
- Every pinned row has a three-dot actions button. It shows on hover and keyboard focus, and always
  on touch (`@media (hover: none)`).

***Recent*** is the only list of conversations in the column: newest first, across cases and the
personal space.

- The case reference is the row's meta.
- The icon says who sees the conversation: `message-square` for only me, `users` for shared with the
  case.
- It shows the eight newest, and never repeats a conversation that is visible under *Pinned*.

**The open conversation's case unfolds in the column** (G02): under *Pinned* when it is pinned, at
the top of *Recent* when it isn't, with its conversations under it (the open one in bold with the
dot, a colleague's shared one with their first name); they aren't repeated under *Recent*. Its menu
offers *Pin* when it isn't pinned.

**Full-width pages fold the column** (G06 to G08, the B boards): Conversations, Cases, Documents and
Administration show the column as the rail. It comes from the view, not from the person's choice
(`suveryn.sidebar` keeps what they set); opening the column there opens it on that page only.

**Account row** at the bottom: the `Avatar` at 32 px (with the administrator's badge when
applicable), the name and chevrons. It opens a `Menu`:

1. A header: the avatar (a button that opens the picture dialog), the name, "· Administrator" when
   applicable, and the username.
2. *My usage*, with the person's own tokens today as meta: personal, never the group's.
3. *Settings*: picture, password, and the default thinking mode.
4. *Language*: the `LanguagePicker`.
5. *Administration* (meta "office · appliance") and *Playbooks* (meta "{n} active"), under
   "Administrators only" and shown to administrators only.
6. *Sign out*, with the fine print "Documents and answers stay on this server".

**Avatar badges.** Overlay icons, by suveryn-brand's rule (guidelines, *Overlay icons*, tokens v3.5;
`IconBadge` and `.ui-badge`): one size per host from the `badge` tokens, 40 % outside the bottom-right
corner, the icon filling its box with no disc, ring or fill, in ink for a role; on a photo, a 1 px outline
in the surface colour. Board 55 of the design canvas shows them at every size:

- `shield` for an administrator;
- `folder` for a case's manager;
- `message-square` for the owner of a conversation shared with a case.

A person shows one badge at a time: the one that matters where the avatar appears.

**Narrow screens** (below 768 px, artboard 15):

- The column becomes a 320 px drawer over a scrim. It opens from a menu button in a 56 px top bar
  that names the case and the conversation. The drawer is a modal (focus inside, Escape or the scrim
  closes it, the focus returns to the menu button) and closes once something is chosen.
- Every target is 44 px.
- The composer is one row, with the same corners and shadow as on a wide screen. Document, playbook and model move behind a single "+" button.

**The start screen**: "Welcome, *first name*" over the question box; *Work in a case* lists the open
cases the person is a member of, and *New case*.

**First use** (artboard 12), with no conversations and no cases:

- There is no *Pinned* or *Recent* section. One line takes their place: "Your recent chats and what
  you pin appear here."
- *Cases* shows 0.
- The main area offers the two ways in as two cards: a question, or a case (*New case* as a
  secondary button), with a lock and "Personal conversation".

## 3. Pinning

- **Who pins**: each person pins for themselves.
  - Storage and API: `case_pins (case_id, user, pinned_at)` and
    `PUT /v1/cases/{id}/pin {pinned}`.
  - It is a personal choice, so it is not written to the case's access log.
  - `GET /v1/cases` and `GET /v1/cases/{id}` carry `pinned` for the caller.
- **What can be pinned**: cases, and personal conversations.
  - A conversation in a case has no pin of its own; it follows its case.
  - In that conversation's menu, *Pin* is disabled with the reason "Pin the case instead".
  - In the overview, its pin cell is empty.
- **Where**: the pin column in the Cases and Conversations overviews, and the three-dot menus
  (*Pin* / *Unpin*).
- **How it looks**:
  - Pinned: a filled pin in ink, always visible.
  - Not pinned: an outline pin at low contrast. It comes up on row hover and keyboard focus, and is
    always shown at `text-dim` on touch.
  - `aria-pressed`, with the labels "Pin …" / "Unpin …". No colour.
- **Five conversations is a hint, not a limit.** Pinning a sixth works, and shows once in this
  browser, under the list: "Five pinned. A case keeps them together."

## 4. Overview pages (artboards 06 to 08)

**Shared build**:

- A title, a line under it with the counts ("12 open, 3 closed"), and the primary action (*Upload*,
  *New case*, *New chat*). The foot gives the number of rows only when a search or a filter narrowed the list.
- A `SearchField`.
- Filter chips as `Select`s. An active filter is `surface-alt` with a darker border and a clear ×.
- The sort: one `Select` per page.
- One React Aria `Table` for the three, 25 rows per page. Not virtualised: at 25 rows there is
  nothing to gain (`ui/table.tsx`). Arrow keys move between rows and cells, Enter opens the row, and
  a cell's own buttons are reached with the arrow keys. On a phone the table scrolls inside its box.
- A three-dot `MenuTrigger` per row. An action the person has no right to is shown disabled, never
  hidden. Row actions are always shown on a touch screen (`hover: none`).
- The overviews read their lists again whenever one is opened.

**Cases**:

| Column | Content |
|---|---|
| Pin | The pin toggle (section 3) |
| Reference and name | A link that opens the case |
| Type | |
| Status | *Open*; *Open · n documents to check*; closed with its deletion date, or *kept until deleted*. Beside it, the *Strictly confidential* label (section 11) and a live playbook run's chip (section 5) |
| Members | Stacked avatars, the manager with the folder badge. "Members only" appears only when access is restricted and there is more than one member |
| Counts | Documents and conversations, as many as the person may see |
| Last activity | With who; cut at 200 px, the full text in a tooltip |

An administrator who isn't a member sees that a case exists, not its members. Row menu: *Open*,
*Pin* or *Unpin*, *Settings and members* (with the member count), *Access log*, *Close case*.

**Conversations**:

| Column | Content |
|---|---|
| Pin | The pin toggle (section 3) |
| Title | With the who-sees-it icon |
| Case | The reference, or "Personal"; cut at 200 px, without a tooltip |
| From | With the owner badge when the conversation is shared; a colleague's own initials when the member list doesn't name them, never the viewer's |
| Visibility | "Only you", "Shared with the case", or "· read-only" for a colleague's |
| Messages | |
| Last activity | |

- The overview is unfiltered when opened from the column, and filtered on a case when reached from
  a count or from the case itself.
- A colleague's conversation appears only when it is shared with the case.
- Row menu: *Pin* or *Unpin*, *Rename*, *Move to a case*, *Delete*; the row itself opens the conversation (artboards 05 to 08). For a conversation in a case *Pin* (section 3) and *Move* are disabled; for a colleague's shared one, all are.

**Documents**:

| Column | Content |
|---|---|
| Name | |
| Case | Truncated at 200 px, the full name in a tooltip, so the row actions stay visible at 1440 px |
| Origin | Section 6 |
| Status | The case's closure first, then *Not a source* for sūveryn's own output (*Confirmed* for a confirmed playbook result), then *To check* with the pages (text may be missing, or text addressed to an AI), or *Ready*; recovered text alone leaves a document *Ready*, with its note under *Reading notes*. A file still being read is *Being read*; one that couldn't be read, *Failed* |
| Pages | |
| Added | Date and who; cut at 200 px, the full text in a tooltip |

A legend under the table explains *Source* and *Made*. Row menu: *Use in this conversation*,
*Download as Word* (a saved answer), *Use as a source anyway* (an upload waiting for a choice) and
*Delete*, which follows the server's rule (`lib/overviews.ts`).

**Data**:

- `GET /v1/conversations?all=true`: the caller's own conversations across their space and every
  case they may read, plus the conversations shared with a case they can read.
- `GET /v1/documents/all`: every document they may see, each with its `case_id`.
- Expired conversations are left out of every list at once and deleted by the hourly sweep, not on
  each request.

## 5. The conversation pane

**Personal or in a case.**

A personal conversation has a white pane and, on a wide screen, a title bar: its title and a chevron that opens the
same menu as its row in the column (G03, G05). A lock and "Personal conversation" sit under the
composer (artboard 12).

A conversation in a case has:

- a case header: folder icon, reference in Space Grotesk, name and type, the conversation, the
  members (the manager first; the button opens *Settings and members*), the document count (it opens Documents
  filtered on the case) and the case's menu. The members are read when it opens and after *Settings and members*
  closes; the case's documents are read again every 30 seconds while the page is visible;
- `case-surface` on the pane and the header. Its messages look as they do outside a case (the brand's *One look for
  every message*): a person's in a `surface-alt` bubble without a border, 16 px all round, sūveryn's without a bubble;
- the composer placeholder "Ask about case 123…";
- under the composer: "Answers in this case use only the documents of case 123."

**Renaming, moving, sharing.**

- `PATCH /v1/conversations/{id}` renames (the owner only); the title stays as the conversation goes on. `PUT /v1/conversations/{id}/pin` pins a personal conversation (409 for one in a case: it follows its case). `POST /v1/conversations/{id}/move` moves a personal conversation into an open case the owner contributes to or manages (403 for a reader or a closed case, 409 if already in one); it arrives unshared and unpinned, and the access log says `conversation_moved_in`. Its documents stay in the personal space, so its next questions read the case's documents, as the dialog says. Moving the open conversation takes the person to the case.
- A colleague's shared conversation opened from anywhere is read-only. Where the person can't ask at all (a shared conversation, a closed case, a reader, an administrator outside the case) the question box is read-only and has no placeholder. While the server is unreachable it stays editable.

**The composer**:

- the document button (paperclip);
- in a case, the playbook chip;
- the model chip;
- send.

It has no case chip: the header, the placeholder and the line under the box name the case.

The playbook chip opens a menu of the playbooks that fit the case type
(`GET /v1/cases/{id}/playbooks`). In a case the chip is always there for its members, once that list is read
(suveryn-tracker#228; an administrator outside the case doesn't get it): when no playbook fits, or the
administrator switched off those that do, the menu says one line, "There is no playbook for cases of the type
{type}.", as text, not an item (the menu's description), and for the case's manager one item under a divider,
*Change the case type*, which opens *Settings and members* at its type. The narrow composer's "+" sheet shows
the same under its *Playbook* heading (board 80). Each item shows the name, one line, the version, and its coverage
from `covered()`: "Covered" (teal) or "Not covered" (ink triangle, never blocking). Under the playbooks, a
divider and **Document language** (board 82, suveryn-tracker#288): the case's setting as its meta, and a submenu
with Automatic and the three languages, the chosen one with the dot and the case's own marked "The case's
setting". The option says "Automatic (from the documents)", as the case's settings do; the row's meta keeps
the short "Automatic" (suveryn-tracker#310). A choice is for the next run only: it shows on the row, goes with the start (`document_language`:
Automatic as `auto`, the documents' language whatever the case's), and the row goes back to the case's setting after
a start or in another case. Not in the menu of a case no playbook fits. The run's summary card says, dimmed,
"Written in {language}" after *Word (.docx)*. Choosing a playbook starts
it as a new conversation in the case (board 53), or opens the conversation of a run of it still open: a playbook is a conversation, listed with the route
icon in the column, in *Recent* and in the Conversations overview, opened in the conversation's place
with the facts in a panel beside it ([playbooks.md](playbooks.md), "The chat UI"; boards 52 to 54).
While it is live, its composer carries the run's chip instead: teal with the playbook's title (a
system status), ink "Deed intake · paused" when paused, with pause, cancel and stop in its menu. The case overview's status
column shows a live run with who it waits for ("Deed intake · waiting for Mieke", `GET /v1/playbooks/runs/active`; *Who a run waits for*, below).
Every conversation's turns are rows in the `turns` table; a playbook's are written by the server.

**A playbook in the conversation.**

- **Counting** (P01): a list is one fact, found when it has an entry: "12 van 13" in the message, the breadcrumb and the panel's link; the gateway's own turns count the same way.
- **The checkpoint message** (P01) holds only what needs the person: under *Kijk na* and *Ontbreekt* the facts missing or to check (a list without entries is one; a list with entries, or a field an entry lacks, isn't); of the checks, only those that fail. The checks that hold or are still open are listed in the panel.
- **A date worked out** (P01, P03): the card shows the date, the passage around the term (the term in ink, the rest dimmed) and "Berekend: 12 oktober 2026 plus vier maanden."; the panel says "Berekend. Kijk na."; the source panel "De datum zelf staat niet in de passage." (docs/design/playbooks.md, "A date written as a term").
- **A fact's source** (P02) opens the conversation's own source panel: file and page, "1 van 1" with its arrows, the passage with the cited words marked, what the check found, *Document openen op p. 4* and *Passage kopiëren*. The run's own source view is gone; from the panel's list, closing goes back to the list.
- **A list in the panel** (P03) is one block: its entries on one line ("Jan Van Damme en Els Peeters"), its source, each entry's other fields under it, dimmed, and *Toevoegen* at its end for a contributor while the run waits.
- **A document given earlier** (P01, board 86; suveryn-tracker#333): under a request, one secondary button per document the run was given at its other requests, at most three, "Eigendomstitel_1998.pdf gebruiken", before *De documenten in het dossier gebruiken* and *Er is er geen*, in one row that wraps, 8 px apart (suveryn-tracker#364); a request answered with nothing says so in a line and keeps the buttons. A tap that fails is said under the buttons.
- **Typing while sūveryn reads** (P04, 3): the field stays open ("U kunt al verder typen…"); what is sent is held in the page and goes as the person's turn when the playbook next waits. A reload before then loses it.
- **The thread in the reader's language** (suveryn-tracker#126, the handbook's decision of 12 November 2026): the playbook's lines, its questions and a person's button answers are stored as their meaning and worded here (`lib/runTurns.ts`), so two colleagues in one case each read the run in their own language; the run's title in the column and the overviews too (`listedTitle`, from the conversation's `titles`).
- **Who a run waits for** (P04, 7): the chip in the lists reads "Akte-intake · wacht op Mieke", "· wacht op u" for the person who started it, "· wacht op een lid" at the checkpoint; the same words beside the run under its case in the column (P01), in bold.
- **The last run in the playbook menu** (P04, 9): under each playbook, "Laatst: vandaag, klaar · start een nieuw gesprek" from the case's runs (`GET /v1/cases/{id}/playbooks/runs`); for a run still open, "Loopt: wacht op Mieke · opent dat gesprek". Never run in this case: no line.

**Model and thinking mode.** The model chip opens one small dialog:

- **Models**: each with one line on what it is for, as radio buttons: the current one has the dot.
- **Thinking**: a segmented `RadioGroup` with *Fast* (answers at once) or *Thorough* (thinks first,
  slower).
  - The choice applies to the conversation. The default lives under *Settings*, kept in this browser.
  - With a model that cannot think, *Thorough* is disabled and gives the reason. Whether a model can
    think is in `models/manifest.json` (`ModelInfo.thinks`); the name shown is the manifest's too.
- The chip shows the model and, when thinking is on, the ink `brain` icon and "· Thorough".
- The presets switch thinking off by default, and a request turns it on for itself
  (`suveryn_harness/thinking.py`).
- `ChatRequest.thinking`: for a model that can think (`ModelInfo.thinks`, from `models/manifest.json`), the request sends llama-server `chat_template_kwargs` with the model's own switch (the manifest's `thinking.switch`), and *Thorough* gets room for its thinking on top of the answer's own (the budget below, and a little for the server's sentence). The reasoning comes back apart from the answer (`reasoning_content`) or between `<think>` tags, taken out even when split over chunks. The stream sends a `thinking` status, `thinking` events, then the answer; `done` carries `reasoning` and `thought_seconds`. The reasoning is never in the answer, its checks, *Copy* or the downloads, and never goes back to the model.
- At 4,096 tokens (`THINKING_TOKENS`, sent with each Thorough request as `reasoning_budget_tokens`) llama-server ends the thinking with a sentence of its own (`--reasoning-budget-message` in `models/manifest.json`), and the model answers from what it thought (suveryn-tracker#320): the answer is a normal one, with its reasoning. Only a server that doesn't hold that budget, or an answer that comes back empty, falls back: the question is asked again without thinking, and the answer says "Thorough thought for too long without an answer, so this one was written without thinking. Ask more narrowly to have it thought through." (`done.thinking_cut`).
- The dialog is `ChipDialog`: the models when there are several, and *Fast* / *Thorough* (`Segmented`). On a narrow screen the "+" menu has a *Thinking* submenu.
- Each answer records the choice, and a reopened conversation goes on with it. In *Thorough* only, a collapsed "Thought for 14 s" above the answer opens the reasoning, with "How the model reasoned. Not checked; the answer is."

**Working** (artboard 10).

`WaitingDots` in Messages.tsx: Three outlined squircles (the mark's shape) in `text-dim`
bounce in turn; they stand still under `prefers-reduced-motion`.

- Before the first word, one status line with the squircles. Each step replaces the last: `sending`,
  `statusSearching`, `statusReadingBest` / `statusReadingAll`, `statusLoading`, `statusWriting`.
- Once text arrives, the line goes and the squircles trail the text.
- No step list, no caret.
- `aria-live="polite"`, `aria-busy`.

*Stop* (Esc) takes the send button's place, and the input stays usable for the next question.

**Kept by the server** (suveryn-tracker#251). A question goes to `POST /v1/conversations/{id}/questions` with the answer
it follows; the server stores the question and the answer as it is written, however it ends, and the model reads what
the server stored. The screen saves nothing itself: the answer's stream says the numbers the server gave the question
and, once stored, the answer (event `stored`), which the next question, *Regenerate* and *Save to case* name; a
refused question gets none, and *Regenerate* on it asks it anew. The server keeps a conversation as a tree (each turn
names the one it follows), as ChatGPT and Claude do. With the conversation store down nothing is asked: the question
box says conversations can't be saved right now, as the sidebar does, until it is back. After a document is deleted,
the open conversation is read again from the server, which took the document's passages and name out of every turn
(one clean-up, the server's); while an answer is written, once it ends. If it can't be read, a new conversation starts
and the page says why: it is never shown with the passages.

**An answer's versions** (board 81). *Regenerate*, last in every finished, stopped or failed answer's actions, asks
the same question again; the new answer is shown at once and the earlier one is kept, with what followed it. An answer
with more than one version starts its actions with ‹ *n / total* › and a thin divider: the arrows are disabled at the
ends, and every answer's arrows while one is written, since a switch would change the branch it is written in (the
one being written shows its arrows alone, its other actions hidden), and the group is named
"Answer *n* of *total*". After a switch the page says the new number (politely) and the focus stays on the arrow, or
goes to the other one when the arrow pressed is disabled at its end. Switching changes everything
below that answer to that version's branch, nothing above it; the next question follows the answer shown. A reopened
conversation shows the newest answer of each question. A reader switches, but has no *Regenerate* and no *Save*.
Narrow (below 768 px), the arrows, *Copy*, *Save* and *Regenerate* are 44 px icons, each named and with a tooltip
(*Word* keeps its label), and the row wraps. The
page keeps one list of every turn it knows, each naming the turn it follows, and the last turn shown, as ChatGPT's
client keeps its tree; the branch on screen is worked out from these (`lib/versions.ts`).

**Stopping, failing and asking again.**

- A stopped answer keeps what was written, with "Stopped. Incomplete and not checked." Its markers still open their passages, because a grounded answer's passages are sent before its first word (SSE `sources`). Checks run only on a finished answer, and Word export is offered for finished answers only. A stopped answer is saved, but not sent to the model as history.
- Stopping stops the model: the gateway watches the connection from the start and closes its own to llama-server when it closes. Tokens used until then are still recorded. Esc stops wherever the focus is, except in an open menu or dialog, which it closes first; the focus then goes to the question box.
- A cut-off answer (the connection dropped, or the stream ended without its last event) keeps what arrived, unchecked, with "Answer interrupted: the connection dropped." under its last word. Any other failure shows nothing of the attempt. Both offer *Regenerate*: the same question, with the same documents, as a new version (a question the server refused, never stored, is asked anew).
- An answer that stops at its length limit says so; a cut-off answer says it is incomplete. The server logs such a stop by counts only.
- When the database or the sign-in service is down, the gateway's 503s carry a code (`system.database_unavailable`, `auth.unavailable`; [messages.md](messages.md)) so every message can say which part is down. The sign-in page says the database can't be reached, what to do if it stays so, and offers *Try again*. A sign-in service that answers with a server error doesn't sign people out; their session waits. Deleting a document while the saved conversations can't be read is refused in the app with a sentence, and on the server.
- The question being typed is kept for the browser tab (`lib/draft.ts`, sessionStorage) until it is sent, emptied or the person signs out, so it survives signing in again after a restart.
- A grounded answer that cites none of its passages is logged by counts only (passages, whole or selected, earlier answers and their markers, answer length, thinking), to study the cause without document text (suveryn-tracker#54).

**Citations and the source panel** (artboard 11).

Citation markers are `teal-ink` on a teal wash. The active one is filled teal with ink text, never
white.

**One rule for sources, in every conversation** (handover of 31 October 2026, boards 1 and 2). In the
text, the marker after the sentence it supports. Under the text, the sources line: "Sources:" and one
item per source, the same marker with the file and page, one link in ink, underlined
("1 Compromis_DeSmet.pdf, p.4 · 2 Compromis_DeSmet.pdf, p.9"; `SourceRef` in `src/ui/`). Pressing the
marker in the text or the item in the line opens the source panel on that source; the open one's marker
is filled in both places, and its link carries `aria-current`. Its name is "Source 1: Compromis_DeSmet.pdf,
page 4". A playbook's card and the facts list show a fact's source with the same `SourceRef`.

Clicking a citation opens a 440 px panel on the right. The panel holds:

- the source number, the file, the page and the case;
- previous and next, between the answer's sources;
- the passage, with the cited span in a teal wash and the text around it dimmed;
- the check's verdict, in words;
- *Open document at p. 3* and *Copy passage*.
- The source panel replaces a card under the answer. It is not modal; the focus moves into it when a citation opens it and back when it closes; Esc closes it from inside it. Below 768 px it is a modal drawer from the right. *Open document at p. 3* opens the file as uploaded in a new tab, a PDF at the cited page (`#page=3`); a Word or Markdown file has no page, and a deck (its slide numbered as a page) is downloaded, not opened at a page, so both read *Open document*. It sits next to *Copy passage* and replaces the passage's download (board G11, 6 November 2026). A playbook fact's passage whose document was deleted since offers the passage's download instead.
- The verdict in words: for a marker, whether its sentence's names, dates and figures are in the passage; for an item of the sources line, whether everything the answer takes from that source is; "not checked" for a stopped answer.
- Above a sourced answer a quiet line names the documents it rests on ("Based on akte-verkoop.pdf"): when it draws on several and nothing was chosen, where it is the one cue that shows an answer mixing documents; or when documents were chosen and it rests on fewer of them (§10). Resting on exactly the chosen ones, the line under the question has named them.
- **The passage in its context** (G11, P02): with each citation the server sends `context`, the passage with up to two sentences (400 characters) of the chunks before and after it on the same page, and where the passage starts and ends in it (`suveryn_rag.pipeline.passage_context`). The source panel dims that text around the passage; without it (a short page, a scan with no text around it, a spreadsheet's cells) it shows the passage alone. The page never asks for a document's text. A playbook's fact keeps its passages' context too. Deleting a document takes the context out of saved conversations with the passage (`conversations.redact`).

**Attachments** (artboard 13) are cards inside the question box (above it on a narrow screen), one shape for every state, with × at the
top right to remove:

| State | Card |
|---|---|
| Reading | A `text-dim` progress bar, the reading's stage (below), cancel |
| Ready | A check, the page count |
| Usable with a warning | An ink triangle, the pages to check: pages where text may be missing, or text addressed to an AI |
| Text recovered | Under either of the two above, a dimmed line naming the pages whose text was recovered without its layout. A note, never a warning: nothing is missing, and nearly every real PDF has some (suveryn-tracker#93) |
| Failed | An ink cross, "Couldn't be read." and the reason in words where there is one, one button *Another file* (aria-label "Choose another file instead of …") and the quiet delete link |
| Not added | Refused on arrival (a kind of file sūveryn doesn't read, or too large) or left out of a .zip or an email. A full reading queue and the upload rate limit are not refusals: the card waits and the upload is sent again (`lib/turns.ts`). For the rest: "Not added." and the reason, never "Couldn't be read", since nothing went wrong reading it. A .zip's card becomes a card per document in it, and one per file left out ("akte.pdf from Dataroom.zip wasn't added. This file is empty.": why is a code of the registry), and the same *Another file* button |
| sūveryn's own output | Section 6 |

- In the person's turn, attachments are chips: an icon and the file's name. A file that needs a check has its reason in a line under the chips, one per file, the file's name and then the words its card had in the question box (what the reading noticed, else which pages may not have been read well); the chip carries no word for it (board 85). A stored question keeps a sent file's id only, so a reopened or shared conversation takes the line from the document's own reading notes, as the page knows the document (`UserMessage`'s `documentOf`; suveryn-tracker#314): worded when it is shown, in the reader's language, for a case's reader too. Looked at and not chosen: storing the check with the question, which is a second copy of what the document knows and works only for questions sent from then on. A question sent from the page open keeps its files as their cards were until the conversation is read again. The line says how the document reads now: a file uploaded again while on *To check* is read again under the same id, so a reopened conversation shows that reading, also for an older question (the founder's choice, 6 December 2026: re-uploading is how a bad reading is fixed, and an answer's sources open the document as it is now). A file deleted since shows as deleted, with no line. A person's turn in a playbook's conversation draws its files from the same piece (`SentFiles`; suveryn-tracker#329), with one difference: a run keeps what it read ([playbooks.md](playbooks.md)), so a file deleted since keeps its name there, with no line. A file that couldn't be read is never sent; it stays in the question box, which says why.
- Every question box handles and draws its files with one piece: `useBoxFiles` (upload, reading, *Another file*, delete, use as a source, a .zip's cards) and `UploadCards`, a conversation's and a playbook's alike; a sent turn's files are `SentFiles`. Files are drawn in `Chips.tsx` only, and a test fails when a screen draws them itself (`FilesDrawnOnce.test.ts`; suveryn-tracker#330, after the playbook's box had drifted into its own copy).
- A card shows the reading's progress: "Recognising text · page 4 of 12" while scanned pages are recognised (the reader reports pages through an OCRmyPDF plugin, `ocr_progress.py`), then "Reading the layout of 12 pages" with a moving bar (Docling reports no pages), then "Storing". Its × cancels: an upload on its way stops in the browser; one waiting is never read; one being read stops at once (the reader is killed); one already being stored finishes. Cancelling is in the access log.
- The × on a card only takes the file out of the question; it never deletes (decision of 9 November 2026, board G13). Deleting is a quiet worded link under the card's button ("Uit dossier verwijderen" in a case), with a confirmation, on the card sūveryn noticed as its own answer and on the card that couldn't be read (look review of 9 November). A card that needs checking says why ("check p. 2 (hard to read)"), and a noticed answer names the case and the day it came from.
- A failed card says the reason from the job's `failure`, a code of the registry's `document` area (`document.password_protected`, `document.damaged`, `document.pages_too_many`, `document.too_large`, `document.no_text`, `document.unsupported`, `document.reading_too_slow`, `document.unreadable`; [messages.md](messages.md)), in the interface's language (`failureText`); the English sentence stays for the API and the log. `document.unreadable` has no words for its reason, so after "Couldn't be read." the card says nothing more (`SAYS_ONLY_NOT_READ`, suveryn-tracker#322). *Another file* replaces the card, and choosing the same file again goes through it too.

Asking is allowed while a document is still being read. The line beside send says it counts once it
is ready.

**Server unreachable** (artboard 09):

- A bar at the top: `surface-alt`, ink, a `wifi-off` icon. It says "Can't reach the sūveryn server.",
  that nothing is lost, "Trying again in 10 seconds.", and offers *Try now*.
- The composer keeps the typed text. Send is disabled (grey, not orange), with the reason beside it.
- The server-unreachable bar shows after a health check found nothing, not while the first one runs; it counts down to the next check (every 10 seconds) and *Try now* checks at once. Its title is announced once, the countdown isn't.
- A request that can't reach the gateway, or an answer whose connection breaks, says so in the interface's language
  ("Can't reach the sūveryn server.", "The connection closed before the answer was complete."), wherever the reason
  is shown: never the browser's own English ("Failed to fetch"). `lib/gateway.ts`, `reach` and `Unreachable`.

## 6. Saving answers, and where a document comes from

**Under every finished answer** (artboards 02 and 16), after the sources line (a list of `SourceRef` links, §5), a quiet ink `Toolbar`
("Answer actions") holds:

- *Copy*;
- *Word* (`lib/office.ts`, `OfficeButton` in Messages.tsx), with the question, date,
  model, warnings and sources;
- *Save to case*, in a case only.

A table in an answer has its own *Excel* button in its footer (`tableToExcel`). It writes the
source per row; amounts become numbers, and anything ambiguous stays text.

**Other formats.** *Word* and *Excel* are split buttons.

- The word downloads the default format.
- The chevron opens a `Menu`: *Word (.docx)* or *Markdown (.md)* for an answer, *Excel (.xlsx)* or
  *CSV (.csv)* for a table.
- Every format has the same content, apart from the export mark (below).
- The code: `answerToMarkdown` and `tableToCsv` in `lib/textfiles.ts`, next to `lib/office.ts` and
  built on the same `AnswerExport` and `tableRows`; the default in `lib/downloadFormat.ts`; the
  kit's `SplitButton`.
- The download button is two buttons in a group: the word ("Download this answer as a Word document, with its sources") and the chevron, "Other formats", a single-choice menu with the default marked by the dot. Choosing a format downloads it and makes it the default, per kind (answers, tables), kept in this browser (`suveryn.format.answer`, `suveryn.format.table`). While a file is made the buttons stay enabled and a second press is ignored, so the focus isn't lost.
- Markdown: the question as the heading, the date and model, the answer with its markers, *To check*, each cited source with its passage as a quote, and the disclaimer. What the model wrote is escaped, so it can't add headings, links or HTML.
- CSV: UTF-8 with a byte order mark, semicolons and CRLF, as Belgian Excel opens it, with a last column of sources. A cell that starts with `=`, `+`, `-` or `@` and isn't a number gets a leading `'`, so it can't run as a formula.
- Download names lose a trailing dot.

**Save to case** stores the answer as a case document with origin `answer`, beside `uploaded`,
`generated` and `playbook`.

- The button is named by what it does ("Save to case 123"). Afterwards the toolbar reads "✓ Saved to case 123
  as *title*.docx. It doesn't count as a source.", one sentence, with *Open* (Documents, filtered on the case) and
  *Undo* (board 85).
- *Undo* deletes the document, and is offered until the person leaves the conversation.
- The screen names the answer (`POST /v1/conversations/{id}/turns/{seq}/document`) and the server copies the one it
  stored, as it was written (suveryn-tracker#251); the document's provenance names the conversation and the answer,
  so it leads back to it, and a reopened conversation knows the answer was saved.
- Personal conversations have no *Save to case*; download stays.
- What is stored: the question, the answer, its sources with their file names as they were, its checks and the answer's id (`documents.content`). The file is built again in the browser on download, mark included. The question and answer are also stored as text, so search finds them.
- The file is named after the answer's own question, so several answers from one conversation can be told apart. Saving the same answer again gives the document already saved.
- Deleting a document takes its passages and file name out of the answers saved where it was, as out of saved conversations (suveryn-tracker#12); the answer stays.
- The case's manager may delete a saved answer, and so may the contributor who saved it (*Undo*). Saving is in the case's access log.
- The toolbar is one Tab stop, with arrow keys inside; *Copy* gives the answer without markers, then its sources.

**Source or Made.** Every document shows where it comes from, as an icon and a word, both ink
(`lib/origin.ts`):

- **Source** (`file-text`): what a person uploaded. The model may cite it.
- **Made** (`file-output`): a playbook result, an export or a saved answer. It is **never a
  source** (cases.md decision 7): retrieval skips it, it gets no pages to cite, and the composer's
  document picker never offers it.
- A triangle, "Waiting for your choice", while a noticed upload waits for a decision (below).

In Documents the *Origin* column reads "**Source** · uploaded", "**Made** · playbook v1.0" or
"**Made** · answer, saved"; the *Origin* filter offers All, Sources or Made; the legend under the
table explains the two words. The same icon follows the document wherever it appears.

- Stored origins stay in English (`uploaded`, `generated`, `playbook`, `answer`); the translated words appear only on screen. A document's `provenance` (jsonb) says more: for a playbook result the playbook, version and run; for an upload carrying sūveryn's export mark, the mark as found, and who confirmed it and when.
- "Source" is decided in one place, `suveryn_rag.store.SOURCE`: uploaded, and not a noticed upload nobody confirmed. Retrieval, the chat's document check and playbook runs all use it.

**What can be uploaded.**

- Uploads can be PDF, Word (.docx, .docm, .doc), Excel (.xlsx, .xlsm, .xls), PowerPoint (.pptx, .pptm, .ppt), OpenDocument (.odt, .ods, .odp), Markdown (.md), CSV, TSV, text (.txt), JSON, XML, HTML (`suveryn_documents.formats`), a photo or scan (JPEG, PNG, TIFF, WebP), an email (.eml: the message and each attachment of those kinds) or a .zip of them. A photo or scan is read like a scanned PDF (OCR and the layout model), each image or TIFF page a page; an old Word or PowerPoint file (.doc, .ppt) is made into its modern format by LibreOffice in the reader, then read as one, and an old Excel file (.xls) is read with its values as saved; everything else but a PDF is read directly from the file, in the same sandboxed reader, with no OCR or layout model. An Office file with macros is read as the same file without them, its macros never run (#444); a template (.dotm) is refused with the list of what can be added; a HEIC photo is refused with what to do (send it as JPEG); a file protected with a password is taken, and its card says it is protected. A logo or icon an email shows in its own text is listed as part of the message, not added.
- Where a passage comes from: in Word, OpenDocument text, Markdown, HTML and an email, its section ("Article 2 › Price"); in a deck, its slide, numbered as a page ("p. 3") under the slide's title; in Excel, OpenDocument spreadsheets, CSV and TSV, its cells in Excel's notation ("Prices!A2:D31"); in JSON and XML, its path ("/parties/0/name", "/deed/party[2]/name"); the same in every language. Word and Markdown have no pages, so the sources line shows the file name; *Copy passage* and the downloads give the section. Lists show the format ("Word", "Excel", "ODT", "Markdown", "CSV", "TXT", "JSON", "HTML", "EML"…) where a PDF, a deck or a photo or scan shows its pages. *Open document* shows a JPEG, PNG or WebP in the browser and downloads a TIFF.
- Spreadsheet values (Excel, OpenDocument) are read as last calculated, never as formulas; each sheet's first row is repeated at the top of its passages, so the model sees what the columns are; hidden sheets are read. Headers and footers, comments, a slide's footer and number are not passages, but are checked for the export mark.

**sūveryn's own output coming back as an upload.** A downloaded answer can be edited and uploaded
again; then it would be a source, and the model would cite its own earlier output as evidence. This
can't be closed completely, but the common case is caught:

- **The mark** is one plain line of real text on every Word and Excel export: "Made by sūveryn:
  answer from case 2026/0611, 19/10/2026 · sūveryn-ref A-3f9c2e1b", small and light in the Word
  footer, at the end of the Excel sources sheet. The words follow the interface language;
  `sūveryn-ref` and the code don't, so it is found in any language. Being real text, it survives
  "Save as PDF"; a scanned printout is not caught. Markdown gets it as an HTML comment; CSV
  carries none, by decision. A visible line rather than document properties or a hash, because it
  survives conversion to PDF (tested with a Word export saved as PDF, in `packages/documents/tests/fixtures`).
- **On upload**, the mark is read from the text layer (footers included). The upload is stored and
  never blocked. The attachment card says "This looks like an answer from sūveryn", quotes the
  line, and offers:
  - *Use as a source anyway* (`POST /v1/documents/{id}/source`, a contributor's right in a case,
    logged as `source_confirmed`); the origin then reads "**Source** · uploaded, was an answer";
  - *Delete*, which its uploader may do even as a contributor, while nobody has confirmed it.
- Meanwhile a question can be sent; the document is just not used.

## 7. Administration

Moved to [admin.md](admin.md) on 28 October 2026: the side menu, every page of *Administration*
and its strings (artboards 26 to 43). The colour and copy rules of section 1 apply there too.

## 8. New case

**New case** (artboard 14) is a modal, open to every user (cases.md decision 5).

- **Reference**: with the duplicate error in ink and a link to the existing case.
- **Name**: with `caseNameHint`.
- **Type**: a `Select` from the server's list (`GET /v1/case-types`, suveryn-tracker#229: core's reference
  content and the installed packs), stored by its id; its hint says the type decides the playbooks and the
  case's manager can change it later (board 14). No type of one's own.
- **Access**: two radio cards, *Whole office* (the office default) and *Members only*.
- **Buttons**: *Cancel* and *Open case*.

**Settings and members** (board 80; suveryn-tracker#228, #229, #230) is the case's one dialog for what it is
and who sees it, opened from the case's menu, the column's and the Cases overview's row menu, the members in the
case header, the band's *Change access* and the playbook menu's *Change the case type* (each at its own
section). Under its title, who can change it: "You manage this case." or "Only {name}, the case manager, can
change this." Four sections:

- **Type**: for the manager a `Select` from the server's list, with "The type decides which playbooks this case
  offers." and, once changed, a grey notice before *Save*: "After Save, this case offers the playbooks for
  {type}." A stored type no longer offered shows as stored.
- **Document language** (board 82, suveryn-tracker#288): the language the case's summaries and documents are
  written in. For the manager a `Select`: *Automatic (from the documents)*, *English*, *Nederlands*, *Français*
  (each in its own name), with "The language this case's summaries and documents are written in."; once changed,
  a grey notice before *Save*, linked to the field: in a language, "After Save, new summaries are written in
  {language}."; back to Automatic, what Automatic does; both "What is already written stays as it is."
  (`PATCH /v1/cases/{id}`, `document_language`). A new case starts on Automatic.
- **Access**: Strictly confidential and who sees the case (section 11).
- **Members**: as before; adding, changing or removing a member is immediate.

The type, the document language and the access wait for *Save*; *Cancel* leaves them. Everyone else who can open the case sees the
same to read, with *Close* only.

## 9. Still to build

- The column and overviews where they still differ from sections 2 to 4.
- In *Administration* ([admin.md](admin.md)): *Licence*, *Network*, and *Updates and models* once updates exist (#40).

## 10. Choosing which documents a question is about (artboards 17 to 19)

Decided with the founder on 21 October, after the Pod runs on 10 real documents and 44 questions: asking
across the whole case gave 37/40 right facts and 7/44 answers citing another document; the server
guessing the document gave 32/40 and 10/44, kept the wrong document on 9 of 44, at up to 33 s; the one document attached gave 15/15 and
44/44, in 2 to 11 s. Choosing works, guessing doesn't. Artboards 20 to 22 (correcting after the
answer, and both together) were drawn and **not chosen**: when the documents were wrong, the person
asks again with the right ones.

**Ask about.** In a case, the composer has one control beside the paperclip (the + button in the
narrow screen's composer): *Ask about: all documents* ▾.

- It opens a `DocumentPicker`, a new kit component: a `DialogTrigger` with a `Popover`, an
  "All documents" option ("The whole case, including what is added later"), a `SearchField` (from five sources), and a `ListBox`
  with `selectionMode="multiple"`. `MenuButton` can't do multiple choice with search.
- Each row shows the name, the kind of file, the pages, and who added it and when. Chosen documents
  stay at the top, under "Chosen", even when the search no longer matches them.
- Only sources are listed. sūveryn's own output and uploads waiting for a choice are left out, with
  a line saying so.
- *Upload a new document* at the bottom uploads to the case and chooses the document at once.
  Uploading from the + menu does the same. This replaces "attaching from the case": choosing is one
  thing, in one place.
- Chosen, the control reads *Ask about: akte-verkoop.pdf* or *Ask about: 2 documents* (the name is
  cut at 240 px). It announces "Ask about, 2 documents chosen".
- Keyboard: Enter or arrow down opens, typing searches, Space chooses, Esc closes and keeps the
  choice. "All documents" is pressed when nothing is chosen, and the search field doesn't take the
  focus.
- Narrow screens: the control stays visible above the input, full width, and opens a bottom sheet
  with *Done* and 44 px rows.
- A reader's question box is read-only and has no *Ask about*; she sees what each question read
  (below).
- *Ask about* exists only in a case. In a personal conversation the paperclip attaches documents.
- The paperclip is a plain upload button. In a case an upload is chosen once it is read, and removing its card takes it out of the choice. A document opened from the Documents overview is chosen.

**The choice belongs to the conversation.**

- It stays for every following question until changed, and is never carried to another conversation
  or remembered per case.
- Every question with a choice shows it under the question: "Ask about: akte-verkoop.pdf". A
  question about the whole case shows nothing. Readers of a shared conversation see the same.
- The *Ask about* chip in the question box is the one place that says what the next question reads. With
  documents chosen the line under the box is empty, unless the chosen documents are gone, which it says;
  with nothing chosen it says answers come only from the case.
- The basis line above an answer ("Based on …") shows when the answer used fewer documents than the
  question chose: the question says what it might read, the answer what it used. When they are the
  same, the line under the question has said it.
- When the documents were wrong, the person chooses the right ones and asks again. There is no
  correcting action on the answer.

**Edge cases.**

- A chosen document that is deleted, or replaced by a new version, leaves the choice; the question
  reads the documents that remain. When none remain, it reads the whole case again, and the line
  under the question box says so: "The chosen documents are gone. Answers use the whole case
  again."
- When the chosen documents are too large to be read whole, the answer says so above its text: "Too
  large: only the best-matching passages were read." (when the stream's `complete` says the passages
  were a selection).
- A question that names one document by its kind and maybe its language ("de Franstalige volmacht", "the
  shareholders' agreement", "les statuts") reads only that one, when exactly one in the choice fits by its file
  name (and its own language, by its content: a bilingual deed is both, `language.document_languages`); the answer says so under its text: "Your question names a document: only R2
  (FR).pdf was read." When several fit, or none, every document is searched as before (`suveryn_rag.naming`). Searching across a case also keeps each document's closest passage by
  meaning (a third of the passages at most), so a French document answers a Dutch question.
- Playbooks always read the whole case; *Ask about* doesn't limit them.
- Asking again counts as a new message, in token usage and in the case's access log.
- A question asked right after a colleague deleted one of the case's documents: a question about the whole case is asked again at once with the documents there are now; a question about chosen documents says one of them was deleted meanwhile.

**Server.**

- The server doesn't guess which documents a question is about (above), apart from a question that names one document (*Edge cases*); with nothing chosen, a question in a case reads its sources, newest first, up to the server's 50 (`lib/questionDocuments.ts`); sūveryn's own output and uploads waiting for a choice are never read. More than 50 sources is an open point.
- A question carries the chosen document ids, as an attachment does today; the server reads exactly
  those.
- The choice is saved with each question in the conversation's history (`about`), as its
  attachments are, so a reopened or shared conversation shows what each question read; deleting a
  document empties its name there.

**The reading budget follows the load** (suveryn-tracker#187; the founder's choice of 22 December 2026).

- A model's manifest gives llama-server one shared cache (`-c`, the pool), its requests at once (`-np`), and the
  most one request may hold (`--kv-unified-per-slot N`). llama-server refuses a request over N itself; the gateway
  keeps the requests at work within the pool together ([`pool.py`](../../packages/harness/src/suveryn_harness/pool.py)),
  as TGI admits requests against a token budget. Under `-c 65536 -kvu` alone, one overflow failed every request
  in flight (#187, 21 December). A model without all three is read as before the pool: 48,000 characters a question.
  Measured on 23 December 2026 on an L40S (#187): Qwen4 with a pool of 131,072 tokens peaks at 29,691 MiB,
  Mistral with 98,304 at 27,829 MiB; both fit a 32 GB card beside the reader.
- **A request's share:** at most N, no more than the pool has free, less room kept for a question in each slot
  still free (`limits.pool.kept_per_free_slot_tokens`: what a question read before the pool). One person alone
  gets N; with others at work, less; with every slot taken, or no room, the question waits
  and the screen says so (`waiting`), as long as the person lets it. A playbook's read waits ten minutes at
  most, then its run fails as `run.too_many` and can be started again. A share is given back when the answer
  has ended; stopped by the person, three seconds later, as llama-server still works on it until it notices.
- **What a share buys:** the passages asked for are as many as the share has room for, up to 300,000 characters
  and 999 passages (citation markers take three digits). Alone, a long deed is read whole; with others at work,
  its best-matching passages, and the answer says that was why (`busy`).
- **Fitting:** the harness has llama-server count each request before it is sent
  (`/v1/chat/completions/input_tokens`; `LlamaServerClient.fit`), keeping the answer's room (`max_tokens`, thinking
  included). When it doesn't fit its share, the conversation's oldest turns go first, then fewer passages
  (`service._retrieve`). A request too long for a small share waits for what one alone gets, and newcomers
  wait behind it; too long for that, it says `conversation.too_long`.
- **Measured** (23 December 2026, #187, the owner's three longest documents, counts only): four deed intakes at
  once ended without a failure on both models, with the manifest's numbers and the kept room of 20,480 (Qwen4
  peaked at 29,053 MiB, Mistral at 27,201), where four failed on 21 December. The card has 48 GB; a round on a
  32 GB card is still to run. Nine broad questions listed 64%
  of what they should before the pool, 74% alone with the pool, 49% with a busy share of 8,192 tokens, and
  65% with the kept room of 20,480, which is why that is the kept room. Reading everything doesn't make a list complete: a
  question that asks for everything needs going through the document part by part (its own ticket). A stopped
  request left its slot 0.05 to 0.8 s after the stop.

## 11. A strictly confidential case (artboards 23 and 24)

Decided with the founder on 21 October. One extra level on a case: **Strictly confidential**. Not "Secret"
or "Top secret": in Belgium those are legal classification levels (the 1998 law, with clearances and
approved systems), and sūveryn would claim an accreditation it doesn't have. Every case already falls
under professional secrecy, so the ordinary level has no label.

**What it does**:

- Access is always *Members only*; it can't be opened to the whole office while the label is on.
- Conversations can't be shared with the case. Turning the label on unshares the ones that were
  shared; their owners keep them, and the dialog says how many.
- Every export carries a watermark: Word, Excel, Markdown, CSV and *Save to case*.
  - Word: a diagonal "STRICTLY CONFIDENTIAL" (in the interface language) with the case, the person
    and the time under it, light violet, behind the text on every page; a header with the case, the
    person's name and the time (whoever leaks it is named on it); and the existing export mark with
    "Strictly confidential" added.
  - Excel: a picture behind the cells, the label with the case, the person and the time, diagonal and
    light violet (Excel's own sheet background, on screen); the same picture in every sheet's header, so
    it prints on every page (Microsoft's own way to print a watermark from Excel; on screen only in the
    page layout view); the line in every sheet's header and footer; and the line as the first and last
    row of every sheet. Any of them can be taken out by whoever has the file: the mark names who
    exported it, it doesn't prevent (suveryn-tracker#183, #184).
  - Markdown, CSV and the sources' text files: a first line.
  - *Copy* can't carry a watermark and stays as it is.
- In *Recent*, in search results and in the Conversations overview, its conversations appear
  without their title: "Shielded conversation" with the case reference, so the person can still go
  straight back. Only people with access see the row at all. *Pinned* shows the reference and
  name, because the person chose to pin it; the conversation titles under it show only while the
  case is open.
- **Not**: a reason for an administrator who opens the access log, or a shorter retention.
- **Administrators who aren't members** see that the case exists, by its reference only, with
  "Strictly confidential" where the name would be, in the Cases overview and in *Administration*, so
  they can hand it over, close or delete it, and they can open its access log. The gateway leaves the
  name out of every answer to them (`shielded`; decision, 29 October, after the external
  review's pass 7). They never see its documents, its conversations or their titles. Its manager and
  members still show, for handing it over.

**Who sets it**: the case's manager, in *Settings and members*, under *Access*, as a switch with one paragraph
on what changes. Turning it off shows, before *Save*, what that lifts: exports without the watermark,
conversations can be shared again, the case can be opened to the office; nothing is shared by itself
(suveryn-tracker#230, board 24). Turning it on or off goes to the case's access log.

**How it looks**: one sign, the same everywhere, and one colour of its own. Six options were drawn
on artboard 25 (violet, night blue, aubergine, raspberry, ochre, ink). Ink was chosen on 21 October,
then violet on 27 October, once violet also became the first chart colour: one second brand colour
with two uses reads as deliberate.

- **The token `confidential`**: light `oklch(0.42 0.15 300)` with white text (8.5:1), dark
  `oklch(0.75 0.12 300)` with ink text (9.3:1). The icon and the label take the same token. It is
  for this meaning only, and never alone: the key icon and the words are always there. In suveryn-brand
  tokens v3.4 (`confidential`, `on-confidential`), with `chart-1` to `chart-4`.
- **A band above the case header**, with `folder-key`, in `confidential`: "Strictly confidential ·
  Members only · No sharing · Exports watermarked". It says what the label
  does, not how secret the case is. At its end, who can change it (board 80): for the case's manager
  *Change access*, underlined in the band's colour, which opens *Settings and members* at its access with
  the focus on the switch; for everyone else "Only {name}, the case manager, can change this." When the band
  is short, the rules shorten with an ellipsis; that line doesn't.
- On narrow screens, the band shortens to the icon, the label and *What does this mean?*, which
  opens the three rules in a sheet, with the same *Change access* or line under them.
- **One sign: the key**, in the shape of the thing it marks. The shape says what it is; the key or
  lock on it says "only those who belong".
  - The case: Lucide `folder-key`, in the column, the case header, the Cases overview, its filter,
    the setting and the band. In the column the chevron alone shows open or closed.
  - A conversation in such a case: `message-square-lock`, in *Recent* and in search results, in
    `text-dim` like the other row icons there; the title "Shielded conversation" is `text-dim`
    too.
  - A document in such a case, if one is ever marked: `file-key`.
  - The lock on a folder still means a closed case, so a closed strictly confidential case shows
    the lock. No eye icon anywhere.
- **In the Cases overview**, the status column also carries an ink outline label in words, and a
  filter chip offers *Strictly confidential*.
- In the conversation menu, *Share with the case* isn't shown at all (decided 28 October); the band already says conversations aren't shared.
- The answer toolbar looks as in any case; no extra label. The *Word* button's description says
  the file carries the watermark ("Download this answer as a Word document, with its sources and the
  Strictly confidential watermark"). The band already says that exports carry one.

**Data**: `cases.confidential` (boolean), set with `PATCH /v1/cases/{id}` by the manager, logged as
`confidential_on` / `confidential_off`. The gateway enforces members only and no sharing; the export
code adds the watermark; the lists across cases (`GET /v1/conversations?all=true`) return `title: null` and `shielded: true` for these
conversations, and the client shows the placeholder.

- Turning the label on also restricts the access, and the access can't be opened while it is on (409); turning it off and opening in one change is allowed. The `UPDATE` itself refuses while the label is on, so two managers changing the case at once can't leave it labelled and open. Unsharing happens in the same request, and the access log's `confidential_on` says how many were unshared.
- Only `GET /v1/conversations?all=true` (Recent, search, the Conversations overview) shields titles; the case's own list keeps them. A shielded title isn't searched.
- Word: the same picture as Excel's sheet background, as Word's own picture watermark (Design › Watermark, so Word recognises it), in `confidential` at 30% on white (`OFFICE_COLOURS.watermark`); without a canvas, the label alone as Word's text watermark. Excel: the header, the footer and the two pictures (the sheet background, landscape, and the header's, shaped like a page) are added through write-excel-file's own extension point, its "features" (`lib/excelWatermark.ts`); the pictures are drawn in the browser (`OffscreenCanvas`) in the same violet, and without a canvas the file has the rest. LibreOffice prints the sheet background, repeated across the page, and leaves out the header's picture. The export mark ends with "· Strictly confidential" (`lib/saved.ts`, `RunConversation.tsx`). The playbook result's Word file carries the watermark too. The watermark is made at each download, with the person's name and the time, in the interface language (`lib/watermark.ts`).

## 12. Dialogs

From Claude Design's handover of 6 November 2026 (`Claude outputs/design-handover-dialogs.md`, boards
69 to 79). The kit's `Dialog` (`ui/dialog.tsx`) lays out the buttons from their roles; a screen
names the kind, the roles and the labels, nothing else, and `ui/kit-only.test.ts` keeps it so.

- **Four kinds**: a *confirmation* (one action and a way out), a *choice* (two real actions and a
  way out), a *form* (fields, a submit and a way out) and an *information* dialog (nothing to
  decide).
- **One row, right-aligned, every button 44 px**, the height of a field. Left to right: the way
  out, the second real action, the main action, written in that order so that reading order, Tab
  and a screen reader agree. No text links for a real choice.
- **The main action is `primary`** (orange), also when it deletes: orange means act, and a dialog
  has one action. The second real action and the way out are `secondary` (outlined). The way out
  says *Cancel*; *Keep the run* when the main action is itself a cancel.
- **Helpers** that don't close the dialog (*Copy*, *Print*) are `quiet` buttons with their icon, at
  the left of the row. They are the only dialog buttons with an icon.
- **No danger colour.** A risky action (delete, switch off, sign out everywhere, reset, set the
  clock, a new recovery key, cancel a run) is marked by where the focus starts, on *Cancel*, and by
  the sentence. An ordinary confirmation or choice starts on the main action; a form in its first
  field; an information dialog on its first control, or its × when it has none.
- **The title** is the question with its object ("Delete case 124?") or the task ("Rename
  conversation"), in the `title` style (22 px). **The body** is one or two sentences, only when the
  outcome is irreversible or surprising; it says what happens, not what the button does.
- **The ×** (44 px, top right, "Close") is on forms and information dialogs; confirmations and
  choices have their way out in the row. *Pass this on* (the temporary password, seen once) has
  only *Done*; Escape still closes it.
- **Busy**: the running button shows its progress word ("Deleting…"), every button is disabled,
  Escape and a click outside do nothing. **Failed**: an `InlineNotice` under the body, in ink with
  its icon, the reason in the reader's language; the buttons come back and the focus goes to the
  main action.
- **Narrow** (under 520 px): a sheet from the bottom, the buttons a full-width column in the same
  order top to bottom, the main action last, nearest the thumb. When the labels don't fit on one
  row, `Dialog` uses that column at every width. Labels stay under 45 characters in every language.
- `role="alertdialog"` for confirmations and choices, `dialog` for forms and information.

The setup wizard and the sign-in pages (Keycloak's theme, in suveryn-appliance) still use their own
pattern (a full-width orange button with Cancel as a text link); they follow in a later round.

## Where it lives in `packages/chat-ui`

- **`Sidebar.tsx`**: the column.
  - The navigation rows are plain buttons.
  - *Pinned* uses the `Expander` from the UI kit for pinned cases: a row button that opens the case,
    and a chevron that expands it.
  - Then the pinned personal conversations, *Recent*, and the account menu (`ActionMenu`).
  - A conversation's menu is `conversationMenu` (`ConversationDialogs.tsx`, from
    `lib/conversationActions.ts`), the same in the column and the Conversations overview; its
    *Rename* and *Move to a case* dialogs are there too.
- **`ui/`**:
  - `Avatar` and `IconBadge`, the overlay icons of section 2 (`avatar.tsx`);
  - `IconButton`, `Button`;
  - `menus.tsx`: `ActionMenu` for New, the row actions and the account menu, `SplitButton` for the downloads;
  - `DataTable` (`table.tsx`) for the overviews.
- **`Composer.tsx`**: the playbook chip, *Ask about* (`DocumentPicker`, `ui/picker.tsx`) and the model dialog
  (`ModelPicker.tsx`).
- **`CaseMembers.tsx`**: *Settings and members* (`MembersDialog`) and the access log; **`ConfidentialBand.tsx`**: the band.
- **`lib/caseTypes.ts`**: the server's case types, read once, and a type's word in the interface language.
- **`Messages.tsx`**: the answer toolbar, the split buttons, `WaitingDots`, and "Thought for".
- **`Overviews.tsx`**: the three overviews in the main area. *Playbooks* is an item of Administration's side
  menu (`Admin.tsx`).
- **`i18n/*.ts`**: every new string, in the three languages.

## Strings

The interface's strings are in `packages/chat-ui/src/i18n/` (`en.ts`, `nl.ts`, `fr.ts`), the one source; [docs/translations.md](../translations.md) says how they are checked. Copy for screens not built yet is on the design canvas, not repeated here.

## Open

- **Playbook creation by an administrator**: the manifest format exists and three playbooks are
  written in it ([playbooks.md](playbooks.md)); an administrator's upload of the office's own
  playbook, and an editor for it, are not built, nor decided.
- **A dark-theme check of artboard 02**: `case-surface` has a dark value, but no dark screen has
  been drawn.
- **The reading budget** (section 10): the pool's numbers, and whether more room gives better answers, measured on a GPU (#187).
- *Administration*: the pages not built yet (*Licence*, *Network*, *Updates and models*), in admin.md.
