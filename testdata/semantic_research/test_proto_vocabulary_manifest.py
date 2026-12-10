"""Demonstration tests for the t2 prototypes: domain vocabulary and manifest
entrypoints.

These tests lock the prototype contract (facts.py schema, sorted output,
determinism, no cross-prototype imports), the golden manifest facts
(``hologram = hologram.cli:run_cli`` from self's pyproject.toml; the real
Makefile targets from the polyglot fixture with the adversarial ``define``
template body excluded), the frozen n/a-omission policy (manifestless
corpora produce no facts), and the "does not pay on tiny corpora" evidence
for the vocabulary (asserted, not just claimed).

The real-corpus rows (spring-ai-examples, kafka-streams-examples,
angular-app) are exercised where the pinned corpora exist on this machine
and skip cleanly where they do not.
"""

from __future__ import annotations

import random
import sys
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
import proto_manifest  # noqa: E402
import proto_vocabulary  # noqa: E402

VALID_KINDS = {"domain", "entrypoint", "make-target"}

#: The frozen n/a-policy corpora for manifests: javamini has a pom.xml but
#: no pom reader is written; tsmini/webmini/pymini have no manifest at all.
MANIFESTLESS = ("javamini", "tsmini", "webmini", "pymini")


def _assert_facts_valid(case: unittest.TestCase, facts_list) -> None:
    for fact in facts_list:
        case.assertEqual(set(fact), set(facts.FACT_KEYS))
        case.assertIn(fact["kind"], VALID_KINDS)
        case.assertIsInstance(fact["line"], int)
        case.assertEqual(fact["tokens"],
                         hologram.render.estimate_tokens(fact["text"]))
    # Prototype contract: extract returns facts through facts.sort_facts.
    case.assertEqual(facts_list, facts.sort_facts(facts_list))


class TestProtoContract(unittest.TestCase):
    """Both prototypes are registered and obey the shared contract."""

    def test_registered_in_harness(self):
        names = [getattr(p, "name", None) for p in harness.PROTOTYPES]
        self.assertIn(proto_vocabulary.PROTOTYPE.name, names)
        self.assertIn(proto_manifest.PROTOTYPE.name, names)

    def test_no_cross_proto_or_harness_imports(self):
        # Contract: import only facts, stdlib, and hologram's public API.
        for mod in (proto_vocabulary, proto_manifest):
            source = (HERE / (mod.__name__ + ".py")).read_text(
                encoding="utf-8")
            other = ("proto_manifest" if mod.__name__ == "proto_vocabulary"
                     else "proto_vocabulary")
            self.assertNotIn("import harness", source)
            self.assertNotIn(other, source)

    def test_harness_rows_carry_the_full_nine_key_schema(self):
        rows = harness.build_rows(
            prototypes=harness.PROTOTYPES,
            corpora={"pymini": harness.CORPORA["pymini"],
                     "self": harness.CORPORA["self"]})
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(set(row), set(harness.ROW_KEYS))
            self.assertEqual(len(row), 9)


class TestProtoVocabulary(unittest.TestCase):
    def test_self_corpus_nonempty(self):
        ctx = harness.gather_ctx("self")
        result = proto_vocabulary.extract(ctx.root, ctx)
        self.assertGreater(len(result), 0)
        _assert_facts_valid(self, result)
        fact = result[0]
        self.assertEqual(fact["kind"], "domain")
        self.assertTrue(fact["text"].startswith("domain: "))
        terms = [t.strip() for t in
                 fact["text"][len("domain: "):].split(",")]
        self.assertGreater(len(terms), 5)  # a real sentence, not one word
        # None of the rendered terms is a stopword or a plumbing word.
        for term in terms:
            self.assertNotIn(term.lower(), proto_vocabulary._STOPWORDS)
            self.assertGreaterEqual(len(term), proto_vocabulary._MIN_TERM_LEN)

    def test_deterministic_ranking(self):
        # Shuffled dict insertion order (sets and dict order vary between
        # runs) must converge to the identical ranked list.
        ctx = harness.gather_ctx("self")
        first = proto_vocabulary.domain_terms(ctx.file_tokens,
                                              ctx.usage_tokens)
        items = list(ctx.file_tokens.items())
        random.Random(7).shuffle(items)
        second = proto_vocabulary.domain_terms(dict(items), ctx.usage_tokens)
        self.assertEqual(first, second)
        # The rendered domain line carries exactly this ranked list.
        rendered = proto_vocabulary.extract(ctx.root, ctx)
        self.assertEqual(
            first,
            [t.strip() for t in
             rendered[0]["text"][len("domain: "):].split(", ")])

    def test_small_corpus_near_zero(self):
        # The "does not pay on tiny corpora" evidence, asserted: pymini's
        # vocabulary is a trivial stub (at most a couple of terms), and the
        # two TypeScript fixtures produce NO facts at all — under the frozen
        # n/a policy those cells are omitted from the harness rows, so the
        # prototype costs them nothing.
        ctx = harness.gather_ctx("pymini")
        result = proto_vocabulary.extract(ctx.root, ctx)
        self.assertLessEqual(len(result), 1)  # at most the single domain line
        if result:
            terms = result[0]["text"][len("domain: "):].split(", ")
            self.assertLessEqual(len(terms), 2)  # trivial bound: <= 2 terms
        for label in ("tsmini", "webmini"):
            tiny = harness.gather_ctx(label)
            self.assertEqual(proto_vocabulary.extract(tiny.root, tiny), [],
                             f"{label} must pay nothing for vocabulary")


@unittest.skipUnless(hologram.has_parser("kotlin"),
                     "polyglot baseline digest needs tree-sitter")
class TestProtoManifest(unittest.TestCase):
    def test_pyproject_scripts_self(self):
        ctx = harness.gather_ctx("self")
        result = proto_manifest.extract(ctx.root, ctx)
        _assert_facts_valid(self, result)
        texts = [f["text"] for f in result]
        # Golden anchor: the shipped console script from [project.scripts].
        self.assertIn("entrypoint: hologram = hologram.cli:run_cli", texts)
        for fact in result:
            self.assertEqual(fact["file"], "pyproject.toml")
            self.assertEqual(fact["kind"], "entrypoint")

    def test_makefile_targets_polyglot(self):
        ctx = harness.gather_ctx("polyglot")
        result = proto_manifest.extract(ctx.root, ctx)
        _assert_facts_valid(self, result)
        make_facts = [f for f in result if f["kind"] == "make-target"]
        self.assertEqual(len(make_facts), 1)
        fact = make_facts[0]
        self.assertEqual(fact["file"], "Makefile")
        # The fixture's Makefile has real targets — every one must appear...
        listing = fact["text"][len("make targets: "):].split(", ")
        for target in ("deploy", "build", "prepare", "audit", "release",
                       "test", "lint", "_stage", "%.o"):
            self.assertIn(target, listing)
        # ...while the adversarial lines must NOT be reported as targets:
        # the define-template body (name and recipe text), variable names
        # from assignment lines, and the .PHONY special target.
        for forbidden in ("template", "NOT_A_PARAM", "echo", "ENV", "REGION",
                          "IMAGE", "FLAGS", "CC", "LOCKED", "PINNED",
                          ".PHONY", "CHANNEL"):
            self.assertNotIn(forbidden, listing)

    def test_makefile_scanner_unit_level(self):
        # Direct scanner checks: define bodies are skipped wholesale, even
        # when a body line contains a colon that could masquerade as a rule.
        text = (
            "VAR := a\n"
            "define tmpl\n"
            "\techo http://not:atarget\n"
            "endef\n"
            "real:\n"
            "\ttrue\n"
        )
        self.assertEqual(proto_manifest.makefile_targets(text),
                         [("real", 5)])

    def test_manifest_discovery_is_explicit_paths_never_globs(self):
        source = (HERE / "proto_manifest.py").read_text(encoding="utf-8")
        # No directory-walking APIs (the docstring's prose may say "glob").
        self.assertNotIn(".glob(", source)
        self.assertNotIn(".rglob(", source)
        self.assertNotIn("glob.glob", source)
        known_labels = set(harness.CORPORA) | set(harness.REAL_CORPORA_LABELS)
        for label, paths in proto_manifest.MANIFEST_PATHS.items():
            self.assertIsInstance(paths, tuple)
            self.assertIn(label, known_labels | {"self"})
            for rel in paths:
                self.assertFalse(Path(rel).is_absolute())
                for ch in "*?[":
                    self.assertNotIn(ch, rel)
                self.assertIn(rel, ("pyproject.toml", "package.json",
                                    "Makefile"))

    def test_manifestless_corpora_omit_cells(self):
        # Frozen n/a policy: no pom reader, no manifests — extract returns
        # [] for every declared manifestless corpus, so the harness omits
        # those cells instead of zero-filling them.
        for label in MANIFESTLESS:
            ctx = harness.gather_ctx(label)
            self.assertEqual(
                proto_manifest.extract(ctx.root, ctx), [],
                f"{label} has no manifest reader; the cell must be omitted")
            self.assertNotIn(label, proto_manifest.MANIFEST_PATHS)


@unittest.skipUnless("spring-ai-examples" in harness.CORPORA,
                     "spring-ai-examples corpus not present")
class TestRealCorpusVocabulary(unittest.TestCase):
    def test_java_corpora_yield_nontrivial_domain_vocabulary(self):
        for label in ("spring-ai-examples", "kafka-streams-examples"):
            with self.subTest(label=label):
                ctx = harness.gather_ctx(label)
                result = proto_vocabulary.extract(ctx.root, ctx)
                self.assertEqual(len(result), 1)
                _assert_facts_valid(self, result)
                terms = result[0]["text"][len("domain: "):].split(", ")
                # Non-trivial: a real vocabulary, not a stub.
                self.assertGreaterEqual(len(terms), 8)
                joined = " ".join(terms).lower()
                self.assertNotIn("import", joined)
                self.assertNotIn("return", joined)


@unittest.skipUnless("angular-app" in harness.CORPORA,
                     "angular-app corpus not present")
class TestRealCorpusManifest(unittest.TestCase):
    def test_package_json_scripts_from_angular_app(self):
        ctx = harness.gather_ctx("angular-app")
        result = proto_manifest.extract(ctx.root, ctx)
        _assert_facts_valid(self, result)
        texts = [f["text"] for f in result]
        # Golden anchor from the pinned angular-app package.json scripts.
        self.assertIn("entrypoint: start = ng serve", texts)
        self.assertIn("entrypoint: build = ng build", texts)
        for fact in result:
            self.assertEqual(fact["file"], "package.json")
            self.assertEqual(fact["kind"], "entrypoint")


if __name__ == "__main__":
    unittest.main()