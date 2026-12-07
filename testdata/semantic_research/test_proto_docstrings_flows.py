"""Demonstration tests for the t3 prototypes (docstring mining, CFG-lite
flows). Scope: schema shape and golden facts only — never exact global
counts (a prototype's value is measured by the harness grid, not pinned
here, and fixture corpora may legitimately grow).

Golden cases per the task contract:

* proto_docstrings: pymini/app.py 'Order pricing entry point.' and
  pymini/models.py 'Domain models for the mini shop.'; license/author
  stripping; grammar-gated languages degrade to zero facts without crashing.
* proto_flows: a chain rooted at polyglot/Sample.kt's @GetMapping (skipped
  without the kotlin grammar); the webmini/app.routes.ts string-route case
  MEASURED (a flow-coverage fact with counted entries, not a silent skip);
  prototype-computed language-dead notes for the report's failure cases.
* Real corpora (t8): skip-guarded goldens on spring-ai-examples.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
for _p in (str(REPO_ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import facts  # noqa: E402
import harness  # noqa: E402
import hologram  # noqa: E402
import proto_docstrings  # noqa: E402
import proto_flows  # noqa: E402

_DOCSTRINGS = proto_docstrings.PROTO
_FLOWS = proto_flows.PROTO


def _ctx(label: str):
    return harness.gather_ctx(label)


def _make_ctx(root: Path):
    """A Ctx over an ad-hoc root (for temp fixtures; the scan takes the
    denylist-pruned walk branch outside a git repo)."""
    files, symbols, file_tokens, usage_tokens, _state = (
        harness._gather(root))
    return harness.Ctx(root=root, files=files, symbols=symbols,
                       file_tokens=file_tokens, usage_tokens=usage_tokens)


def _facts_for(proto, ctx):
    out = list(proto.collect_facts(ctx))
    # Schema freeze + determinism: every fact carries exactly FACT_KEYS and
    # the emitted list is already in the frozen total order.
    for fact in out:
        assert set(fact) == set(facts.FACT_KEYS), fact
    assert out == facts.sort_facts(out)
    return out


class TestDocstringGoldens(unittest.TestCase):
    def test_pymini_module_docstrings(self):
        found = {(f["file"], f["text"])
                 for f in _facts_for(_DOCSTRINGS, _ctx("pymini"))}
        self.assertIn(("app.py", "Order pricing entry point."), found)
        self.assertIn(("models.py", "Domain models for the mini shop."),
                      found)

    def test_every_fact_is_a_docstring_kind(self):
        for fact in _facts_for(_DOCSTRINGS, _ctx("pymini")):
            self.assertEqual(fact["kind"], "docstring")


@unittest.skipUnless(hologram.has_parser("java"), "no java grammar")
class TestLicenseAndAuthorStripping(unittest.TestCase):
    """The documented strip rule: license headers, @author tags, and
    tag-only Javadoc earn no facts; real prose survives."""

    JAVA = (
        "/**\n"
        " * Copyright 2024 Acme Corp. All rights reserved.\n"
        " * Licensed under the Apache License, Version 2.0.\n"
        " */\n"
        "/**\n"
        " * @author Jane Doe\n"
        " */\n"
        "/**\n"
        " * Computes the widget total.\n"
        " */\n"
        "class Widget {\n"
        "    // just a private note\n"
        "    int total() { return 0; }\n"
        "}\n")

    def test_license_author_headers_yield_nothing_prose_survives(self):
        with tempfile.TemporaryDirectory(prefix="proto-doc-strip-") as tmp:
            root = Path(tmp)
            (root / "Widget.java").write_text(self.JAVA, encoding="utf-8")
            collected = _facts_for(_DOCSTRINGS, _make_ctx(root))
        texts = [f["text"] for f in collected]
        self.assertIn("Computes the widget total.", texts)
        for text in texts:
            for needle in ("Copyright", "Acme", "Jane Doe", "@author",
                           "note"):
                self.assertNotIn(needle, text)


@unittest.skipUnless(hologram.has_parser("java"), "no java grammar")
class TestTreeSitterDocComments(unittest.TestCase):
    def test_javadoc_first_sentence_fact(self):
        source = ("/**\n"
                  " * Sums two numbers.\n"
                  " * @param a the first addend\n"
                  " */\n"
                  "int add(int a, int b) { return a + b; }\n")
        with tempfile.TemporaryDirectory(prefix="proto-doc-ts-") as tmp:
            root = Path(tmp)
            (root / "Math.java").write_text(source, encoding="utf-8")
            collected = _facts_for(_DOCSTRINGS, _make_ctx(root))
        self.assertEqual([f["text"] for f in collected],
                         ["Sums two numbers."])
        self.assertEqual(collected[0]["file"], "Math.java")


class TestGracefulDegradation(unittest.TestCase):
    """Grammar-less interpreter: non-Python languages yield zero facts,
    Python docstrings still work, and nothing raises."""

    def test_no_grammars_no_non_python_facts_no_crash(self):
        ctx = _ctx("polyglot")
        saved = dict(hologram._PARSERS)
        try:
            for lang in list(hologram._PARSERS):
                hologram._PARSERS[lang] = None
            collected = _facts_for(_DOCSTRINGS, ctx)
        finally:
            hologram._PARSERS.clear()
            hologram._PARSERS.update(saved)
        for fact in collected:
            self.assertTrue(fact["file"].endswith(".py"),
                            f"non-Python fact leaked without a grammar: "
                            f"{fact}")
        # The same collection WITH grammars must not have crashed either —
        # pymini proves the Python path is grammar-independent.
        py = _facts_for(_DOCSTRINGS, _ctx("pymini"))
        self.assertTrue(any(f["file"] == "app.py" for f in py))


class TestFlowGoldenKotlin(unittest.TestCase):
    """C2(a): a chain rooted at polyglot/Sample.kt's @GetMapping with
    constructor DI (svc: PricingEngine)."""

    @unittest.skipUnless(hologram.has_parser("kotlin"),
                         "no kotlin grammar")
    def test_route_chain_rooted_at_getmapping(self):
        collected = _facts_for(_FLOWS, _ctx("polyglot"))
        chains = [f["text"] for f in collected
                  if f["kind"] == "flow" and f["file"] == "Sample.kt"]
        rooted = [t for t in chains
                  if "OrderController.find" in t and "PricingEngine.quote" in t]
        self.assertEqual(len(rooted), 1, chains)
        # The route head synthesizes class @RequestMapping prefix + the
        # method's @GetMapping path; the repository-ish hops follow.
        self.assertIn("GET /api/orders/{id}", rooted[0])
        self.assertIn("-> PricingEngine.quote", rooted[0])


class TestWebminiMeasuredCoverageLoss(unittest.TestCase):
    """C2(b): the string-path routes array is MEASURED — a flow-coverage
    fact with counted entries, never a silent skip."""

    def test_string_route_registry_measured(self):
        collected = _facts_for(_FLOWS, _ctx("webmini"))
        coverage = [f for f in collected if f["kind"] == "flow-coverage"]
        self.assertTrue(coverage,
                        "webmini string-route case must be measured, not "
                        "silently skipped")
        fact = next(f for f in coverage if f["file"] == "app.routes.ts")
        self.assertIn("string-route registry 'routes'", fact["text"])
        self.assertIn("2 path→component entries", fact["text"])
        self.assertIn("measured miss", fact["text"])
        # The decorator pass really does see zero entrypoints in that file:
        # the measurement is of a real gap, not a phantom one.
        self.assertIn("decorator entrypoints in this file: 0", fact["text"])


class TestLanguageDeadNotes(unittest.TestCase):
    """The report's failure-cases feed: receiver resolution is measured
    dead in the dynamic narrow-scanner languages of the fixture corpus."""

    def test_notes_for_binding_less_dynamic_languages(self):
        notes = proto_flows.language_dead_notes(_ctx("polyglot"))
        langs = {n.split(" for ")[1].split(":")[0] for n in notes}
        self.assertIn("ruby", langs)
        for note in notes:
            self.assertIn("receiver resolution unavailable", note)
            self.assertIn("0 carry type bindings", note)


class TestRegistration(unittest.TestCase):
    """C3: both prototypes registered under the t1 contract; rows carry the
    full 9-key schema."""

    def test_registry_contains_both_prototypes(self):
        names = {p.name for p in harness.PROTOTYPES}
        self.assertIn("docstrings", names)
        self.assertIn("flows", names)

    def test_rows_carry_the_full_row_schema(self):
        rows = harness.build_rows(
            prototypes=harness.PROTOTYPES,
            corpora={"pymini": harness.CORPORA["pymini"]},
            profiles={"default": harness.PROFILES["default"]})
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(set(row), set(harness.ROW_KEYS))


@unittest.skipUnless(
    harness.CORPORA.get("spring-ai-examples", Path("/nonexistent")).is_dir(),
    "spring-ai-examples corpus not present on this machine")
class TestRealCorpusSpringAiExamples(unittest.TestCase):
    """C5: both prototypes exercised on the real spring-ai-examples corpus
    (skip-guarded when the t8 corpora root is missing)."""

    def test_flows_finds_a_realistic_entry_handler_chain(self):
        collected = _facts_for(_FLOWS, _ctx("spring-ai-examples"))
        chains = [f["text"] for f in collected if f["kind"] == "flow"]
        self.assertTrue(any(" -> " in t for t in chains),
                        "expected at least one entry→handler chain")
        self.assertTrue(
            any("Application.cli -> ReflectionAgent.run" in t
                for t in chains),
            chains[:5])

    def test_docstrings_mines_javadoc(self):
        collected = _facts_for(_DOCSTRINGS, _ctx("spring-ai-examples"))
        texts = [f["text"] for f in collected]
        self.assertTrue(texts, "expected Javadoc first-sentence facts")
        self.assertTrue(any(
            "Complete method for usernames" in t for t in texts),
            texts[:5])
        for text in texts:
            self.assertNotIn("Copyright", text)


if __name__ == "__main__":
    unittest.main()