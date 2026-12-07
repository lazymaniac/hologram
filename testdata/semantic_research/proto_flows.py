#!/usr/bin/env python3
"""Prototype: CFG-lite entry→handler→repository chains (t3).

No dataflow, no control-flow graph — just what ``ctx.symbols`` already
carries: ``calls`` (receiver-qualified, deduplicated), ``bindings``
(var/param/field → declared type), and the decorator allowlists the render
layer itself trusts (``hologram.symbols.ROUTE_DECORATORS`` /
``MARKER_DECORATORS`` / ``WIRED_DECORATORS``).

Method (one compact chain fact per entrypoint symbol):

1. **Entrypoint** — a non-type, non-const symbol carrying an entrypoint
   decorator: any route decorator (Spring/JAX-RS/NestJS/ASP.NET/actix/Flask
   spellings), any wired decorator (framework- or model-invoked: ``Bean``,
   ``Tool``, ``McpTool``, stereotypes, lifecycle callbacks), plus the
   framework markers ``Scheduled``/``EventListener``/``KafkaListener``.
   Route entries render as ``VERB /combined/path Container.method`` (class
   level ``@RequestMapping`` prefix + method path); wired/marker entries as
   ``@Base Container.method``.
2. **Handler hop** — resolve the entrypoint's calls: a receiver call
   ``recv.m`` resolves through ``bindings[recv]`` (last generic segment) to
   type ``T`` and the unique-ish method ``(T, m)``; a bare call resolves
   against the entrypoint's own container. Candidates are ranked
   repository-ish-first, then by ``(file, line, name)`` — deterministic.
3. **Repository hop** — the same resolution one level deeper from the best
   handler. "Repository-ish" is a documented prototype heuristic: a type or
   container name ending in Repo/Repository/Dao/Store/Service/Client/
   Engine/Gateway/Mapper/Api.

Depth is capped at two hops so the fact stays one line; this is a
measurement prototype, not a call-graph product.

MEASURED coverage loss (feeds the report's failure-cases section, computed
by :func:`string_route_coverage_facts` and :func:`language_dead_notes`):

* **String-path route registries** (Angular-style
  ``const routes: Routes = [{ path: '…', component: X }]``) carry no
  decorators at all, so the decorator pass sees *nothing*. The prototype
  detects them via the TS route_entries-style const signature the extractor
  already emits (``routes=/users→UserListComponent,…``) and emits one
  ``flow-coverage`` fact per registry with measured entry counts and the
  per-file decorator-entrypoint count — numbers, not assertions.
* **Dynamic languages are language-dead here.** Ruby/PHP/Lua/Bash come from
  narrow scanners whose ``bindings`` are empty or partial, so receiver
  resolution (step 2) is unavailable — chains can only ever be bare
  same-container calls there. :func:`language_dead_notes` measures this per
  corpus (callable symbols vs symbols carrying bindings) and returns one
  note per dead language; the report's failure-cases section consumes them.
  (On this repo's fixtures Ruby/Lua/Bash measure zero bindings; PHP's narrow
  scanner does emit some, which is exactly why the note is computed, not
  asserted.)

Determinism: ``facts.sort_facts`` total order; every candidate list is
sorted before selection; no set iteration, no timestamps. Imports:
``facts``, stdlib, and the hologram public API only — no cross-prototype
imports.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (str(_HERE), str(_HERE.parents[1])):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from facts import make_fact, sort_facts  # noqa: E402
from hologram import TYPE_KINDS  # noqa: E402
from hologram.symbols import ROUTE_DECORATORS, WIRED_DECORATORS  # noqa: E402

#: Framework-invoked markers beyond ROUTE/WIRED that still mean "an entry
#: point something else calls". ``hologram.symbols.MARKER_DECORATORS`` is
#: deliberately NOT imported: it mostly holds render-only markers
#: (property/staticmethod/fixture/...), and this explicit list names exactly
#: the invocation markers a chain can start from.
_ENTRY_MARKERS = frozenset({
    "Scheduled", "EventListener", "KafkaListener", "PostConstruct",
    "PreDestroy",
})

_ENTRY_NAMES = (frozenset(ROUTE_DECORATORS) | frozenset(WIRED_DECORATORS)
                | _ENTRY_MARKERS)

#: "Repository-ish" heuristic (documented prototype-grade, see module
#: docstring step 3).
_REPOISH_RE = re.compile(
    r"(Repo|Repository|Dao|Store|Service|Client|Engine|Gateway|Mapper|Api)$")

_PATH_ARG_RE = re.compile(r'"([^"]*)"')

#: The extractor's route_entries-style const signature: ``name=/a→X,/b→Y``.
_ROUTE_REGISTRY_RE = re.compile(r"^(\w+)=(/[^,]*→\S+(?:,.+)?)$")

#: Languages whose extractors are narrow scanners with (near-)absent type
#: bindings — the measured dead zone for receiver resolution.
DYNAMIC_NARROW_LANGS = ("ruby", "php", "lua", "bash")


def _base(decor: str) -> str:
    return decor.split("(", 1)[0].strip()


def _entry_bases(sym) -> list[str]:
    return sorted({_base(d) for d in sym.decorators} & _ENTRY_NAMES)


def _is_callable(sym) -> bool:
    return sym.kind not in TYPE_KINDS and sym.kind != "const"


class _Index:
    """Symbol lookups for CFG-lite resolution (built once per corpus)."""

    def __init__(self, symbols):
        self.methods: dict[tuple[str, str], list] = {}
        self.classes: dict[tuple[str, str], list] = {}
        for sym in symbols:
            if sym.container and _is_callable(sym):
                self.methods.setdefault((sym.container, sym.name),
                                        []).append(sym)
            elif sym.kind in TYPE_KINDS:
                self.classes.setdefault((sym.file, sym.name), []).append(sym)

    def class_for(self, sym):
        cands = self.classes.get((sym.file, sym.container or ""), [])
        return sorted(cands, key=lambda s: s.line)[0] if cands else None

    def targets(self, sym) -> list:
        """Resolved project-method targets of one symbol's calls, in call
        order, deduplicated."""
        out: list = []
        seen: set[tuple[str, str]] = set()
        for call in sym.calls:
            recv, _, meth = call.rpartition(".")
            if recv:
                typ = sym.bindings.get(recv)
                if not typ:
                    continue  # unresolved receiver — no bindings, no hop
                typ = typ.rsplit(".", 1)[-1]  # last generic segment
            else:
                meth = call
                typ = sym.container  # bare call: same-class method
            if not typ or not meth:
                continue
            cands = self.methods.get((typ, meth))
            if not cands:
                continue
            best = sorted(cands, key=lambda s: (s.file, s.line, s.name))[0]
            key = (best.file, best.line, best.name)
            if key not in seen:
                seen.add(key)
                out.append(best)
        return out


def _rank(targets: list) -> list:
    """Repository-ish targets first, then deterministic (file, line, name)."""
    return sorted(targets, key=lambda s: (
        0 if _REPOISH_RE.search(s.container or s.name) else 1,
        s.file, s.line, s.name))


def _route_head(entry, index: _Index) -> str | None:
    """``VERB /combined/path`` for a route-annotated entrypoint, else None."""
    route_decs = [d for d in entry.decorators if _base(d) in ROUTE_DECORATORS]
    if not route_decs:
        return None
    verb = None
    paths: list[str] = []
    cls = index.class_for(entry)
    if cls is not None:
        for decor in cls.decorators:
            base = _base(decor)
            if base in ROUTE_DECORATORS:
                verb = verb or ROUTE_DECORATORS[base]
                match = _PATH_ARG_RE.search(decor)
                if match and base not in ("Controller", "RestController"):
                    paths.append(match.group(1))
    for decor in sorted(route_decs):
        base = _base(decor)
        verb = verb or ROUTE_DECORATORS[base]
        match = _PATH_ARG_RE.search(decor)
        if match:
            paths.append(match.group(1))
    joined = "/".join(p.strip("/") for p in paths if p.strip("/"))
    return f"{verb or 'ROUTE'}" + (f" /{joined}" if joined else "")


def _entry_label(entry, index: _Index) -> str:
    qualified = f"{entry.container}.{entry.name}" if entry.container \
        else entry.name
    head = _route_head(entry, index)
    if head is not None:
        return f"{head} {qualified}"
    bases = _entry_bases(entry)
    return f"@{bases[0]} {qualified}" if bases else qualified


def _chain_facts(symbols) -> list[dict]:
    index = _Index(symbols)
    out: list[dict] = []
    for sym in symbols:  # deterministic scan order; sort_facts re-sorts
        if not _is_callable(sym) or not _entry_bases(sym):
            continue
        label = _entry_label(sym, index)
        hop1 = _rank(index.targets(sym))
        if hop1:
            best = hop1[0]
            label += f" -> {best.container}.{best.name}"
            hop2 = _rank(index.targets(best))
            if hop2 and (hop2[0].container, hop2[0].name) != (
                    best.container, best.name):
                label += f" -> {hop2[0].container}.{hop2[0].name}"
        out.append(make_fact("flow", sym.file, sym.line,
                             f"flow: {label}"))
    return out


def string_route_coverage_facts(symbols) -> list[dict]:
    """MEASURED coverage loss for decorator-less string-path route registries
    (Angular-style ``routes`` arrays). One ``flow-coverage`` fact per
    registry const with counted entries and the file's decorator-entrypoint
    count — evidence for the report, not an assertion."""
    entry_files: dict[str, int] = {}
    for sym in symbols:
        if _is_callable(sym) and _entry_bases(sym):
            entry_files[sym.file] = entry_files.get(sym.file, 0) + 1
    out: list[dict] = []
    for sym in symbols:
        match = _ROUTE_REGISTRY_RE.match(sym.signature)
        if sym.kind != "const" or not match:
            continue
        entries = match.group(2).split(",")
        out.append(make_fact(
            "flow-coverage", sym.file, sym.line,
            f"flow-coverage: string-route registry '{sym.name}' at "
            f"{sym.file}:{sym.line} carries {len(entries)} path→component "
            f"entries; decorator entrypoints in this file: "
            f"{entry_files.get(sym.file, 0)} — measured miss: the "
            f"decorator pass sees none of these routes"))
    return out


def language_dead_notes(ctx) -> list[str]:
    """Prototype-computed notes for the report's failure-cases section:
    which dynamic narrow-scanner languages in this corpus are dead to
    receiver resolution, measured from bindings coverage."""
    stats: dict[str, list[int]] = {}
    for sym in ctx.symbols:
        if sym.lang not in DYNAMIC_NARROW_LANGS or not _is_callable(sym):
            continue
        row = stats.setdefault(sym.lang, [0, 0])
        row[0] += 1
        if sym.bindings:
            row[1] += 1
    notes: list[str] = []
    for lang in sorted(stats):
        callables, with_bindings = stats[lang]
        if callables and with_bindings == 0:
            notes.append(
                f"flow: receiver resolution unavailable for {lang}: "
                f"{callables} callable symbols, 0 carry type bindings "
                f"(narrow scanner) — entry→handler chains are "
                f"language-dead here; only bare same-container calls "
                f"resolve")
    return notes


class FlowsProto:
    """Registers as ``flows`` in ``harness.PROTOTYPES``."""

    name = "flows"

    def collect_facts(self, ctx) -> list[dict]:
        facts = _chain_facts(ctx.symbols)
        facts += string_route_coverage_facts(ctx.symbols)
        return sort_facts(facts)


PROTO = FlowsProto()