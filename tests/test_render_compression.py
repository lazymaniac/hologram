"""Round-trip, size, and determinism checks for render-layer compression."""

import random
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hologram
from hologram import build_digest
from hologram import render as render_mod
from hologram.gather import scan_files
from hologram.render import _factored_name_tokens

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REPO = Path(__file__).resolve().parents[1]
PYMINI = FIXTURES / "pymini"
JAVAMINI = FIXTURES / "javamini"
TSMINI = FIXTURES / "tsmini"
WEBMINI = FIXTURES / "webmini"
POLYGLOT = FIXTURES / "polyglot"

DEFAULT_FEATURES = hologram.DEFAULT_FEATURES
FULL_FEATURES = frozenset(hologram.FEATURE_NAMES)


def _legacy_factored_name_tokens(names, *, dedupe=True):
    """The pre-compression factoring used as the size reference."""
    ordered = list(dict.fromkeys(names)) if dedupe else list(names)

    def parts(value):
        return ((value.removesuffix("×0"), "×0")
                if value.endswith("×0") else (value, ""))

    candidate_indexes = {}
    for index, value in enumerate(ordered):
        base, marker = parts(value)
        for pos, char in enumerate(base):
            prefix = base[:pos + 1]
            if (char in render_mod._PRIVATE_SEPARATORS
                    and any(c not in render_mod._PRIVATE_SEPARATORS
                            for c in prefix)):
                candidate_indexes.setdefault(
                    (prefix, "", marker), []).append(index)
        for pos in range(1, len(base)):
            if (base[pos] in render_mod._PRIVATE_SEPARATORS
                    or (base[pos].isupper() and base[pos - 1].islower())):
                suffix = base[pos:]
                if any(c not in render_mod._PRIVATE_SEPARATORS
                       for c in suffix):
                    candidate_indexes.setdefault(
                        ("", suffix, marker), []).append(index)

    choices = []
    for (prefix, suffix, marker), indexes in candidate_indexes.items():
        runs = []
        for index in indexes:
            if not runs or index != runs[-1][-1] + 1:
                runs.append([index])
            else:
                runs[-1].append(index)
        for run in runs:
            if len(run) < 2:
                continue
            middles = []
            for index in run:
                base, _ = parts(ordered[index])
                end = len(base) - len(suffix) if suffix else len(base)
                middles.append(base[len(prefix):end])
            if not all(re.fullmatch(r"[\w$-]+", middle)
                       for middle in middles):
                continue
            compact = prefix + "{" + ",".join(middles) + "}" + suffix + marker
            plain = ",".join(ordered[index] for index in run)
            saving = len(plain.encode()) - len(compact.encode())
            if saving > 0:
                choices.append((saving, len(prefix) + len(suffix), run[0],
                                prefix, suffix, marker, tuple(run), compact))

    claimed = set()
    replacements = {}
    for _, _, first, prefix, suffix, marker, run, compact in sorted(
            choices,
            key=lambda item: (-item[0], -item[1], item[2], item[3],
                              item[4], item[5])):
        if any(index in claimed for index in run):
            continue
        claimed.update(run)
        replacements[first] = compact
    return [replacements.get(index, value)
            for index, value in enumerate(ordered)
            if index not in claimed or index in replacements]


def expand_factored_token(token):
    """Reconstruction rule for the brace notation: a factored token
    ``prefix{m1,...,mn}suffix[×0]`` expands to the n names formed by
    concatenating each middle at the brace position — an empty middle
    restores the bare base name (``X{,.m}`` → ``X``, ``X.m``)."""
    if "{" not in token:
        return [token]
    prefix, rest = token.split("{", 1)
    group, tail = rest.split("}", 1)
    marker = "×0" if tail.endswith("×0") else ""
    suffix = tail[:len(tail) - len(marker)]
    return [prefix + middle + suffix + marker
            for middle in group.split(",")]


def expand(tokens):
    return [name for token in tokens for name in expand_factored_token(token)]


def _corpus_parsers_available(root):
    """True when every tree-sitter language present in ``root``'s own scan
    has an installed parser — exactly the set ``build_digest`` will require
    for that corpus, so a grammar-less core-profile interpreter can skip the
    grammar-dependent corpora instead of erroring inside extraction."""
    grammar_langs = hologram.treesitter._GRAMMAR_MODULES
    langs = {hologram.detect_language(path)
             for path in scan_files(root)}
    langs = {lang for lang in langs if lang in grammar_langs}
    return all(hologram.has_parser(lang) for lang in langs)


needs_polyglot = unittest.skipUnless(
    _corpus_parsers_available(POLYGLOT),
    "polyglot fixture grammars not installed")


class EmptyMiddleFactoringTest(unittest.TestCase):
    def test_dotted_extension_joins_its_base_name(self):
        self.assertEqual(
            _factored_name_tokens(["PricingEngine", "PricingEngine.quote"]),
            ["PricingEngine{,.quote}"])
        self.assertEqual(
            _factored_name_tokens(
                ["PricingEngine", "PricingEngine.quote", "OrderId",
                 "Pricer.quote"]),
            ["PricingEngine{,.quote}", "OrderId", "Pricer.quote"])

    def test_dotted_siblings_keep_the_shorter_existing_factoring(self):
        # with no exact `Owner` name the plain dotted-prefix key already wins;
        # the merged key never displaces a strictly shorter existing form
        factored = _factored_name_tokens(["Owner.a", "Owner.b"])
        self.assertEqual(factored, ["Owner.{a,b}"])
        self.assertEqual(expand(factored), ["Owner.a", "Owner.b"])

    def test_readability_preference_still_wins(self):
        self.assertEqual(
            _factored_name_tokens(["foo.bar.baz", "foo.bar.qux"]),
            ["foo.bar.{baz,qux}"])
        self.assertEqual(
            _factored_name_tokens(["Sample.a.b", "Sample.c.d"]),
            ["Sample.a.b", "Sample.c.d"])

    def test_overlapping_dotted_group_keeps_greater_existing_savings(self):
        names = ["XxOwner", "LongOwner", "LongOwner.method", "Other.method"]
        self.assertEqual(_factored_name_tokens(names),
                         ["{Xx,Long}Owner", "{LongOwner,Other}.method"])

    def test_no_fire_when_not_strictly_shorter(self):
        # a two-member dotted run that does not shrink stays plain
        names = ["A.b", "A"]
        # compact `A{,.b}` (6) vs plain `A.b,A` (5): no factoring
        self.assertEqual(_factored_name_tokens(names), ["A.b", "A"])


class RoundTripTest(unittest.TestCase):
    def test_expansion_restores_original_names(self):
        cases = [
            ["PricingEngine", "PricingEngine.quote"],
            ["Owner", "Owner.a", "Owner.b"],
            ["_extract_java", "_extract_python", "_extract_typescript",
             "_helper"],
            ["_run_a", "_run_b", "_run_c", "AlphaTest", "BetaTest",
             "GammaTest", "EpsilonTest×0"],
            ["_business_rule_alpha×0", "_business_rule_beta×0",
             "_business_rule_gamma×0", "_business_rule_live"],
            ["load_spec", "save_spec", "drop_spec"],
        ]
        for names in cases:
            with self.subTest(names=names):
                factored = _factored_name_tokens(names)
                self.assertEqual(expand(factored),
                                 list(dict.fromkeys(names)))

    def test_seeded_fuzz_round_trips_and_never_lengthens(self):
        rng = random.Random(20240607)
        stems = ["test", "load", "save", "_extract", "Pricing", "Order",
                 "run", "spec", "helper", "A", "Xy"]
        joins = ["_", ".", "", "Test", "s"]
        markers = ["", "", "", "×0"]
        for _ in range(400):
            names = []
            for _ in range(rng.randint(2, 9)):
                name = rng.choice(stems)
                for _ in range(rng.randint(0, 2)):
                    name += rng.choice(joins) + rng.choice(stems)
                names.append(name + rng.choice(markers))
            factored = _factored_name_tokens(names)
            ordered = list(dict.fromkeys(names))
            with self.subTest(names=names):
                # byte-reversible: expansion is the exact original list
                self.assertEqual(expand(factored), ordered)
                # Count the separators that are emitted between tokens.
                self.assertLessEqual(
                    len(",".join(factored).encode()),
                    len(",".join(_legacy_factored_name_tokens(names)).encode()))

    def test_matches_legacy_factoring_without_dotted_runs(self):
        # the new notation must not perturb any input the old factoring could
        # already see: with no dotted names, outputs are byte-identical
        rng = random.Random(99)
        stems = ["test", "load", "save", "run", "spec", "helper", "Order"]
        joins = ["_", "", "Test", "s"]
        for _ in range(200):
            names = []
            for _ in range(rng.randint(2, 8)):
                name = rng.choice(stems)
                for _ in range(rng.randint(0, 2)):
                    name += rng.choice(joins) + rng.choice(stems)
                names.append(name)
            self.assertEqual(_factored_name_tokens(names),
                             _legacy_factored_name_tokens(names))


class SiblingLandmarkGroupingTest(unittest.TestCase):
    def test_consecutive_bare_leaves_group(self):
        leaves = [f"test_{name}" for name in
                  ("alpha", "beta", "gamma", "delta")]
        grouped = render_mod._group_sibling_landmarks(leaves)
        self.assertEqual(grouped, ["test_{alpha,beta,gamma,delta}"])
        self.assertEqual(expand(grouped), leaves)

    def test_helper_suffixed_leaf_pins_its_line_and_breaks_runs(self):
        leaves = ["test_a", "test_b:*,shared_fixture", "test_c", "test_d"]
        grouped = render_mod._group_sibling_landmarks(leaves)
        # the suffixed leaf keeps its own line and splits the runs around it;
        # each side groups only where the bare names strictly shrink
        self.assertEqual(grouped,
                         ["test_a", "test_b:*,shared_fixture", "test_{c,d}"])
        self.assertEqual(expand(grouped[:1] + grouped[2:]),
                         ["test_a", "test_c", "test_d"])

    def test_no_fire_without_a_strict_shrink(self):
        # `a_{b,c}` is exactly as long as `a_b,a_c`: nothing may change
        self.assertEqual(render_mod._group_sibling_landmarks(["a_b", "a_c"]),
                         ["a_b", "a_c"])
        # a lone leaf is never touched
        self.assertEqual(render_mod._group_sibling_landmarks(["solo"]),
                         ["solo"])

    def test_grouped_landmarks_keep_extensions_and_directory_boundaries(self):
        root = Path("repo")
        files = [root / "tests" / path for path in
                 ("api/test_alpha.py", "api/test_beta.py", "ui/test_alpha.py")]
        self.assertEqual(render_mod._test_index_lines(files, [], root),
                         ["? tests ·.py", " api", "  test_{alpha,beta}",
                          " ui", "  test_alpha"])


class NeverLengthensCorpusTest(unittest.TestCase):
    """Compare compressed digests with the same corpora before compression."""

    def _render_pair(self, root, features):
        compressed = build_digest(root, features=features)
        # the un-factored reference is the pre-compression pipeline: legacy
        # name factoring and no sibling-leaf grouping at all
        with mock.patch.object(render_mod, "_factored_name_tokens",
                               _legacy_factored_name_tokens), \
                mock.patch.object(render_mod, "_group_sibling_landmarks",
                                  lambda leaves: list(leaves)):
            plain = build_digest(root, features=features)
        return plain, compressed

    def test_fixture_corpora_are_never_lengthened(self):
        corpora = [PYMINI, JAVAMINI, TSMINI, WEBMINI, REPO]
        for root in corpora:
            if not _corpus_parsers_available(root):
                # grammar-dependent corpus on a grammar-less interpreter
                # (core profile): nothing renders, so nothing to compare;
                # the full profile installs every grammar and never skips
                continue
            for name, features in (("default", DEFAULT_FEATURES),
                                   ("full", FULL_FEATURES)):
                with self.subTest(corpus=root.name, profile=name):
                    plain, compressed = self._render_pair(root, features)
                    self.assertLessEqual(len(compressed.encode()),
                                         len(plain.encode()))

    @needs_polyglot
    def test_polyglot_corpus_is_never_lengthened(self):
        for name, features in (("default", DEFAULT_FEATURES),
                               ("full", FULL_FEATURES)):
            with self.subTest(profile=name):
                plain, compressed = self._render_pair(POLYGLOT, features)
                self.assertLessEqual(len(compressed.encode()),
                                     len(plain.encode()))

    @needs_polyglot
    def test_dotted_extension_fires_on_polyglot_full(self):
        # golden lock: the measured firing site of `X{,.m}`
        digest = build_digest(POLYGLOT, features=FULL_FEATURES)
        self.assertIn("PricingEngine{,.quote}", digest)


class DeterminismTest(unittest.TestCase):
    def test_same_sources_build_byte_identical_twice(self):
        for root, features in ((PYMINI, DEFAULT_FEATURES),
                               (PYMINI, FULL_FEATURES),
                               (REPO, DEFAULT_FEATURES)):
            if not _corpus_parsers_available(root):
                continue
            with self.subTest(corpus=root.name):
                first = build_digest(root, features=features)
                second = build_digest(root, features=features)
                self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
