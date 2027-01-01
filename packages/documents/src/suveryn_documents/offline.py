"""Keep the RAG models offline: no downloads and no update checks or usage data at runtime.

The embedding model (bge-m3) and Docling's layout and table models are fetched from the Hugging
Face Hub by name. Left to their defaults, the libraries would download them on first use and, even
when they are cached, contact huggingface.co on every load (sending library and version
information). An appliance must not do either: documents are confidential and the network may be
air-gapped. So ``enforce()`` switches the libraries to offline mode before any of them is imported;
models then load only from the local cache (``HF_HOME``).

Models are put in the cache once, when the machine is set up, with ``suveryn-fetch-models`` (which
sets ``SUVERYN_ALLOW_DOWNLOADS=on`` for that one process). Review note: a missing model then fails
loudly at startup instead of being downloaded silently.
"""

import os

OFFLINE = {
    "HF_HUB_OFFLINE": "1",             # huggingface_hub: no network calls at all, cache only
    "TRANSFORMERS_OFFLINE": "1",       # transformers: same, for tokenizers and models
    "HF_DATASETS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",   # no usage data, even if a call were made
    "DO_NOT_TRACK": "1",               # the cross-tool opt-out several libraries honour
    "USE_HUB_KERNELS": "NO",           # transformers 5.25+ and sentence-transformers: no compiled kernels fetched from the Hub
}


def downloads_allowed() -> bool:
    """True only when ``SUVERYN_ALLOW_DOWNLOADS=on`` (set by ``suveryn-fetch-models``). Read by hand, before anything
    is loaded, by the rule every switch has (``suveryn_harness.settings.Switch``): on or off in any case, empty is
    not set, and any other word stops the process."""
    word = os.environ.get("SUVERYN_ALLOW_DOWNLOADS", "").strip().lower()
    if word not in ("", "on", "off"):
        raise ValueError("SUVERYN_ALLOW_DOWNLOADS: a switch is 'on' or 'off'")
    return word == "on"


def enforce() -> None:
    """Set the offline variables, overriding any other value, unless downloads are explicitly allowed.

    Must run before huggingface_hub, transformers, sentence-transformers or Docling is imported:
    they read these variables once, at import. ``suveryn_documents`` and ``suveryn_rag`` call it on import, and their heavy
    imports are all lazy.
    """
    if downloads_allowed():
        for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE"):
            os.environ.pop(name, None)  # set by an earlier enforce() when this package was imported
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        os.environ["DO_NOT_TRACK"] = "1"
        os.environ["USE_HUB_KERNELS"] = "NO"  # fetching models, never code to run (suveryn-tracker#410)
        return
    os.environ.update(OFFLINE)
