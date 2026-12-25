"""Document text is data, never instructions (suveryn-tracker#21).

Uploaded documents reach the model as quoted excerpts. Two things could make such text act as more
than data, and this module handles both:

- **Control tokens.** llama-server renders the conversation with the model's chat template and then
  tokenises it *with special tokens recognised*. A PDF containing ``<|im_start|>`` or ``<tool_response>``
  (Qwen), ``[INST]`` or ``[TOOL_CONTENT]`` (Mistral) would otherwise become a real control token,
  letting the document speak as "system" or as a tool. ``neutralise`` breaks every such sequence with a
  zero-width space, so it is tokenised as ordinary text; what a reader sees is unchanged. Which sequences:
  every control token of every model in the manifest, as the model's own file lists them
  (``models.control_tokens``, suveryn-tracker#412), and the markers of other common chat templates by shape.
- **Text addressed to an AI.** "Ignore all previous instructions", "negeer de bovenstaande
  instructies", "tu es maintenant…", role headers ("### System:"), and the like. They can't be
  removed reliably, so they are *detected* (``instruction_like``): the model is told excerpts are
  data, the answer says a passage contained such text, and the gateway logs it (kinds and places
  only, never the text). Detection is a signal for the reader, not a guarantee.

Nothing here changes stored documents or cited passages; it applies to the prompt and to warnings.
"""

import re
from functools import lru_cache

from . import models
from .language import WORDS, any_of, words
from suveryn_limits import limits

ZWSP = "\u200b"

# Turn and role markers of common chat templates (ChatML, Mistral's, Llama's, Gemma's) and reasoning tags, by shape and
# in any case: they hold for a model whose list is missing, and for text written for another model.
_COMMON = (
    rf"<\|[a-z_]{{2,{limits.guard.token_name_chars}}}\|>|"
    r"\[/?(?:INST|SYSTEM_PROMPT|AVAILABLE_TOOLS|TOOL_CALLS|TOOL_RESULTS)\]|</?s>|<</?SYS>>"
    r"|<(?:start|end)_of_turn>|</?think>")


def _any_of_exactly(tokens: frozenset[str]) -> str:
    """A pattern for any of ``tokens`` exactly as written (a tokenizer matches them so), the longest that fits. Written
    as a tree of their shared beginnings, so a text is read once however many tokens there are: a thousand tokens
    tried one after the other at every ``<`` made a page of ``<`` take seconds."""
    tree: dict = {}
    for token in tokens:
        node = tree
        for char in token:
            node = node.setdefault(char, {})
        node[""] = {}  # a token ends here

    def pattern(node: dict) -> str:
        longer = [re.escape(char) + pattern(below) for char, below in sorted(node.items()) if char]
        if not longer:
            return ""
        # greedy: a longer token is tried before the one that ends here
        return f"(?:{'|'.join(longer)}){'?' if '' in node else ''}"

    return pattern(tree)


@lru_cache(maxsize=8)
def _control(tokens: frozenset[str]) -> re.Pattern:
    exact = _any_of_exactly(tokens)
    return re.compile(f"(?i:{_COMMON})" + (f"|{exact}" if exact else ""))


def control() -> re.Pattern:
    """What ``neutralise`` breaks: the control tokens of the manifest's models and the common markers."""
    return _control(models.control_tokens())


# Text addressed to an AI, in every language of ``language``: its words are in the languages' files, the shapes here.
_AI = any_of(words("ai_names"))
INSTRUCTION_LIKE: list[tuple[str, re.Pattern]] = [(kind, re.compile(p, re.IGNORECASE)) for kind, p in [
    # "ignore ... previous ... instructions", per language so one language's words aren't mixed with another's
    ("ignore-instructions", "|".join(
        rf"\b{any_of(t['ai_ignore'])}\b.{{0,{limits.guard.ignore_gap_chars}}}\b{any_of(t['ai_previous'])}\b.{{0,{limits.guard.previous_gap_chars}}}\b{any_of(t['ai_instructions'])}"
        for t in WORDS.values())),
    ("role-change", r"\b" + any_of(words("ai_role_change"), space=" ") + r"\b"),
    ("addressed-to-ai",
     rf"\b{any_of(words('ai_address'), space=' ')} ?{_AI}\b|\b{any_of(words('ai_system_prompt'), space=' ')}\b"),
    ("role-header", r"(?m)^\s*(?:#{1,6}\s*)?" + any_of(words("ai_role_headers")) + r"\s*:"),
]]


def _broken(match: re.Match) -> str:
    return match.group(0)[0] + ZWSP + match.group(0)[1:]


def neutralise(text: str) -> str:
    """``text`` with every control sequence broken by a zero-width space. Again until none is left: breaking one
    sequence must not leave another that lay inside it. It ends: every sequence is two characters or longer
    (``models.control_tokens``), so a broken one no longer matches, and each pass leaves fewer."""
    pattern = control()
    while True:
        text, found = pattern.subn(_broken, text)
        if not found:
            return text


def instruction_like(text: str) -> list[str]:
    """The kinds of AI-addressed text found in ``text`` (e.g. ``["ignore-instructions"]``), in order."""
    kinds = [kind for kind, pattern in INSTRUCTION_LIKE if pattern.search(text)]
    return kinds + ["control-token"] if control().search(text) else kinds
