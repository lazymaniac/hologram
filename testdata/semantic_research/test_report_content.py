"""Machine checks for docs/semantic-extraction-research.md.

The report is a pure consumer of the committed results.json: every token
number and every excerpt block quoted in it must equal the JSON values
exactly (no re-measurement). The survey table must classify every surveyed
candidate, and the does-not-pay section must cite measured numbers.

The added-fact lines for the two prototypes whose 400-char excerpt window
ends before the appended snippet (``flows``, ``manifest-entrypoints``) are
verified against the prototypes' deterministic fact streams, not the JSON —
fact text carries no token claims.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
for _p in (str(REPO_ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

REPORT = REPO_ROOT / "docs" / "semantic-extraction-research.md"
RESULTS = HERE / "results.json"

CLASSIFICATIONS = {"adopt-measure", "adopt-now", "reject"}

# The scope-minimum survey directions (C1): substrings that must appear in
# the survey table, one per required candidate direction.
REQUIRED_CANDIDATES = (
    "type hierarch",
    "generics",
    "enum/const",
    "config constants",
    "cfg-lite",
    "docstring",
    "allowlist",  # DI/route/ORM wiring beyond decorator allowlists
    "import/dependency",
    "vocabulary",
    "compression",
    "manifest",
)


def _report_text() -> str:
    assert REPORT.exists(), f"missing report: {REPORT}"
    return REPORT.read_text(encoding="utf-8")


def _rows() -> list[dict]:
    rows = json.loads(RESULTS.read_text(encoding="utf-8"))
    assert isinstance(rows, list) and rows, "results.json is empty"
    return rows


def _survey_rows(text: str) -> list[list[str]]:
    """Data rows of the survey table (the 7-column candidate table),
    scoped to the Survey section so the measurements grid never leaks in."""
    section = text.split("## 1. Survey", 1)[1].split("## 2. Measurements", 1)[0]
    out = []
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 7 or set(cells[0]) <= set("-: "):
            continue
        if cells[0] == "Candidate":  # header row
            continue
        out.append(cells)
    return out


class TestReportContent(unittest.TestCase):
    def test_survey_table_shape(self):
        text = _report_text()
        self.assertIn("## 1. Survey", text)
        header = next((ln for ln in text.splitlines()
                       if ln.startswith("| Candidate |")), None)
        self.assertIsNotNone(header, "survey table header row missing")
        for column in ("Candidate", "Fact added", "Pipelines",
                       "Complexity", "Token cost", "Classification",
                       "Reason"):
            self.assertIn(column, header,
                          f"survey table lacks column {column!r}")
        rows = _survey_rows(text)
        self.assertGreaterEqual(len(rows), 12,
                                "survey table must cover all candidates")
        lowered = "\n".join("|".join(r) for r in rows).lower()
        for needle in REQUIRED_CANDIDATES:
            self.assertIn(needle, lowered,
                          f"survey misses required candidate {needle!r}")

    def test_every_candidate_classified(self):
        rows = _survey_rows(_report_text())
        self.assertTrue(rows)
        for cells in rows:
            name, classification, reason = cells[0], cells[5], cells[6]
            self.assertIn(
                classification, CLASSIFICATIONS,
                f"candidate {name!r}: classification {classification!r} "
                f"not in {sorted(CLASSIFICATIONS)}")
            self.assertTrue(reason, f"candidate {name!r} has no reason")

    def test_excerpt_blocks_match_results_json(self):
        text = _report_text()
        rows = _rows()
        by_key = {(r["proto"], r["corpus"], r["profile"]): r for r in rows}
        # 1. Every quoted excerpt block equals its results.json field byte
        # for byte.
        blocks = re.findall(
            r"```text row=(\S+)/(\S+)/(\S+) field=(excerpt_before|"
            r"excerpt_after)\n(.*?)\n```",
            text, re.DOTALL)
        self.assertGreaterEqual(len(blocks), 8,
                                "expected a before/after pair per prototype")
        for proto, corpus, profile, field, body in blocks:
            key = (proto, corpus, profile)
            self.assertIn(key, by_key, f"no results.json row for {key}")
            self.assertEqual(body, by_key[key][field],
                             f"excerpt {key}/{field} differs from JSON")
        # 2. Every measurements-table row equals its JSON row exactly, and
        # the table covers every (proto, corpus, profile) cell.
        table_rows = re.findall(
            r"^\| (\S+) \| (\S+) \| (\S+) \| (\d+) \| (\d+) \| (\d+) "
            r"\| (\d+) \|$", text, re.MULTILINE)
        seen = {}
        for proto, corpus, profile, base, proto_tok, delta, n_facts in \
                table_rows:
            key = (proto, corpus, profile)
            self.assertNotIn(key, seen, f"duplicate table row {key}")
            row = by_key.get(key)
            self.assertIsNotNone(row, f"table row {key} not in JSON")
            self.assertEqual(
                (int(base), int(proto_tok), int(delta), int(n_facts)),
                (row["baseline_tokens"], row["proto_tokens"],
                 row["delta_tokens"], row["n_facts"]),
                f"measurements table row {key} differs from JSON")
            seen[key] = row
        for key in by_key:
            self.assertIn(key, seen,
                          f"measurements table omits JSON row {key}")
        # 3. Added-fact lines visible inside the quoted excerpts must match
        # the JSON excerpt_after they are quoted from.
        self.assertIn("Order pricing entry point.",
                      by_key[("docstrings", "pymini", "all")]["excerpt_after"])
        self.assertIn("domain: ItemId, OrderId",
                      by_key[("domain-vocabulary", "pymini", "all")]["excerpt_after"])

    def test_added_facts_match_prototype_streams(self):
        """The flows/manifest added-fact lines come from the deterministic
        prototype fact streams (excerpt window ends before the snippet)."""
        from harness import gather_ctx
        import proto_flows
        import proto_manifest

        text = _report_text()
        ctx = gather_ctx("polyglot")
        flows_facts = proto_flows.PROTO.collect_facts(ctx)
        flow_texts = [f["text"] for f in flows_facts if f["kind"] == "flow"]
        self.assertTrue(flow_texts, "polyglot yields no flow facts")
        for t in flow_texts:
            self.assertIn(t, text, f"report omits measured flow fact {t!r}")
        manifest_facts = proto_manifest.extract(ctx.root, ctx)
        manifest_texts = [f["text"] for f in manifest_facts
                          if f["kind"] == "make-target"]
        self.assertTrue(manifest_texts, "polyglot yields no make-target fact")
        for t in manifest_texts:
            self.assertIn(t, text,
                          f"report omits measured manifest fact {t!r}")

    def test_does_not_pay_section(self):
        text = _report_text()
        self.assertIn("## 4. Failure cases / does not pay", text)
        section = text.split("## 4. Failure cases / does not pay", 1)[1]
        section = section.split("## 5.", 1)[0].lower()
        # Measured small-corpus numbers.
        self.assertIn("74", section)   # pymini baseline (results.json)
        self.assertIn("93", section)   # tsmini baseline
        # Measured string-route coverage row from proto_flows (line-wrapped
        # in prose, so compare on whitespace-normalized text).
        flat = re.sub(r"\s+", " ", section)
        self.assertIn("2 path→component entries", flat)
        self.assertIn("decorator entrypoints in this file: 0", flat)
        # Language-dead bindings evidence.
        self.assertIn("0 carry type bindings", section)
        # Tokenizer-check status, explicitly.
        self.assertIn("ceil(chars / 4)", section)
        self.assertIn("o200k", section)
        self.assertIn("tiktoken", section)

    def test_measurements_section_states_estimator_and_command(self):
        text = _report_text()
        self.assertIn("## 2. Measurements", text)
        section = text.split("## 2. Measurements", 1)[1].split("## 3.", 1)[0]
        self.assertIn(".venv/bin/python testdata/semantic_research/harness.py",
                      section)
        self.assertIn("ceil(chars / 4)", section)
        self.assertIn("o200k", section)


if __name__ == "__main__":
    unittest.main()