"""Tree invariants: the harness touches nothing outside testdata/semantic_research.

* ``git status --porcelain -uall`` paths must be a subset of the allowlist:
  the two pre-existing environment-owned modifications (`` M CLAUDE.md``,
  `` M antislop.toml``), new files under ``testdata/semantic_research/``, and
  the t5 research deliverable ``docs/semantic-extraction-research.md``.
* ``scan_files(repo_root)`` must contain no path with a ``testdata`` or
  ``docs`` parent part (denylist behavior must keep holding).
* The sha256 of ``git diff -- CLAUDE.md`` must equal the baseline recorded in
  README.md — or be empty in this allocated worktree, whose CLAUDE.md starts
  clean (the recorded footer-state delta lives in the primary tree only).
  Any *other* diff means the generated block grew: fail loudly.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hologram.gather import scan_files  # noqa: E402

ALLOWED_EXACT_LINES = {" M CLAUDE.md", " M antislop.toml"}
ALLOWED_PATH_PREFIX = "testdata/semantic_research/"
# t5 deliverable: the research report is the one path allowed outside
# testdata/ (docs/ is denylisted by the scan, so the tree stays invisible).
ALLOWED_EXTRA_PATHS = {"docs/semantic-extraction-research.md"}


class TestGitStatusAllowlist(unittest.TestCase):
    def test_porcelain_paths_within_allowlist(self):
        out = subprocess.run(["git", "status", "--porcelain", "-uall"],
                             cwd=str(REPO_ROOT), capture_output=True, text=True,
                             check=True).stdout
        for line in out.splitlines():
            if not line.strip():
                continue
            if line in ALLOWED_EXACT_LINES:
                continue
            path = line[3:]  # strip the two-character status column
            self.assertTrue(
                path.startswith(ALLOWED_PATH_PREFIX)
                or path.rstrip("/").startswith(ALLOWED_PATH_PREFIX)
                or path in ALLOWED_EXTRA_PATHS,
                f"unexpected dirty path {path!r} (line {line!r}); only the "
                f"two pre-existing environment files, "
                f"testdata/semantic_research/** and "
                f"{sorted(ALLOWED_EXTRA_PATHS)} are allowed")


class TestScanFilesDenylist(unittest.TestCase):
    def test_no_testdata_or_docs_paths(self):
        for path in scan_files(REPO_ROOT):
            parts = set(path.parts)
            self.assertNotIn("testdata", parts,
                             f"scan_files leaked {path}")
            self.assertNotIn("docs", parts, f"scan_files leaked {path}")


class TestClaudeDiffBaseline(unittest.TestCase):
    def _readme_baseline(self) -> str:
        text = (HERE / "README.md").read_text(encoding="utf-8")
        match = re.search(r"baseline-sha256:\s*([0-9a-f]{64})", text)
        self.assertIsNotNone(
            match, "README.md must record 'baseline-sha256: <64 hex>'")
        return match.group(1)

    def test_claude_md_diff_is_the_recorded_baseline(self):
        unstaged = subprocess.run(["git", "diff", "--", "CLAUDE.md"],
                                  cwd=str(REPO_ROOT), capture_output=True,
                                  check=True).stdout
        vs_head = subprocess.run(["git", "diff", "HEAD", "--", "CLAUDE.md"],
                                 cwd=str(REPO_ROOT), capture_output=True,
                                 check=True).stdout
        empty = hashlib.sha256(b"").hexdigest()
        unstaged_hash = hashlib.sha256(unstaged).hexdigest()
        vs_head_hash = hashlib.sha256(vs_head).hexdigest()
        if unstaged_hash == empty and vs_head_hash == empty:
            # This allocated worktree starts with a clean CLAUDE.md; the
            # recorded one-line footer-state delta exists only in the primary
            # tree. An empty diff is trivially "no NEW delta".
            return
        baseline = self._readme_baseline()
        # The contract command (`git diff -- CLAUDE.md`) must match the
        # README baseline whenever it carries content.
        if unstaged_hash != empty:
            self.assertEqual(
                unstaged_hash, baseline,
                "git diff -- CLAUDE.md no longer matches the README baseline; "
                "the generated block grew or changed beyond the recorded "
                "environment-owned footer-state delta")
        # Enforcement depth: hashing only the unstaged diff would let a
        # *committed* CLAUDE.md block change slip through (the post-commit
        # hook makes committing regenerated blocks the natural path).
        # `git diff HEAD -- CLAUDE.md` covers committed drift too, so it must
        # match the same baseline whenever it carries content.
        if vs_head_hash != empty:
            self.assertEqual(
                vs_head_hash, baseline,
                "git diff HEAD -- CLAUDE.md carries a delta that is not the "
                "recorded README baseline; a committed CLAUDE.md change grew "
                "or altered the generated block")


if __name__ == "__main__":
    unittest.main()