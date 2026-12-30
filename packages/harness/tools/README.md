# Tools for a developer

Nothing here runs on an appliance or is imported by the harness.

| Tool | What it does |
|---|---|
| `number_words.py` | Writes the number words, the days as ordinals and the month names the reader knows, one file per language (`src/suveryn_harness/lang/<lang>.numbers.json`), from the standard spelling rules (num2words, Unicode CLDR), and the numbers the reader is tested on (`tests/spelled_numbers.json`). Run it when a language is added or a notarial spelling must be read: `uvx --with-requirements packages/harness/tools/requirements.txt python packages/harness/tools/number_words.py`. `--check` fails when the files differ from what it would write. |
| `legal_forms.py` | Writes the legal forms a name is recognised by (`src/suveryn_harness/lang/legal-forms.json`) from the ISO 20275 Entity Legal Forms list (the `iso-20275` package), every country's, with the few forms the list gives no abbreviation (`ADDED`). Run it when the list is updated or a language is added: `uvx --with-requirements packages/harness/tools/requirements.txt python packages/harness/tools/legal_forms.py`. `--check` fails when the file differs from what it would write. |
| `currencies.py` | Writes the currencies a person may write at an amount (`src/suveryn_harness/lang/currencies.json`), by code, sign and name, from Unicode CLDR. Run it when a language is added: `uvx --with-requirements packages/harness/tools/requirements.txt python packages/harness/tools/currencies.py`. `--check` fails when the file differs from what it would write. |

`requirements.txt` pins the libraries to exact versions. Why the words are generated and not typed:
[docs/harness.md](../../../docs/harness.md), *The languages the reader knows*.
