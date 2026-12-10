"""Frozen fact schema for the semantic-research measurement harness.

One fact is one dict with exactly the keys ``{kind, file, line, text, tokens}``
— no more, no fewer. This module is the single owner of the schema, the total
order, and the snippet format so every prototype measures the same shape:

* :func:`make_fact` builds the dict (and nothing else);
* :func:`sort_facts` gives a deterministic total order on
  ``(kind, file, line, text)`` — shuffled input must converge to the same
  sequence, because determinism is the harness's contract;
* :func:`render_snippet` is the *single* snippet format the harness measures:
  sorted facts joined with ``\\n`` (empty input renders as ``""``);
* :func:`count_tokens` delegates to ``hologram.render.estimate_tokens``
  (the ceil(chars/4) planning estimator) so the harness never invents a
  second token counter.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Repo root (testdata/semantic_research is two levels below it); insert first
# so this module imports hologram even when run outside the test suite.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from hologram.render import estimate_tokens  # noqa: E402

#: The exact key set every fact dict must have. Facts are plain dicts (the
#: harness serializes them with json), and this frozenset is the schema freeze:
#: tests compare ``set(fact) == FACT_KEYS`` literally.
FACT_KEYS = frozenset({"kind", "file", "line", "text", "tokens"})

#: The total-order field tuple used by :func:`sort_facts`.
FACT_ORDER = ("kind", "file", "line", "text")


def count_tokens(text: str) -> int:
    """Token estimate for one string: exactly ``hologram.render.estimate_tokens``
    (ceil(chars / 4)). Kept as a named delegate so the harness has one place to
    point at if the estimator convention ever changes."""
    return estimate_tokens(text)


def make_fact(kind: str, file: str, line: int, text: str) -> dict:
    """Build a fact with exactly ``FACT_KEYS``. ``line`` is normalised to int."""
    return {
        "kind": kind,
        "file": file,
        "line": int(line),
        "text": text,
        "tokens": count_tokens(text),
    }


def _fact_key(fact: dict) -> tuple:
    return tuple(fact[field] for field in FACT_ORDER)


def sort_facts(facts):
    """Total order by ``(kind, file, line, text)``. Sorting any permutation of
    the same facts converges to the identical sequence."""
    return sorted(facts, key=_fact_key)


def render_snippet(facts) -> str:
    """The single snippet format: sorted fact ``text`` joined with newlines.

    An empty iterable renders as the empty string (the harness never measures
    an empty snippet — n/a cells are omitted, not zero-filled)."""
    return "\n".join(fact["text"] for fact in sort_facts(facts))