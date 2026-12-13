"""Textual half of the runtime-claim policy.

Why this exists
---------------
A reviewer can produce two very different kinds of wrong finding:

1. It asserts something about the runtime — "``usedforsecurity`` is not a standard
   argument and raises ``TypeError`` in most production environments". That claim
   is checkable: a three-line snippet settles it in under a second.
2. It asserts something about intent — "this line is weak". Nothing in that is
   false, so nothing can be executed to refute it.

Only the first kind can be settled by running code, and it is also the kind that
does the most damage when wrong: a fabricated CRITICAL costs the reader's trust in
every other finding in the same report.

We cannot execute prose, so the contract is the other way round: a finding that
makes a runtime claim must arrive with a repro that pins the interpreter version.
When it does not, the finding keeps its place in the report but loses its severity.
That is not a truth oracle — it only removes the class of findings that make a
confident, checkable, wrong statement about the interpreter.

Everything here is deterministic and offline: no LLM, no execution.
"""

from __future__ import annotations

import re

# Claims that a snippet could settle. Deliberately narrow: these all describe how
# the language, its standard library, or a tool flag behaves, not how code reads.
_CLAIM_PATTERNS: tuple[re.Pattern[str], ...] = (
    # "raises TypeError", "would throw ValueError"
    re.compile(
        r"\b(?:raises?|raised|throw(?:s|n)?|thrown)\b[^.]{0,60}?"
        r"\b(?:TypeError|ValueError|AttributeError|ImportError|RuntimeError|"
        r"SyntaxError|KeyError|NotImplementedError|OSError)\b",
        re.IGNORECASE,
    ),
    # "TypeError in most production environments"
    re.compile(
        r"\b(?:TypeError|ValueError|AttributeError|ImportError|RuntimeError|"
        r"SyntaxError|NotImplementedError)\b[^.]{0,60}?"
        r"\b(?:in|on|with|under)\b[^.]{0,30}\b(?:version|python|node|runtime|environment|3\.\d|2\.\d)\b",
        re.IGNORECASE,
    ),
    # "not a standard argument", "non-standard keyword"
    re.compile(r"\b(?:not|non)[- ]standard\b", re.IGNORECASE),
    # "unsupported", "no such keyword", "does not accept"
    re.compile(
        r"\b(?:unsupported|no such (?:argument|parameter|keyword|flag|option))\b"
        r"|\b(?:does not|doesn't) (?:exist|accept|support)\b",
        re.IGNORECASE,
    ),
    # "deprecated in 3.9", "removed as of Python 3.10"
    re.compile(
        r"\b(?:deprecated|removed|dropped)\b[^.]{0,40}?\b(?:in|since|as of)\b[^.]{0,20}?"
        r"\b(?:python|node|ruby|go|jdk|java|php|\d+\.\d+)\b",
        re.IGNORECASE,
    ),
    # "requires Python 3.8+", "only works on 3.9"
    re.compile(
        r"\brequires?\b[^.]{0,20}?\b(?:python|node|ruby|go|jdk|java|php)\b"
        r"|\bonly (?:works|available|supported)\b[^.]{0,20}?\b(?:on|in|with)\b[^.]{0,20}?"
        r"\b(?:python|node|\d+\.\d+)\b",
        re.IGNORECASE,
    ),
    # "will fail at runtime", "crashes on import"
    re.compile(
        r"\b(?:will|would|does) (?:fail|crash)\b[^.]{0,30}?\b(?:runtime|import|startup|call)\b"
        r"|\bcrashes? (?:on|at) (?:import|startup|runtime)\b",
        re.IGNORECASE,
    ),
    # "breaking change"
    re.compile(r"\bbreaking change\b", re.IGNORECASE),
)

# A repro that pins the interpreter is the whole point: the same snippet passes on
# 3.9.6 and raises on 3.8, so an unpinned harness invents its own false verdicts.
_PINNED_INTERPRETER = re.compile(
    r"\bpython\s?3\.\d+\b|\bpython3\.\d+\b|\bnode(?:js)?\s?v?\d+(?:\.\d+)*\b"
    r"|\bruby\s?\d+\.\d+\b|\bgo\s?1\.\d+\b|\bjdk-?\d+\b|\bjava\s?\d+\b",
    re.IGNORECASE,
)
_EXPLICIT_PIN = re.compile(r"#\s*pinned\s*:\s*\S+", re.IGNORECASE)

MIN_REPRO_CHARS = 20


def looks_like_runtime_claim(*texts: str | None) -> bool:
    """Return True when the prose asserts something a snippet could settle.

    Only the first 600 characters of each field are inspected: a claim buried
    deep in a long explanation is not what the reader acts on, and scanning
    everything turns unrelated words into false positives.
    """
    blob = " ".join((t or "")[:600] for t in texts)
    if not blob.strip():
        return False
    return any(p.search(blob) for p in _CLAIM_PATTERNS)


def repro_is_pinned(repro: str | None) -> bool:
    """Return True when *repro* is a usable, version-pinned snippet.

    Two requirements, both from the failure that motivated this policy:
    the snippet has to be long enough to be more than a gesture, and it has to
    name the interpreter it was checked against. "python3 -c '...'" is not
    enough — on 3.8 the same line raises ``TypeError`` while on 3.9 it passes.
    """
    if not repro:
        return False
    text = repro.strip()
    if len(text) < MIN_REPRO_CHARS:
        return False
    return bool(_PINNED_INTERPRETER.search(text) or _EXPLICIT_PIN.search(text))
