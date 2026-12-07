"""Prototype: declared entrypoints — "how do you run this project?".

Manifests are read OUTSIDE the extraction pipeline, via an explicit,
deterministic relative-path list per corpus (``MANIFEST_PATHS``) — never a
recursive glob. A glob would re-enter denylisted directories (fixtures,
node_modules-shaped vendored trees) and make discovery depend on directory
walk order, breaking cross-machine reproducibility; an explicit list makes
the search space part of the frozen contract.

Per-corpus coverage (frozen policy — a corpus with no entry here produces no
facts, which the harness omits as an n/a cell; the report states the omission
with its reason rather than zero-filling):

* ``self`` — ``pyproject.toml`` ``[project.scripts]`` via stdlib ``tomllib``
  (anchor: ``hologram = "hologram.cli:run_cli"``).
* ``polyglot`` — ``Makefile`` via a narrow line scanner: real targets only,
  ``define``/``endef`` template bodies skipped wholesale (the fixture's
  template body must never surface as a target), recipes (tab-indented),
  variable assignments (``=``, ``:=``, ``+=``, ``?=``), and special
  (dot-prefixed) targets like ``.PHONY`` excluded.
* ``angular-app`` — ``package.json`` ``"scripts"`` via stdlib ``json``.
* ``javamini`` has a ``pom.xml``, but no pom reader is written (frozen
  policy); ``tsmini``/``webmini``/``pymini`` have no manifest at all.

Fact kinds: ``entrypoint`` (one per declared script, file = manifest rel
path) and ``make-target`` (one aggregated line per Makefile, file = its rel
path). Deterministic: facts come back through ``facts.sort_facts``; the
Makefile scan is line-ordered and de-duplicated by first occurrence.

Contract: ``extract(root, ctx) -> list[fact]`` using ``facts.make_fact`` /
``facts.sort_facts``; imports only ``facts``, stdlib, and hologram's public
API; never imports the harness or another prototype.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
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

#: corpus label -> the explicit, ordered relative manifest paths to read for
#: that corpus. A corpus absent from this map has no manifest reader by
#: policy (n/a cell, omitted): that is the frozen javamini/tsmini/webmini/
#: pymini situation, and the report must state the omission with the reason.
MANIFEST_PATHS: dict[str, tuple[str, ...]] = {
    "self": ("pyproject.toml",),
    "polyglot": ("Makefile",),
    "angular-app": ("package.json",),
}

ENTRYPOINT_KIND = "entrypoint"
MAKE_TARGET_KIND = "make-target"

_FIXTURE_ROOT = _REPO_ROOT / "tests" / "fixtures"

# --- Makefile scanner ------------------------------------------------------

#: ``define NAME`` opens a template body; ``endef`` closes it. Anything
#: between is not Makefile syntax in the target sense and must never be
#: reported (the polyglot fixture plants ``echo $(NOT_A_PARAM)`` there).
_DEFINE_RE = re.compile(r"^(define|endef)\b")
#: A variable-assignment line: name, then ``=``, ``:=``, ``+=``, ``?=``,
#: ``!=`` (the target scan must not read ``REGION := eu-1`` as target REGION).
_ASSIGN_RE = re.compile(r"^[^\s:+=!?]+\s*(::?=|\+=|\?=|!=)")
#: One plausible target name (pattern rules like ``%.o`` included; special
#: ``.PHONY``-style names are rejected separately by the leading-dot rule).
_TARGET_NAME_RE = re.compile(r"^[A-Za-z0-9%._\-]+$")


def makefile_targets(text: str) -> list[tuple[str, int]]:
    """``[(target, lineno)]`` in source order, de-duplicated by first
    occurrence. Narrow scanner: leading-whitespace lines (recipes and
    continuations) are skipped, ``define`` bodies are skipped wholesale,
    assignments and dot-prefixed special targets are not targets."""
    found: list[tuple[str, int]] = []
    seen: set[str] = set()
    in_define = False
    for lineno, raw in enumerate(text.splitlines(), 1):
        if not raw or raw[0] in " \t":
            continue
        marker = _DEFINE_RE.match(raw)
        if marker:
            in_define = marker.group(1) == "define"
            continue
        if in_define:
            continue
        if _ASSIGN_RE.match(raw):
            continue
        idx = raw.find(":")
        if idx <= 0:
            continue
        names = raw[:idx].split()
        if not names:
            continue
        if any(not _TARGET_NAME_RE.match(n) or n.startswith(".")
               for n in names):
            continue
        for name in names:
            if name not in seen:
                seen.add(name)
                found.append((name, lineno))
    return found


# --- Manifest readers -------------------------------------------------------

def _pyproject_entrypoints(root: Path, rel: str) -> list[dict]:
    """``[project.scripts]`` console entrypoints; ``[]`` on any parse miss."""
    try:
        with (root / rel).open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return []
    scripts = (data.get("project") or {}).get("scripts") or {}
    if not isinstance(scripts, dict):
        return []
    return [
        make_fact(ENTRYPOINT_KIND, rel, 0,
                  f"{ENTRYPOINT_KIND}: {name} = {target}")
        for name, target in sorted(scripts.items())
        if isinstance(name, str) and isinstance(target, str)
    ]


def _package_entrypoints(root: Path, rel: str) -> list[dict]:
    """package.json ``"scripts"``; ``[]`` on any parse miss."""
    try:
        data = json.loads((root / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return []
    return [
        make_fact(ENTRYPOINT_KIND, rel, 0,
                  f"{ENTRYPOINT_KIND}: {name} = {command}")
        for name, command in sorted(scripts.items())
        if isinstance(name, str) and isinstance(command, str)
    ]


def _makefile_facts(root: Path, rel: str) -> list[dict]:
    """One aggregated ``make-target`` fact listing every real target."""
    try:
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    targets = makefile_targets(text)
    if not targets:
        return []
    listing = ", ".join(name for name, _ in targets)
    first_line = targets[0][1]
    return [make_fact(MAKE_TARGET_KIND, rel, first_line,
                      f"make targets: {listing}")]


_READERS = {
    "pyproject.toml": _pyproject_entrypoints,
    "package.json": _package_entrypoints,
    "Makefile": _makefile_facts,
}


# --- Corpus labelling -------------------------------------------------------

def corpus_label(root: Path) -> str:
    """The corpus label for a root, computed by path arithmetic alone (the
    prototype never imports the harness). ``self`` is the repo root;
    fixture corpora live under ``tests/fixtures/<label>``; real corpora are
    keyed by their directory name, matching ``harness.CORPORA`` labels."""
    root = Path(root)
    if root == _REPO_ROOT:
        return "self"
    if root.parent == _FIXTURE_ROOT:
        return root.name
    return root.name


def extract(root: Path, ctx) -> list[dict]:
    """Prototype entry point: declared entrypoints for one corpus.

    Reads only the explicit relative paths declared for this corpus's label;
    an unknown label or an absent manifest yields ``[]`` (the omitted n/a
    cell), never a glob and never a crash."""
    root = Path(root)
    label = corpus_label(root)
    facts: list[dict] = []
    for rel in MANIFEST_PATHS.get(label, ()):
        reader = _READERS.get(rel)
        if reader is None or not (root / rel).is_file():
            continue
        facts.extend(reader(root, rel))
    return sort_facts(facts)


class ManifestEntrypointsPrototype:
    """Harness registry object: ``name`` + ``collect_facts(ctx)``."""

    name = "manifest-entrypoints"

    def collect_facts(self, ctx) -> list[dict]:
        return extract(ctx.root, ctx)


PROTOTYPE = ManifestEntrypointsPrototype()