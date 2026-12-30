# The words of each language the harness reads in documents

One pair of files per language of `suveryn_playbooks.LANGUAGES`, loaded by [`language.py`](../language.py). No word
of a language is in the harness's code ([docs/translations.md](../../../../../docs/translations.md));
`tests/test_language.py` fails on a language without its files, a file without one of the lists, or a Dutch or
French word in the code.

| File | What | Written by |
|---|---|---|
| `<lang>.numbers.json` | Every number under a thousand as written, the words a number is written with, the words for a hundred, a thousand, a million and a milliard, the days of a month as ordinals, the months' names full and short, and as a date is written out | [`tools/number_words.py`](../../../tools/number_words.py); never by hand |
| `<lang>.json` | What no standard holds, below | By hand; a native speaker reviews it |
| `legal-forms.json` | The abbreviations of legal forms ("BV", "SRL", "Ltd") of every language's countries, from the ISO 20275 list: a capitalised word beside one is an organisation's name (`names.py`). One file, as a form is no language's word | [`tools/legal_forms.py`](../../../tools/legal_forms.py); never by hand |
| `currencies.json` | Every currency of today and those the euro replaced, by code, sign and name in our languages, from Unicode CLDR: whether a person wrote the currency about to be stored as theirs (`said.py`). One file, as a code is no language's word | [`tools/currencies.py`](../../../tools/currencies.py); never by hand |

Words are lower case (legal forms as they are written). A phrase's space matches any white space. Lists hold words and phrases, never patterns: the
code makes its patterns from them. Where the reader folds text before comparing (number and term words), a word is
written without accents.

## The lists of `<lang>.json`

| List | For |
|---|---|
| `joins` | The word between the parts of a number: "vingt et un" |
| `one` | "One" before a unit, which alone is an article and no count |
| `articles` | The articles: a capitalised word after one is a contract's defined term, not a name; and no part of an organisation's name before its legal form (`names.py`) |
| `titles` | What is written before a person's name and is no part of it: "Mevr.", "Maître", "Mr" (`names.py`) |
| `ordinal_endings`, `ordinal_word_endings` | A day written as an ordinal: the ending after a figure ("12th", "1er"), the ending of a number word ("drie en twintigste"); the ordinal words themselves are generated |
| `day_month_joins`, `month_year_joins` | The words between a day and its month, and between a month and its year: "the twelfth day of March", "twaalf maart van het jaar …" |
| `cadastral_section`, `cadastral_number` | The words a deed writes before a cadastral reference's section and its parcel number: "sectie B, nummer 123C" (`identifiers`, `format: cadastral`) |
| `year_first`, `day_intro` | The words that announce the year, then the day, where a deed writes its date year first: "Het jaar …, op …", "L'an …, le …" |
| `no_number_after` | A number word that is no number after another word |
| `number_only_near` | A number word that is another language's ordinary word: a number only near these words of its own language |
| `figure_scales` | A scale word or its short form after a figure: "1,2 million" |
| `currencies`, `areas`, `percent`, `minus`, `approximately` | What a number measures, that it is less than nothing, and that it isn't exact, in words (signs and codes are in the code: they are no language's) |
| `fractions`, `part_of`, `scales_short` | What makes a number another amount than it reads: a half or a few ("half a million", "enkele honderdduizend"; without accents), what joins it to the number ("helft van"), and short words for a scale ("400 k"). Such an amount isn't stored as a person's (`said.py`) |
| `time_units` | The unit of a term, also what a number of days, weeks, months or years measures |
| `term_before`, `term_after`, `term_after_right_behind` | What makes a period a term before or after an event |
| `working_after`, `working_before` | The word that makes days working days |
| `abbreviations` | Abbreviations whose full stop ends no sentence |
| `stop_words` | Words that say nothing about which sentence a claim rests on |
| `common_words` | Short words common in this language and in no other of ours, to tell which language a text is in: a question, an answer, each passage of a document (`language.written_in`, suveryn-tracker#371) |
| `language_names` | Language -> how this language calls it in a question ("Franstalige", "en français"): a question that names a language asks for that document (the rag's `naming.py`) or that answer, and is told no language |
| `file_markers` | The codes that mark a file name as this language's ("Akte (FR).pdf", "Akte-ned.pdf"); codes, not words. Used only when a document's content says little (`language.document_language`) |
| `name_particles` | Lower-case words inside a name |
| `name_openers` | The particles a surname opens with and no ordinary sentence does: "van" in "Van de Plas" (`names.py`'s pattern for such a surname). Empty where a language's particles are ordinary words too |
| `not_found`, `not_known_yet` | How the model or a person says a value is absent, or not known yet |
| `ai_*` | Text in a document that addresses an AI (`guard.py`): the words of "ignore the previous instructions", a change of role, an address, a role header |
| `formal_address` | The line of the prompt that says how this language addresses a person formally |

The languages are read together, because one file mixes them; a word that means two different things in two
languages stops the harness from loading.
