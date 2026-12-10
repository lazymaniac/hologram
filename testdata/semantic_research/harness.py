#!/usr/bin/env python3
"""Measurement harness for semantic-research prototypes.

Contract (frozen — see README.md for the rationale and reproduction commands):

* ``PROTOTYPES`` is an explicit tuple. A prototype registers only when it is
  finished: it must be an object exposing ``name`` (str) and
  ``collect_facts(ctx) -> iterable`` returning facts in the facts.py schema
  (the harness materializes the return value with ``list(...)``, so generators
  and other one-shot iterables measure the full grid).
  There is no dynamic discovery — a missing entry raises, a half-built entry
  raises; silence is never a measurement. Registered now: the domain-vocabulary
  and manifest-entrypoints prototypes (``proto_vocabulary``/``proto_manifest``)
  and the docstring-mining and CFG-lite-flows prototypes
  (``proto_docstrings``/``proto_flows``); they import only facts, stdlib, and
  hologram — never the harness.
* ``CORPORA`` maps label -> root for the five fixture corpora (fixture roots
  passed directly, since ``fixtures``/``testdata`` are denylisted by the scan)
  plus ``self`` for the repo root, plus the three real-world corpora pinned in
  ``corpora.json`` (``spring-ai-examples``, ``kafka-streams-examples``,
  ``angular-app``), resolved as ``<corpora_root>/<label>`` where
  ``corpora_root`` is the ``SEMANTIC_RESEARCH_CORPORA`` env var (default
  ``~/workspace/semantic-research-corpora``). A missing real-corpus root is
  skipped with a stderr note: no label, no row, no crash.
* ``PROFILES``: ``default`` = ``hologram.DEFAULT_FEATURES``,
  ``all`` = ``frozenset(hologram.FEATURE_NAMES)``.
* ``ctx`` is a frozen dataclass (root/files/symbols/file_tokens/usage_tokens)
  built from one ``gather._gather`` call per corpus and shared by all
  prototypes.
* n/a policy: a ``(proto, corpus)`` cell with no facts is OMITTED from rows,
  never zero-filled.
* Output: ``json.dumps(rows, sort_keys=True)`` plus one trailing newline on
  stdout only; every status line goes to stderr. ``--out PATH`` writes the
  same bytes to a file. ``--self-check`` re-execs this script as a subprocess
  into a temp file, byte-compares, and exits nonzero on mismatch.

Determinism: no timestamps, no unsorted set iteration anywhere.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

_ME = Path(__file__).resolve()
_REPO_ROOT = _ME.parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import hologram  # noqa: E402
from hologram.gather import _gather  # noqa: E402

from facts import render_snippet, sort_facts  # noqa: E402

# --------------------------------------------------------------------------
# Frozen registries
# --------------------------------------------------------------------------

import proto_docstrings  # noqa: E402
import proto_flows  # noqa: E402
import proto_manifest  # noqa: E402
import proto_vocabulary  # noqa: E402

#: Explicit prototype registry. Entries are added only when a prototype is
#: finished. No dynamic discovery, ever.
PROTOTYPES: tuple = (
    proto_vocabulary.PROTOTYPE,
    proto_manifest.PROTOTYPE,
    proto_docstrings.PROTO,
    proto_flows.PROTO,
)

#: Env var naming the root directory that holds the pinned real-world corpus
#: copies (pins and acquisition commands: ``corpora.json``). The copies live
#: read-only OUTSIDE this checkout; the harness never writes to them.
CORPORA_ENV_VAR = "SEMANTIC_RESEARCH_CORPORA"
_DEFAULT_CORPORA_ROOT = Path("~/workspace/semantic-research-corpora").expanduser()

#: The real-world corpora pinned in ``corpora.json``, resolved as
#: ``<corpora_root>/<label>``. Declaring them here (not in corpora.json) keeps
#: the committed harness independent of any one machine's layout; rows carry
#: labels only, so output bytes never depend on where the corpora exist.
REAL_CORPORA_LABELS: tuple[str, ...] = (
    "spring-ai-examples",
    "kafka-streams-examples",
    "angular-app",
)


def corpora_root() -> Path:
    """The real-corpora root: ``$SEMANTIC_RESEARCH_CORPORA`` when set and
    non-blank, else the default ``~/workspace/semantic-research-corpora``."""
    env = os.environ.get(CORPORA_ENV_VAR, "").strip()
    return Path(env).expanduser() if env else _DEFAULT_CORPORA_ROOT


def resolve_corpora(root: Path | None = None) -> dict[str, Path]:
    """Full label -> root map, rebuilt on demand.

    Fixture corpora pass their fixture root directly ('fixtures' and
    'testdata' are in DENYLIST_DIRS, so a scan from above would skip them);
    'self' is the repo root. Each ``REAL_CORPORA_LABELS`` entry resolves to
    ``<root>/<label>`` (``root`` defaults to ``corpora_root()``); a missing
    root is skipped with a stderr note — it produces no label, hence no row,
    hence no crash.
    """
    corpora: dict[str, Path] = {
        "javamini": _REPO_ROOT / "tests" / "fixtures" / "javamini",
        "pymini": _REPO_ROOT / "tests" / "fixtures" / "pymini",
        "tsmini": _REPO_ROOT / "tests" / "fixtures" / "tsmini",
        "webmini": _REPO_ROOT / "tests" / "fixtures" / "webmini",
        "polyglot": _REPO_ROOT / "tests" / "fixtures" / "polyglot",
        "self": _REPO_ROOT,
    }
    base = corpora_root() if root is None else root
    for label in REAL_CORPORA_LABELS:
        path = base / label
        if path.is_dir():
            corpora[label] = path
        else:
            print(f"harness: skipping corpus '{label}': {path} not found",
                  file=sys.stderr)
    return corpora


#: label -> corpus root (see ``resolve_corpora``).
CORPORA: dict[str, Path] = resolve_corpora()

#: profile name -> feature selection, as constants.
PROFILES: Mapping[str, frozenset] = {
    "default": hologram.DEFAULT_FEATURES,
    "all": frozenset(hologram.FEATURE_NAMES),
}

#: The exact row schema (9 keys).
ROW_KEYS = frozenset({
    "proto", "corpus", "profile",
    "baseline_tokens", "proto_tokens", "delta_tokens", "n_facts",
    "excerpt_before", "excerpt_after",
})

#: Excerpt length — deterministic first-N-char prefixes, presentation only.
EXCERPT_CHARS = 400


class PrototypeError(TypeError):
    """Raised when a registry entry does not satisfy the prototype contract."""


# --------------------------------------------------------------------------
# Corpus context
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Ctx:
    """Everything a prototype may read about one corpus, built from a single
    ``gather._gather`` call and shared by all prototypes."""
    root: Path
    files: list = field(repr=False)
    symbols: list = field(repr=False)
    file_tokens: dict = field(repr=False)
    usage_tokens: Any = field(repr=False)


def gather_ctx(label: str) -> Ctx:
    """One ``_gather`` call per corpus — the only place extraction happens."""
    root = CORPORA[label]
    files, symbols, file_tokens, usage_tokens, _state = _gather(root)
    return Ctx(root=root, files=files, symbols=symbols,
               file_tokens=file_tokens, usage_tokens=usage_tokens)


# --------------------------------------------------------------------------
# Measurement
# --------------------------------------------------------------------------

def _require_prototype(proto: Any) -> tuple[str, Callable[[Ctx], Iterable]]:
    """Fail loud: a registry entry must expose ``name`` and ``collect_facts``."""
    name = getattr(proto, "name", None)
    collect = getattr(proto, "collect_facts", None)
    if not isinstance(name, str) or not name:
        raise PrototypeError(
            f"prototype {proto!r} has no string 'name'; prototypes must be "
            f"finished objects with name + collect_facts(ctx) -> facts")
    if not callable(collect):
        raise PrototypeError(
            f"prototype {name!r} has no callable 'collect_facts(ctx)'")
    return name, collect


def make_row(proto: str, corpus: str, profile: str, baseline: str,
             facts: Iterable[dict]) -> dict | None:
    """One measured row, or ``None`` when ``facts`` is empty (the n/a policy:
    cells with no facts are omitted, never zero-filled)."""
    facts = sort_facts(facts)
    if not facts:
        return None
    snippet = render_snippet(facts)
    combined = baseline + "\n" + snippet
    baseline_tokens = hologram.render.estimate_tokens(baseline)
    proto_tokens = hologram.render.estimate_tokens(combined)
    return {
        "proto": proto,
        "corpus": corpus,
        "profile": profile,
        "baseline_tokens": baseline_tokens,
        "proto_tokens": proto_tokens,
        "delta_tokens": proto_tokens - baseline_tokens,
        "n_facts": len(facts),
        "excerpt_before": baseline[:EXCERPT_CHARS],
        "excerpt_after": combined[:EXCERPT_CHARS],
    }


def build_rows(prototypes: Iterable = PROTOTYPES,
               corpora: Mapping[str, Path] | None = None,
               profiles: Mapping[str, frozenset] | None = None) -> list[dict]:
    """Measure every registered prototype over the corpus x profile grid.

    Rows are ordered by ``(proto, corpus, profile)``; empty-``facts`` cells are
    omitted. An empty registry yields ``[]`` — valid JSON, no measurement."""
    corpora = CORPORA if corpora is None else corpora
    profiles = PROFILES if profiles is None else profiles
    ctx_cache: dict[str, Ctx] = {}
    rows: list[dict] = []
    for proto in prototypes:
        name, collect = _require_prototype(proto)
        facts_by_corpus: dict[str, list] = {}
        for label in sorted(corpora):
            ctx = ctx_cache.get(label)
            if ctx is None:
                ctx = ctx_cache[label] = gather_ctx(label)
            # Materialize before the truthiness check: a generator is always
            # truthy and consumable once, and make_row's sort_facts would
            # exhaust it on the first profile pass, silently dropping the rest
            # of the grid (the n/a-omit policy would then hide the loss).
            facts = list(collect(ctx))
            if facts:
                facts_by_corpus[label] = facts
        for label in sorted(corpora):
            if label not in facts_by_corpus:
                continue  # n/a policy: omit, never zero-fill
            for profile in sorted(profiles):
                baseline = hologram.build_digest(
                    corpora[label], features=profiles[profile])
                row = make_row(name, label, profile, baseline,
                               facts_by_corpus[label])
                if row is not None:
                    rows.append(row)
    rows.sort(key=lambda r: (r["proto"], r["corpus"], r["profile"]))
    return rows


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def render_output(rows: list[dict]) -> bytes:
    """The one output format: sorted-keys JSON plus a fixed trailing newline."""
    return (json.dumps(rows, sort_keys=True) + "\n").encode("utf-8")


def _self_check(extra_args: list[str]):
    """Re-exec this script as a subprocess into a temp file.

    Returns ``(bytes, "")`` on a clean child run, or ``(bool, detail)`` with
    the first element False when the child failed. Never raises: a failing
    child is a failed self-check."""
    with tempfile.TemporaryDirectory(prefix="hologram-selfcheck-") as tmpdir:
        tmp = Path(tmpdir) / "rows.json"
        cmd = [sys.executable, str(_ME), "--out", str(tmp), *extra_args]
        proc = subprocess.run(cmd, capture_output=True, cwd=str(_REPO_ROOT))
        if proc.returncode != 0:
            return False, (f"child exited {proc.returncode}: "
                           f"{proc.stderr.decode(errors='replace').strip()}")
        if not tmp.is_file():
            return False, "child produced no --out file"
        return tmp.read_bytes(), ""


def main(argv: list[str] | None = None) -> int:
    # allow_abbrev=False: the frozen CLI surface is exactly '--out PATH',
    # '--out=PATH', and '--self-check'. argparse's default abbreviation
    # tolerance would accept '--o PATH'/'--ou=PATH' as --out, and the re-exec
    # filter below (which matches the exact documented forms) would leave the
    # abbreviation in the forwarded args — child and user path would disagree.
    # With no abbreviations, such forms are rejected loudly by argparse in
    # both parent and child, so no mismatch can occur.
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        description="Measure registered semantic-research prototypes "
                    "(empty registry emits []).")
    parser.add_argument("--out", metavar="PATH",
                        help="also write the stdout bytes to PATH")
    parser.add_argument("--self-check", action="store_true",
                        help="re-exec into a temp file and byte-compare")
    args = parser.parse_args(argv)

    # Re-exec args: drop --self-check itself and any --out (in both
    # `--out PATH` and `--out=PATH` forms). argparse is last-value-wins, so a
    # forwarded --out would send the child's bytes to the user's path, the
    # temp file would never appear, and `--self-check --out PATH` would fail
    # with a false negative. The child must only ever write to the temp file.
    # Abbreviated spellings cannot slip past this filter because the parser
    # is constructed with allow_abbrev=False (argparse already rejected them).
    extra_args: list[str] = []
    _skip_next = False
    for _a in (list(argv) if argv is not None else list(sys.argv[1:])):
        if _skip_next:
            _skip_next = False
            continue
        if _a == "--self-check":
            continue
        if _a == "--out":
            _skip_next = True
            continue
        if _a.startswith("--out="):
            continue
        extra_args.append(_a)

    rows = build_rows()
    payload = render_output(rows)

    if args.self_check:
        result = _self_check(extra_args)
        if isinstance(result[0], bytes):
            child_bytes, detail = result
            if child_bytes != payload:
                print(f"self-check: MISMATCH (child {len(child_bytes)} bytes, "
                      f"parent {len(payload)} bytes)", file=sys.stderr)
                return 1
        else:
            print(f"self-check: FAIL — {result[1]}", file=sys.stderr)
            return 1

    sys.stdout.buffer.write(payload)
    sys.stdout.flush()
    if args.out:
        Path(args.out).write_bytes(payload)
    print(f"harness: {len(rows)} rows over {len(CORPORA)} corpora, "
          f"{len(PROFILES)} profiles", file=sys.stderr)
    if args.self_check:
        print("self-check: OK", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())