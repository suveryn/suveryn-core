# Models

- [`manifest.json`](manifest.json): the models sūveryn is validated with, and the only place a model is named: where
  each comes from, the publisher's commit, each file's size and checksum (a large model comes in several files; the
  first is the one llama-server opens), its licence and, for a language model, its display name, whether it is the
  default, its chat template's thinking switch (`thinking.switch`, absent for a model that doesn't think), the GPU
  memory it needs beside the document reader (`gpu_memory_mib`: the installation refuses a smaller card; the highest
  peak a GPU round measured on the pinned llama.cpp, with the reader working beside the model, rounded up to a whole GiB:
  Qwen4 28,607 MiB and Mistral Small 3.2 24,939 MiB, with the spare reader waiting beside the working one (#385), in
  the regression round of 18 December 2026 on an L40S with part of the card held, llama.cpp b13171 (suveryn-tracker#386,
  #393): each the round's peak on the card minus what the hold took with nothing else running, the cautious reading) and
  llama-server's options. Swapping a model is a change here; the code reads it all (`suveryn_harness.models`).
- [`scripts/presets.py`](scripts/presets.py): writes llama-server's router presets from the manifest, so a model's
  settings are written in one place (suveryn-tracker#133). How to run it: the repository's README, *Run locally*.
  The manifest's prompt cache (`-cram`, MiB of the machine's own memory for each model loaded) is a ceiling: llama.cpp
  lets the cache grow to it, and 32 GB got llama-server killed on a machine with 31 GB (suveryn-tracker#140). So the
  presets fit it to the machine (`fit_cache_ram`): the lowest of the manifest's value and the memory left (a container's
  limit when lower) beside a 12 GiB reserve for everything else (the whole machine peaked at 9,017 MiB on an L40S, #193), shared by the models
  loaded at once; under 1 GiB a model's cache is off, and the tool says so. The GPU round serves with the same value.
