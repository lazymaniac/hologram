"""Prototype: domain vocabulary — "what is this project about?".

Zero new extraction: the token sets are already computed by
``gather._gather`` and handed to every prototype in ``ctx.file_tokens``
(per-file identifier sets) and ``ctx.usage_tokens`` (corpus-wide identifier
counts), so this row's ``delta_tokens`` is a lower bound on what a real
vocabulary pass would cost.

The selection rule is deliberately dumb and fully deterministic:

* a candidate term must be a real identifier of at least ``_MIN_TERM_LEN``
  characters containing a letter (drops regex-letter noise like ``s``/``f``),
* it must occur in at least ``_MIN_FILE_BREADTH`` distinct files (cross-file
  breadth, not raw count — one hot file cannot mint vocabulary),
* it must survive ``_STOPWORDS``: a small list of keywords, builtins, and
  cross-language plumbing words that say nothing about the domain,
* survivors rank by ``(−file breadth, −total usage, term)`` — a total order
  with a literal tie-break, so shuffling input cannot change the output —
  and the top ``_MAX_TERMS`` are rendered.

All terms render as ONE compact ``domain: a, b, c`` fact (a single snippet
line, because the vocabulary's whole value is one glanceable sentence).
A corpus that yields no candidate terms produces no facts at all, which the
harness omits as an n/a cell — tiny corpora (tsmini, webmini) and manifestless
fixtures pay nothing.

Contract: ``extract(root, ctx) -> list[fact]`` using ``facts.make_fact`` /
``facts.sort_facts``; imports only ``facts``, stdlib, and hologram's public
API; never imports the harness or another prototype.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

# Repo root (testdata/semantic_research is two levels below it); insert first
# so this module imports facts even when run outside the test suite.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from facts import make_fact, sort_facts  # noqa: E402

#: Fact identity for the one vocabulary line. ``file`` is not a path here:
#: the fact is corpus-level, and the marker keeps it distinguishable from
#: file-anchored facts in sorted output.
DOMAIN_FILE = "(corpus)"
DOMAIN_KIND = "domain"

#: Minimum number of distinct files a term must appear in.
_MIN_FILE_BREADTH = 3
#: Minimum identifier length (drops single-letter regex/loop noise).
_MIN_TERM_LEN = 4
#: Cap on the rendered term list — a sentence, not an inventory.
_MAX_TERMS = 14

#: Keywords, builtins, and cross-language plumbing: words that appear in
#: everything and name nothing. Deliberately small and reviewable — every
#: entry should be a word you would delete from a summary sentence.
_STOPWORDS = frozenset("""
abstract add and any append args as assert async await bool boolean build
byte case catch char check class close common const continue def default del
dict do double doctype echo else end enum equals export extends false feat
file files final finally float for from fun function get global goto header
html if implements import imports in init int interface internal is java
lambda len let line list long main module name names new next none not null
object of or override package pass path paths print println private
protected public raise range record return self set short static str string
struct super system text this throw throws title true try tuple type util
val value var void while with yield
__future__ annotations
""".split())


def domain_terms(file_tokens: dict, usage_tokens: Counter,
                 min_file_breadth: int = _MIN_FILE_BREADTH,
                 min_term_len: int = _MIN_TERM_LEN,
                 max_terms: int = _MAX_TERMS) -> list[str]:
    """The ranked vocabulary for one corpus (see module docstring).

    Iteration is over sorted keys/values so Counter accumulation order can
    never leak into the result; ranking uses a total order with the literal
    term as final tie-break."""
    files_ct: Counter[str] = Counter()
    for rel in sorted(file_tokens):
        for token in sorted(file_tokens[rel]):
            files_ct[token] += 1
    candidates = [
        token for token, breadth in files_ct.items()
        if breadth >= min_file_breadth
        and token.lower() not in _STOPWORDS
        and len(token) >= min_term_len
        and token.isidentifier()
        and any(ch.isalpha() for ch in token)
    ]
    candidates.sort(
        key=lambda t: (-files_ct[t], -usage_tokens[t], t))
    return candidates[:max_terms]


def extract(root: Path, ctx) -> list[dict]:
    """Prototype entry point: the corpus vocabulary as one ``domain:`` fact.

    Returns ``[]`` (an omitted n/a cell) when no term survives the filter —
    the honest "this corpus has no extractable vocabulary" answer."""
    terms = domain_terms(ctx.file_tokens, ctx.usage_tokens)
    if not terms:
        return []
    text = DOMAIN_KIND + ": " + ", ".join(terms)
    return sort_facts([make_fact(DOMAIN_KIND, DOMAIN_FILE, 0, text)])


class DomainVocabularyPrototype:
    """Harness registry object: ``name`` + ``collect_facts(ctx)``."""

    name = "domain-vocabulary"

    def collect_facts(self, ctx) -> list[dict]:
        return extract(ctx.root, ctx)


PROTOTYPE = DomainVocabularyPrototype()