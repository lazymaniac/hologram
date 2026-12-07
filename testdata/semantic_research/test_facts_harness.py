"""Tests for the frozen fact schema (facts.py) and the harness contract."""

from __future__ import annotations

import json
import random
import subprocess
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

_HARNESS = str(HERE / "harness.py")


def _run_harness(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, _HARNESS, *args],
                          capture_output=True, cwd=str(REPO_ROOT))


class _StubProto:
    """Finished-prototype stand-in: name + collect_facts(ctx) -> facts."""

    def __init__(self, name: str, facts_for_ctx):
        self.name = name
        self._facts = facts_for_ctx

    def collect_facts(self, ctx):
        return list(self._facts)


def _sample_facts():
    return [
        facts.make_fact("entity", "z.py", 2, "class Z: ..."),
        facts.make_fact("entity", "a.py", 1, "class A: ..."),
        facts.make_fact("flow", "a.py", 9, "A.run() -> Z"),
    ]


class TestFactSchema(unittest.TestCase):
    def test_make_fact_has_exactly_the_frozen_keys(self):
        fact = facts.make_fact("entity", "a.py", 3, "class A: ...")
        self.assertEqual(set(fact), {"kind", "file", "line", "text", "tokens"})
        self.assertEqual(set(fact), set(facts.FACT_KEYS))
        self.assertIsInstance(fact["line"], int)
        self.assertEqual(fact["tokens"], hologram.render.estimate_tokens(
            fact["text"]))

    def test_sort_facts_converges_from_shuffled_input(self):
        canonical = facts.sort_facts(_sample_facts())
        self.assertEqual([f["text"] for f in canonical], [
            "class A: ...",           # kind 'entity' < 'flow'; a.py before z.py
            "class Z: ...",
            "A.run() -> Z",
        ])
        rng = random.Random(1234)
        for _ in range(20):
            shuffled = _sample_facts()
            rng.shuffle(shuffled)
            self.assertEqual(facts.sort_facts(shuffled), canonical)

    def test_render_snippet_is_the_single_measured_format(self):
        # The harness delta must equal estimate_tokens(baseline + "\n" +
        # snippet) - estimate_tokens(baseline) for the *same* snippet text.
        baseline = "map\n" + "x" * 400
        sample = _sample_facts()
        snippet = facts.render_snippet(sample)
        self.assertEqual(snippet, "\n".join([
            "class A: ...", "class Z: ...", "A.run() -> Z"]))
        row = harness.make_row("p", "c", "default", baseline, sample)
        self.assertIsNotNone(row)
        expected_delta = (
            hologram.render.estimate_tokens(baseline + "\n" + snippet)
            - hologram.render.estimate_tokens(baseline))
        self.assertEqual(row["delta_tokens"], expected_delta)
        # Order-independence: a shuffled input renders the identical snippet.
        self.assertEqual(facts.render_snippet(list(reversed(sample))), snippet)
        self.assertEqual(facts.render_snippet([]), "")

    def test_count_tokens_delegates_to_estimate_tokens(self):
        for text in ("", "a", "abcd", "abcde", "x" * 1001):
            self.assertEqual(facts.count_tokens(text),
                             hologram.render.estimate_tokens(text))
        # ceil(chars / 4), not floor and not a tokenizer.
        self.assertEqual(facts.count_tokens("abcd"), 1)
        self.assertEqual(facts.count_tokens("abcde"), 2)

    def test_run_emits_valid_json_and_empty_registry_still_yields_empty(self):
        proc = _run_harness()
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        rows = json.loads(proc.stdout.decode())
        self.assertIsInstance(rows, list)  # stdout stays pure JSON
        # Rows carry exactly the 9-key schema even with prototypes
        # registered; an explicitly empty registry is still the empty grid —
        # the CLI's output is non-empty only because entries exist.
        for row in rows:
            self.assertEqual(set(row), set(harness.ROW_KEYS))
        self.assertEqual(harness.build_rows(prototypes=[]), [])


class TestHarnessRows(unittest.TestCase):
    def test_row_keys_ordering_and_na_omission(self):
        proto_a = _StubProto("alpha", [facts.make_fact("entity", "a.py", 1,
                                                       "class A: ...")])
        proto_b = _StubProto("beta", [facts.make_fact("flow", "a.py", 2,
                                                      "A.run()")])
        proto_empty = _StubProto("gamma", [])  # n/a cell, must be omitted
        corpora = {"pymini": harness.CORPORA["pymini"]}
        rows = harness.build_rows(
            prototypes=[proto_empty, proto_b, proto_a], corpora=corpora)
        for row in rows:
            self.assertEqual(set(row), set(harness.ROW_KEYS))
            self.assertEqual(len(row), 9)
        self.assertEqual(
            [(r["proto"], r["corpus"], r["profile"]) for r in rows],
            [("alpha", "pymini", "all"), ("alpha", "pymini", "default"),
             ("beta", "pymini", "all"), ("beta", "pymini", "default")])
        # n/a policy: 'gamma' has no facts, so it never appears — not zero-filled.
        self.assertNotIn("gamma", {r["proto"] for r in rows})

    def test_generator_prototype_measures_the_full_grid(self):
        # A generator prototype must not silently lose rows: collect_facts'
        # return value is materialized once per corpus, so every (corpus x
        # profile) cell still renders — the old raw-iterator storage let the
        # first profile pass exhaust the generator and the n/a-omit policy
        # would have hidden the missing rows.
        sample = _sample_facts()

        class _GenProto:
            name = "genproto"

            def collect_facts(self, ctx):
                return (f for f in sample)

        corpora = {"pymini": harness.CORPORA["pymini"]}
        rows = harness.build_rows(prototypes=[_GenProto()], corpora=corpora)
        self.assertEqual(
            [(r["proto"], r["corpus"], r["profile"]) for r in rows],
            [("genproto", "pymini", "all"), ("genproto", "pymini", "default")])
        self.assertTrue(all(r["n_facts"] == len(sample) for r in rows))

    def test_make_row_omits_empty_facts(self):
        self.assertIsNone(harness.make_row("p", "c", "default", "b", []))

    def test_incomplete_prototype_fails_loud(self):
        with self.assertRaises(harness.PrototypeError):
            harness.build_rows(prototypes=["not-a-prototype"])
        with self.assertRaises(harness.PrototypeError):
            harness.build_rows(prototypes=[object()])

    def test_shipped_registry_lists_the_finished_prototypes(self):
        # Registration is explicit: the shipped registry carries exactly the
        # finished prototypes — t2's domain-vocabulary/manifest-entrypoints
        # and t3's docstrings/flows — each exposing name + collect_facts.
        self.assertEqual(
            tuple(getattr(p, "name", None) for p in harness.PROTOTYPES),
            ("domain-vocabulary", "manifest-entrypoints", "docstrings",
             "flows"))


class TestDeterminism(unittest.TestCase):
    def test_two_runs_are_byte_identical(self):
        first = _run_harness()
        second = _run_harness()
        self.assertEqual(first.returncode, 0, first.stderr.decode())
        self.assertEqual(second.returncode, 0, second.stderr.decode())
        self.assertEqual(first.stdout, second.stdout)
        self.assertNotEqual(first.stdout, b"")  # stdout carries the JSON

    def test_self_check_exits_zero_with_valid_json(self):
        proc = _run_harness("--self-check")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertIn(b"self-check: OK", proc.stderr)
        json.loads(proc.stdout.decode())  # stdout stays pure JSON

    def test_self_check_with_out_flag_is_not_a_false_negative(self):
        # `--self-check --out PATH` used to fail: the forwarded --out sent the
        # child's bytes to PATH, so the temp comparison file never appeared.
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir) / "rows.json"
            proc = _run_harness("--self-check", "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr.decode())
            self.assertIn(b"self-check: OK", proc.stderr)
            json.loads(proc.stdout.decode())  # stdout stays pure JSON
            self.assertEqual(out.read_bytes(), proc.stdout)

    def test_abbreviated_out_flag_is_rejected_not_forwarded(self):
        # allow_abbrev=False: '--o PATH'/'--ou=PATH' must be rejected loudly
        # by argparse, never accepted as --out and then left in the forwarded
        # re-exec args (which once sent the child's bytes to the user path
        # while --self-check compared a temp file that never appeared).
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir) / "rows.json"
            for spell in ("--o", "--ou"):
                proc = _run_harness(spell, str(out))
                self.assertNotEqual(proc.returncode, 0)
                self.assertFalse(out.exists())
            proc = _run_harness("--ou=" + str(out))
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(out.exists())
            # The documented forms still work and stay byte-consistent.
            proc = _run_harness("--self-check", "--out", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr.decode())
            self.assertEqual(out.read_bytes(), proc.stdout)

    def test_stdout_is_pure_json_status_goes_to_stderr(self):
        proc = _run_harness()
        json.loads(proc.stdout.decode())  # whole stdout parses; no prose
        self.assertTrue(proc.stdout.endswith(b"\n"))
        self.assertNotIn(b"harness:", proc.stdout)


if __name__ == "__main__":
    unittest.main()