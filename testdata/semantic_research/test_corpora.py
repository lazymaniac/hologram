"""Real-corpora wiring tests: corpora.json <-> harness.CORPORA consistency,
skip-when-missing behavior, and the privacy contract.

The corpora copies live outside the repo checkout under
``$SEMANTIC_RESEARCH_CORPORA`` (default ``~/workspace/semantic-research-corpora``),
so tests that need the actual trees skip cleanly when they are absent —
the harness contract is that a missing root produces no row and no crash.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
for _p in (str(REPO_ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import harness  # noqa: E402

CORPORA_JSON = HERE / "corpora.json"
# Built by concatenation on purpose: the privacy contract is that no
# committed file spells out the private material's names, and this test is a
# committed file.
FORBIDDEN = ("private-hologram-" + "benchmark", "benchmark-" + "private")
COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
MANIFEST_SHA_RE = re.compile(r"^[0-9a-f]{64}$")

_HARNESS = str(HERE / "harness.py")


def _load() -> dict:
    return json.loads(CORPORA_JSON.read_text(encoding="utf-8"))


class CorporaJsonTest(unittest.TestCase):
    """corpora.json records label, source, pin, acquisition, baseline sizes."""

    def setUp(self):
        self.doc = _load()
        self.entries = {e["label"]: e for e in self.doc["corpora"]}

    def test_labels_match_harness_registry(self):
        self.assertEqual(set(self.entries), set(harness.REAL_CORPORA_LABELS))

    def test_entries_have_required_fields(self):
        for label, e in self.entries.items():
            with self.subTest(label=label):
                for key in ("label", "source", "pin", "pin_kind",
                            "acquisition", "baseline_tokens"):
                    self.assertIn(key, e, f"{label} missing {key}")
                self.assertTrue(e["acquisition"].strip())
                self.assertIsInstance(e["baseline_tokens"], dict)
                for profile in ("default", "all"):
                    self.assertGreater(e["baseline_tokens"][profile], 0)

    def test_pins_are_well_formed(self):
        for label, e in self.entries.items():
            with self.subTest(label=label):
                self.assertTrue(
                    COMMIT_SHA_RE.match(e["pin"])
                    or MANIFEST_SHA_RE.match(e["pin"]),
                    f"{label}: pin is neither a commit sha nor a manifest sha")

    def test_feasibility_baselines(self):
        # The numbers from the feasibility runs (C3).
        self.assertEqual(self.entries["spring-ai-examples"]["baseline_tokens"]["all"], 4840)
        self.assertEqual(self.entries["kafka-streams-examples"]["baseline_tokens"]["all"], 5185)

    def test_no_private_references_in_json(self):
        text = CORPORA_JSON.read_text(encoding="utf-8")
        for needle in FORBIDDEN:
            self.assertNotIn(needle, text)


class CorporaResolutionTest(unittest.TestCase):
    """CORPORA resolution: present roots resolve, missing roots skip."""

    def test_current_map_matches_root_on_this_machine(self):
        root = harness.corpora_root()
        for label in harness.REAL_CORPORA_LABELS:
            path = root / label
            if path.is_dir():
                self.assertEqual(harness.CORPORA.get(label), path)
            else:
                self.assertNotIn(label, harness.CORPORA)

    def test_missing_root_skipped_with_note_and_no_crash(self):
        with tempfile.TemporaryDirectory(prefix="corpora-missing-") as tmp:
            absent = Path(tmp) / "does-not-exist"
            buf = io.StringIO()
            with redirect_stderr(buf):
                corpora = harness.resolve_corpora(absent)
            for label in harness.REAL_CORPORA_LABELS:
                self.assertNotIn(label, corpora)
                note = buf.getvalue()
                self.assertIn(label, note)
            self.assertNotIn("Traceback", buf.getvalue())
            # Fixture labels are unaffected by the corpora root.
            for label in ("javamini", "pymini", "tsmini", "webmini",
                          "polyglot", "self"):
                self.assertIn(label, corpora)

    def test_present_root_resolves_per_label(self):
        with tempfile.TemporaryDirectory(prefix="corpora-present-") as tmp:
            base = Path(tmp) / "corpora"
            (base / "angular-app").mkdir(parents=True)
            buf = io.StringIO()
            with redirect_stderr(buf):
                corpora = harness.resolve_corpora(base)
            self.assertEqual(corpora["angular-app"], base / "angular-app")
            for label in ("spring-ai-examples", "kafka-streams-examples"):
                self.assertNotIn(label, corpora)
                self.assertIn(label, buf.getvalue())

    def test_cli_missing_root_exits_zero_with_label_only_output(self):
        with tempfile.TemporaryDirectory(prefix="corpora-cli-") as tmp:
            absent = str(Path(tmp) / "no-corpora-here")
            env = dict(os.environ, **{harness.CORPORA_ENV_VAR: absent})
            proc = subprocess.run([sys.executable, _HARNESS],
                                  capture_output=True, cwd=str(REPO_ROOT),
                                  env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode())
            # Stdout stays pure JSON; with prototypes registered (t2 and
            # t3) and the corpora root absent, runs still produce rows for
            # the fixture corpora, but never for a missing real-corpus
            # label. The privacy and skip contracts are unchanged — rows
            # carry labels only, never filesystem paths.
            rows = json.loads(proc.stdout.decode())
            self.assertIsInstance(rows, list)
            for row in rows:
                self.assertEqual(set(row), set(harness.ROW_KEYS))
                self.assertNotIn(row["corpus"], harness.REAL_CORPORA_LABELS)
                self.assertIn(row["corpus"], (
                    "javamini", "pymini", "tsmini", "webmini", "polyglot",
                    "self"))
            err = proc.stderr.decode()
            self.assertNotIn("Traceback", err)
            for label in harness.REAL_CORPORA_LABELS:
                self.assertIn(f"skipping corpus '{label}'", err)
            # Output rows carry labels only, never filesystem paths.
            self.assertNotIn(absent, proc.stdout.decode())
            self.assertNotIn(str(REPO_ROOT), proc.stdout.decode())


@unittest.skipUnless(harness.corpora_root().is_dir(),
                     "real-corpora root not present on this machine")
class CopiedTreePrivacyTest(unittest.TestCase):
    """The copied trees contain no .git and no private-benchmark material."""

    def test_no_git_dir_and_no_private_references(self):
        def _paths(container):
            for p in container.rglob("*"):
                yield p

        for entry in _load()["corpora"]:
            root = harness.corpora_root() / entry["label"]
            with self.subTest(label=entry["label"]):
                self.assertFalse((root / ".git").exists(),
                                 f"{entry['label']}: copy contains .git")
                for p in _paths(root):
                    name = p.name.lower()
                    for needle in FORBIDDEN:
                        self.assertNotIn(needle, name)
                    if p.is_file() and p.stat().st_size < 2_000_000:
                        try:
                            text = p.read_text(encoding="utf-8")
                        except (UnicodeDecodeError, OSError):
                            continue
                        for needle in FORBIDDEN:
                            self.assertNotIn(needle, text)


if __name__ == "__main__":
    unittest.main()