# Third-party notices: the name recogniser

The harness finds names with spaCy and three of its trained pipelines (`names.py`, suveryn-tracker#402). They are
installed unchanged, as separate Python packages pinned by checksum in `uv.lock`. Each package carries its full
licence (`LICENSE`) and the licences of the data it was trained on (`LICENSES_SOURCES`) in its `.dist-info` folder,
which is installed with it.

| Package | Version | By | Licence | Trained on |
|---|---|---|---|---|
| spaCy | 3.8 | Explosion AI GmbH | MIT | — |
| `nl_core_news_lg` | 3.8.0 | Explosion AI GmbH | CC BY-SA 4.0 | UD Dutch LassySmall and Alpino, Dutch NER annotations for LassySmall, Explosion fastText vectors |
| `fr_core_news_lg` | 3.8.0 | Explosion AI GmbH | LGPL-LR | UD French Sequoia, WikiNER, spaCy lookups data, Explosion fastText vectors |
| `en_core_web_lg` | 3.8.0 | Explosion AI GmbH | MIT | OntoNotes 5, ClearNLP conversion, WordNet 3.0, Explosion vectors |

The legal forms (`src/suveryn_harness/lang/legal-forms.json`) come from the ISO 20275 Entity Legal Forms code list
(GLEIF), through the `iso-20275` package (MIT), which only the developer tool `tools/legal_forms.py` uses.
