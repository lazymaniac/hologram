import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hologram  # noqa: E402
from hologram import run_cli  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
JAVAMINI = FIXTURES / "javamini"
PYMINI_FILE = FIXTURES / "pymini" / "app.py"

needs_java = unittest.skipUnless(hologram.has_parser("java"),
                                 "tree-sitter-java not installed")


class CliOptionSurfaceTest(unittest.TestCase):
    def _help(self, command: str) -> str:
        import contextlib
        import io
        stdout = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(stdout):
            run_cli([command, "--help"])
        return stdout.getvalue()

    def test_read_only_commands_hide_ignored_options(self):
        review = self._help("review")
        self.assertNotIn("--budget", review)
        self.assertNotIn("--target", review)
        self.assertNotIn("--warn-tokens", review)
        self.assertNotIn("--features", review)
        stats = self._help("stats")
        self.assertNotIn("--quiet", stats)
        self.assertNotIn("--warn-tokens", stats)
        self.assertIn("--features", stats)  # stats explains a real selection
        diff = self._help("diff")
        self.assertNotIn("--budget", diff)
        self.assertNotIn("--target", diff)
        self.assertNotIn("--features", diff)
        # only the commands that write a map offer to pick one interactively
        self.assertNotIn("--interactive", self._help("print"))
        self.assertIn("--interactive", self._help("build"))
        self.assertIn("--interactive", self._help("init"))

    def test_push_only_surface_has_no_pull_query_command(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                run_cli(["query"])


def _make_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    shutil.copytree(JAVAMINI, repo)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"],
        cwd=repo, check=True,
    )
    return repo


def _make_python_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("def run():\n    return 1\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "init"], cwd=repo, check=True)
    return repo


@needs_java
class CliBuildTest(unittest.TestCase):
    def test_build_embeds_map_in_claude_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            shutil.copytree(JAVAMINI, proj)
            code = run_cli(["build", "--root", str(proj), "--quiet"])
            self.assertEqual(code, 0)
            content = hologram.embedded_digest(proj / "CLAUDE.md")
            self.assertIn("PricingEngine", content)
            # the minimal default keeps neither chains nor count markers
            self.assertNotRegex(content, r"> ?\d")
            self.assertNotIn(" > ", content)


@needs_java
class InitHooksTest(unittest.TestCase):
    def test_init_installs_hooks_idempotently(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            self.assertEqual(run_cli(["init", "--root", str(repo), "--quiet"]), 0)
            self.assertEqual(run_cli(["init", "--root", str(repo), "--quiet"]), 0)
            hook = repo / ".git" / "hooks" / "post-commit"
            self.assertTrue(hook.exists())
            content = hook.read_text()
            # post-commit carries build + review invocations
            self.assertEqual(content.count("hologram.py"), 2)
            self.assertIn("review HEAD~1", content)
            self.assertNotIn("--embed", content)     # embedding is the only mode
            # the measured-and-reverted pre-commit variant must not install
            self.assertFalse((repo / ".git" / "hooks" / "pre-commit").exists())
            merge = (repo / ".git" / "hooks" / "post-merge").read_text()
            self.assertEqual(merge.count("hologram.py"), 1)
            self.assertNotIn("review", merge)        # review is commit-time only
            self.assertIn("hologram:start", (repo / "CLAUDE.md").read_text())

    def test_init_replaces_hook_line_from_older_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            script = Path(hologram.__file__).resolve().parent.parent / "hologram.py"
            hook = repo / ".git" / "hooks" / "post-commit"
            old = (f'python3 "{script}" build --root "{repo.resolve()}" '
                   f'--no-embed --quiet || true')
            hook.write_text("#!/bin/sh\n" + old + "\n")
            run_cli(["init", "--root", str(repo), "--quiet"])
            content = hook.read_text()
            self.assertNotIn("--no-embed", content)
            self.assertEqual(content.count("hologram.py"), 2)  # build + review

    def test_init_preserves_custom_wrapped_hologram_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            hook = repo / ".git" / "hooks" / "post-commit"
            script = Path(hologram.__file__).resolve().parent.parent / "hologram.py"
            custom = (f'[ -f /tmp/run-hologram ] && python3 "{script}" build '
                      f'--root "{repo.resolve()}" --quiet || true')
            hook.write_text("#!/bin/sh\n" + custom + "\n")
            run_cli(["init", "--root", str(repo), "--quiet"])
            content = hook.read_text()
            self.assertIn(custom, content)
            self.assertEqual(content.count("hologram.py"), 3)  # custom + build + review

    def test_init_chains_existing_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            hook = repo / ".git" / "hooks" / "post-commit"
            hook.write_text("#!/bin/sh\necho existing\n")
            run_cli(["init", "--root", str(repo), "--quiet"])
            content = hook.read_text()
            self.assertIn("echo existing", content)
            self.assertIn("hologram", content)


@needs_java
class InitLangTest(unittest.TestCase):
    def test_lang_flag_baked_into_hooks(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            run_cli(["init", "--root", str(repo), "--lang", "java", "--quiet"])
            hook = (repo / ".git" / "hooks" / "post-commit").read_text()
            self.assertIn("--lang java", hook)


@needs_java
class HookQuotingTest(unittest.TestCase):
    def test_dollar_in_repo_path_is_escaped_in_hook_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp) / "x$(touch pwned)"
            outer.mkdir()
            repo = _make_repo(outer)
            run_cli(["init", "--root", str(repo), "--quiet"])
            hook = (repo / ".git" / "hooks" / "post-commit").read_text()
        self.assertIn("x\\$(touch pwned)", hook)
        self.assertNotIn('"' + str(repo) + '"', hook)  # raw form absent

    def test_reinit_replaces_escaped_line_not_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp) / "y$z"
            outer.mkdir()
            repo = _make_repo(outer)
            run_cli(["init", "--root", str(repo), "--quiet"])
            run_cli(["init", "--root", str(repo), "--quiet"])
            hook = (repo / ".git" / "hooks" / "post-commit").read_text()
        self.assertEqual(hook.count("build --root"), 1)


class ManagedHookLineTest(unittest.TestCase):
    def test_review_only_line_recognized_and_near_misses_rejected(self):
        from hologram.cli import _managed_hook_line, _sh_dq
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            script = Path(hologram.__file__).resolve().parent.parent / "hologram.py"
            root_q = _sh_dq(str(repo.resolve()))
            good = (f'python3 "{script}" review HEAD --root "{root_q}"'
                    f' --quiet-if-clean || true # hologram:managed')
            self.assertTrue(_managed_hook_line(good, repo))
            for bad in (good.replace(" --quiet-if-clean", ""),
                        good.replace(" || true", ""),
                        good.replace("review HEAD ", "review HEAD --force ")):
                self.assertFalse(_managed_hook_line(bad, repo), bad)

    def test_escaped_root_review_line_recognized(self):
        from hologram.cli import _managed_hook_line, _sh_dq
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp) / "d$r"
            outer.mkdir()
            repo = _make_repo(outer)
            script = Path(hologram.__file__).resolve().parent.parent / "hologram.py"
            line = (f'python3 "{script}" review HEAD --root '
                    f'"{_sh_dq(str(repo.resolve()))}" --quiet-if-clean || true')
            self.assertTrue(_managed_hook_line(line, repo))

    def test_marker_recognizes_moved_root_but_not_foreign_commands(self):
        from hologram.cli import _managed_hook_line
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_python_repo(Path(tmp))
            script = Path(hologram.__file__).resolve().parent.parent / "hologram.py"
            old_root = repo.parent / "old-location"
            marked = (f'python3 "{script}" review HEAD --root "{old_root}" '
                      '--quiet-if-clean || true # hologram:managed')
            self.assertTrue(_managed_hook_line(marked, repo))
            self.assertFalse(_managed_hook_line(
                marked.removesuffix(" # hologram:managed"), repo))
            self.assertFalse(_managed_hook_line(
                f'python3 "/tmp/wrapper.py" build --root "{old_root}" '
                '--quiet || true # hologram:managed', repo))


class LegacyHookMigrationTest(unittest.TestCase):
    def test_init_removes_managed_precommit_but_preserves_foreign_lines(self):
        from hologram.cli import _sh_dq
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_python_repo(Path(tmp))
            hook = repo / ".git" / "hooks" / "pre-commit"
            script = Path(hologram.__file__).resolve().parent.parent / "hologram.py"
            managed = (f'python3 "{script}" review HEAD --root '
                       f'"{_sh_dq(str(repo.resolve()))}" --quiet-if-clean '
                       f'|| true # hologram:managed')
            hook.write_text("#!/bin/sh\necho keep-me\n" + managed + "\n")

            run_cli(["init", "--root", str(repo), "--quiet"])

            content = hook.read_text()
            self.assertIn("echo keep-me", content)
            self.assertNotIn("hologram", content)
            self.assertIn("review HEAD~1", (
                repo / ".git" / "hooks" / "post-commit").read_text())

    def test_uninstall_removes_legacy_review_only_hook(self):
        from hologram.cli import _sh_dq
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_python_repo(Path(tmp))
            hook = repo / ".git" / "hooks" / "pre-commit"
            script = Path(hologram.__file__).resolve().parent.parent / "hologram.py"
            hook.write_text(
                "#!/bin/sh\n"
                f'python3 "{script}" review HEAD --root '
                f'"{_sh_dq(str(repo.resolve()))}" --quiet-if-clean '
                f'|| true # hologram:managed\n')

            run_cli(["uninstall", "--root", str(repo), "--quiet"])

            self.assertFalse(hook.exists())

    def test_init_cleans_marked_legacy_hook_after_repository_moves(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            old_repo = _make_python_repo(base)
            hook = old_repo / ".git" / "hooks" / "pre-commit"
            script = Path(hologram.__file__).resolve().parent.parent / "hologram.py"
            hook.write_text(
                "#!/bin/sh\n"
                "echo keep-me\n"
                f'python3 "{script}" review HEAD --root "{old_repo.resolve()}" '
                '--quiet-if-clean || true # hologram:managed\n')
            moved_repo = base / "moved"
            old_repo.rename(moved_repo)

            run_cli(["init", "--root", str(moved_repo), "--quiet"])

            content = (moved_repo / ".git" / "hooks" / "pre-commit").read_text()
            self.assertIn("echo keep-me", content)
            self.assertNotIn("hologram", content)


class PostCommitHookE2ETest(unittest.TestCase):
    def test_findings_print_after_commit_and_never_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "r"
            repo.mkdir()
            (repo / "util.py").write_text(
                "def normalize_amount(v):\n    return int(v)\n")
            for cmd in (["git", "init", "-q"], ["git", "add", "-A"],
                        ["git", "-c", "user.email=t@t", "-c", "user.name=t",
                         "commit", "-qm", "base"]):
                subprocess.run(cmd, cwd=repo, check=True, capture_output=True)
            run_cli(["init", "--root", str(repo), "--quiet"])
            (repo / "money.py").write_text(
                "def normalise_amounts(vs):\n    return [int(v) for v in vs]\n")
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True,
                           capture_output=True)
            r = subprocess.run(["git", "-c", "user.email=t@t", "-c",
                                "user.name=t", "commit", "-m", "dup"],
                               cwd=repo, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0)  # advisory: never blocks
            # git routes hook stdout to its own stderr; the findings land in
            # the committing agent's tool result either way
            out = r.stdout + r.stderr
            self.assertIn("hologram review vs HEAD~1:", out)
            self.assertIn("normalize_amount", out)
            log = subprocess.run(["git", "log", "--oneline"], cwd=repo,
                                 capture_output=True, text=True).stdout
            self.assertIn("dup", log)  # the commit landed


class BudgetTest(unittest.TestCase):
    def _proj(self, tmp: Path) -> Path:
        root = tmp / "p"
        root.mkdir()
        (root / "config.py").write_text(
            "MAX_RETRIES = 3\n\n"
            "def _private_helper():\n    pass\n\n"
            "def used():\n    _private_helper()\n")
        (root / "test_config.py").write_text(
            "class ConfigTest:\n    def test_used(self):\n        used()\n")
        return root

    def test_ladder_is_deterministic_and_stamped(self):
        from hologram import build_digest
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            full = build_digest(root)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                a = build_digest(root, budget=1)
                b = build_digest(root, budget=1)
        self.assertEqual(a, b)                      # same budget, same map
        self.assertIn("MAX_RETRIES=3", full)
        self.assertIn("? tests", full)
        # No candidate fits a budget of 1, so the smallest complete map wins
        # and says so. Which rung that is depends on the corpus — a level that
        # drops call chains can grow the private inventory past the map it was
        # meant to shrink — so the contract here is the warning and the stamp.
        # `test_adaptive_budget` pins the structure floor itself.
        self.assertIn("used()", a)
        self.assertIn("· budget 1", a.splitlines()[-1])
        self.assertIn("no complete map fits the budget", err.getvalue())
        self.assertIn("emitting it whole", err.getvalue())

    def test_if_stale_rebuilds_when_only_the_budget_changed(self):
        """The state hash covers sources, not settings.

        `--if-stale` therefore has to compare the stored budget itself, or a
        changed `--budget` is silently discarded and the map keeps the old one.
        """
        def stamp(root: Path) -> str:
            return hologram.embedded_digest(root / "CLAUDE.md").splitlines()[-1]

        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--budget", "400", "--quiet"])
            self.assertIn("· budget 400", stamp(root))

            run_cli(["build", "--root", str(root), "--budget", "9000",
                     "--if-stale", "--quiet"])
            self.assertIn("· budget 9000", stamp(root))    # honoured

            run_cli(["build", "--root", str(root), "--if-stale", "--quiet"])
            self.assertIn("· budget 9000", stamp(root))    # recall, not reset

            run_cli(["build", "--root", str(root), "--budget", "0",
                     "--if-stale", "--quiet"])
            self.assertNotIn("· budget", stamp(root))      # explicit clear

    def test_untested_chains_drop_before_tested(self):
        from hologram import build_digest
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "p"
            root.mkdir()
            (root / "app.py").write_text(
                "def target():\n    return 1\n\n"
                "def covered():\n    return target()\n\n"
                "def uncovered():\n    return target()\n")
            (root / "test_app.py").write_text(
                "from app import covered\n\n"
                "def test_covered():\n    assert covered() == 1\n")
            # detail 4 renders: covered keeps its chain, uncovered loses it
            from hologram.render import render_simple
            from hologram.gather import _gather
            files, syms, ft, ut, state = _gather(root, None)
            out = render_simple(root, syms, files, file_tokens=ft, detail=4)
        cov = next(ln for ln in out.splitlines() if "covered()" in ln
                   and "uncovered" not in ln)
        unc = next(ln for ln in out.splitlines() if "uncovered()" in ln)
        self.assertIn("> target", cov)
        self.assertNotIn("> target", unc)

    def test_levels_monotonic(self):
        # monotonicity holds for the map body; one-line budget disclosure
        # beside the metadata footer is bounded overhead that real corpora
        # dwarf but a five-line fixture does not
        from hologram.gather import _gather
        from hologram.render import _MAX_LEVEL, render_simple
        from hologram import estimate_tokens

        def body(text):
            return "\n".join(l for l in text.splitlines()
                             if not l.startswith(("# hologram", "· ", "‥ ")))

        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            files, syms, ft, ut, state = _gather(root, None)
            sizes = [estimate_tokens(body(render_simple(
                         root, syms, files, file_tokens=ft, detail=lvl)))
                     for lvl in range(_MAX_LEVEL + 1)]
        for earlier, later in zip(sizes, sizes[1:]):
            self.assertLessEqual(later, earlier)

    def test_explicit_skeleton_floor(self):
        from hologram.gather import _gather
        from hologram.render import render_simple
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "p"
            root.mkdir()
            (root / "engine.py").write_text(
                "class Engine:\n"
                "    def __init__(self, prices):\n        self.prices = prices\n"
                "    def evaluate(self, order):\n        return self.check(order)\n"
                "    def check(self, order):\n        return order\n\n"
                "def top_level(x):\n    return Engine(x).evaluate(x)\n")
            (root / "test_engine.py").write_text(
                "from engine import Engine\n\n"
                "def test_e():\n    assert Engine({}).evaluate(1) == 1\n")
            files, syms, file_tokens, _, state = _gather(root, None)
            a = render_simple(root, syms, files, state=state,
                              file_tokens=file_tokens, detail=7, budget=1)
        self.assertIn("Engine(C", a)               # type header stays
        self.assertIn("top_level(x)", a)           # top-level fn sig stays
        self.assertNotIn("evaluate", a)            # method lines gone
        self.assertNotIn(" > ", a)                 # no chains anywhere
        self.assertNotIn("- ", "\n".join(
            l for l in a.splitlines() if l.strip().startswith("- ")))
        self.assertIn("· budget 1 L7", a.splitlines()[-1])
        self.assertNotIn("> calls", a.splitlines()[1])  # legend honest

    def test_floor_warning_only_below_skeleton(self):
        from hologram import build_digest, estimate_tokens
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            floor = build_digest(root, budget=1)
            generous = estimate_tokens(floor) + 50
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                build_digest(root, budget=generous)
        self.assertNotIn("warning", err.getvalue())

    def test_cold_type_fan_in(self):
        from hologram.gather import _gather
        from hologram.render import render_simple
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "p"
            root.mkdir()
            (root / "app.py").write_text(
                "class Warm:\n"
                "    def hit(self):\n        return 1\n\n"
                "class Cold:\n"
                "    def miss(self):\n        return 2\n\n"
                "def caller():\n    return Warm().hit()\n")
            files, syms, ft, ut, state = _gather(root, None)
            out = render_simple(root, syms, files, file_tokens=ft, detail=5)
        self.assertIn("hit(", out)      # externally referenced type keeps methods
        self.assertNotIn("miss(", out)  # zero fan-in type loses them
        self.assertIn("Cold", out)      # ...but keeps its (grouped) header

    def test_budget_stamp_recalled_and_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--budget", "1", "--quiet"])
            first = (root / "CLAUDE.md").read_text()
            self.assertIn("· budget 1", first)
            run_cli(["build", "--root", str(root), "--quiet"])  # flagless
            self.assertIn("· budget 1",
                          (root / "CLAUDE.md").read_text())     # recalled
            run_cli(["build", "--root", str(root), "--budget", "0", "--quiet"])
            cleared = (root / "CLAUDE.md").read_text()
            self.assertNotIn("· budget", cleared)
            self.assertIn("MAX_RETRIES=3", cleared)


class TargetOptionTest(unittest.TestCase):
    """--target restricts which context files carry the map; the restriction
    is stamped into metadata and recalled by flagless rebuilds."""

    def _proj(self, tmp: Path) -> Path:
        root = tmp / "p"
        root.mkdir()
        (root / "app.py").write_text("def run():\n    pass\n")
        (root / "CLAUDE.md").write_text("# claude prose\n")
        (root / "AGENTS.md").write_text("# agents prose\n")
        return root

    def test_restrict_stamps_recalls_and_prunes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--quiet"])
            self.assertIn("hologram:start", (root / "AGENTS.md").read_text())
            run_cli(["build", "--root", str(root), "--target", "CLAUDE.md",
                     "--quiet"])
            claude = (root / "CLAUDE.md").read_text()
            agents = (root / "AGENTS.md").read_text()
            self.assertIn("· targets CLAUDE.md", claude)
            self.assertNotIn("hologram:start", agents)   # block pruned
            self.assertIn("agents prose", agents)         # prose survives
            # check validates only the stamped subset
            self.assertEqual(run_cli(["check", "--root", str(root),
                                      "--quiet"]), 0)
            # flagless rebuild respects the stamp
            (root / "app.py").write_text("def run2():\n    pass\n")
            run_cli(["build", "--root", str(root), "--quiet"])
            self.assertNotIn("hologram:start", (root / "AGENTS.md").read_text())
            self.assertIn("run2", (root / "CLAUDE.md").read_text())

    def test_target_all_restores_autodetect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--target", "CLAUDE.md",
                     "--quiet"])
            run_cli(["build", "--root", str(root), "--target", "all",
                     "--quiet"])
            self.assertIn("hologram:start", (root / "AGENTS.md").read_text())
            self.assertNotIn("· targets", (root / "CLAUDE.md").read_text())

    def test_unknown_and_ambiguous_targets_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(root), "--target", "NOPE.md",
                         "--quiet"])
            self.assertIn("unknown target", str(ctx.exception))
            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(root), "--target",
                         "hologram.md", "--quiet"])
            self.assertIn("ambiguous target", str(ctx.exception))

    def test_named_target_created_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "p"
            root.mkdir()
            (root / "app.py").write_text("def run():\n    pass\n")
            run_cli(["build", "--root", str(root), "--target", "AGENTS.md",
                     "--quiet"])
            self.assertIn("hologram:start", (root / "AGENTS.md").read_text())
            self.assertFalse((root / "CLAUDE.md").exists())

    def test_recalled_target_must_be_supported_and_contained(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            outside = root.parent / "escaped.md"
            malicious = (
                "# hologram · 1 LOC · state 000000000000 "
                "· targets ../escaped.md\n· f(args):Ret\napp\n")
            hologram.embed_digest(root / "CLAUDE.md", malicious)

            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(root), "--quiet"])

            self.assertIn("invalid stored target", str(ctx.exception))
            self.assertFalse(outside.exists())

    def test_target_symlink_cannot_escape_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = self._proj(base)
            outside = base / "outside"
            outside.mkdir()
            cursor = root / ".cursor"
            cursor.mkdir()
            try:
                (cursor / "rules").symlink_to(outside, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"symlinks unavailable: {exc}")

            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(root), "--target",
                         ".cursor/rules/hologram.mdc", "--quiet"])

            self.assertIn("escapes repository", str(ctx.exception))
            self.assertFalse((outside / "hologram.mdc").exists())

    def test_target_symlink_inside_repository_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            victim = root / "app.py"
            original = victim.read_text()
            target = root / "CLAUDE.md"
            target.unlink()
            try:
                target.symlink_to(victim)
            except OSError as exc:
                self.skipTest(f"symlinks unavailable: {exc}")

            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(root), "--quiet"])

            self.assertIn("is a symlink", str(ctx.exception))
            self.assertEqual(victim.read_text(), original)

    def test_hard_linked_target_is_rejected_without_clobbering_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = self._proj(base)
            outside = base / "outside.md"
            outside.write_text("outside guidance\n")
            target = root / "CLAUDE.md"
            target.unlink()
            try:
                os.link(outside, target)
            except OSError as exc:
                self.skipTest(f"hard links unavailable: {exc}")

            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(root), "--quiet"])

            self.assertIn("multiple hard links", str(ctx.exception))
            self.assertEqual(outside.read_text(), "outside guidance\n")

    def test_negative_budget_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(root), "--budget", "-1",
                         "--quiet"])
        self.assertIn("positive integer", str(ctx.exception))


class LangFilterPersistenceTest(unittest.TestCase):
    """--lang is stamped into map metadata and recalled by later commands."""

    def _proj(self, tmp: Path) -> Path:
        root = tmp / "p"
        root.mkdir()
        (root / "app.py").write_text("def visible():\n    pass\n")
        (root / "tool.sh").write_text("hidden() {\n  true\n}\n")
        return root

    def test_filter_stamped_recalled_and_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--lang", "python", "--quiet"])
            text = (root / "CLAUDE.md").read_text()
            self.assertIn("· langs python", text)
            self.assertNotIn("hidden", text)
            # check without --lang recalls the filter
            self.assertEqual(run_cli(["check", "--root", str(root),
                                      "--quiet"]), 0)
            # out-of-filter edits don't stale the map; in-filter edits do
            (root / "tool.sh").write_text("changed() {\n  true\n}\n")
            self.assertEqual(run_cli(["check", "--root", str(root),
                                      "--quiet"]), 0)
            (root / "app.py").write_text("def visible2():\n    pass\n")
            self.assertEqual(run_cli(["check", "--root", str(root),
                                      "--quiet"]), 1)
            # rebuild without --lang keeps the stored filter
            run_cli(["build", "--root", str(root), "--quiet"])
            text = (root / "CLAUDE.md").read_text()
            self.assertIn("· langs python", text)
            self.assertIn("visible2", text)
            self.assertNotIn("changed", text)

    @unittest.skipUnless(hologram.has_parser("bash"),
                         "tree-sitter-bash not installed")
    def test_lang_all_clears_stored_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--lang", "python", "--quiet"])
            run_cli(["build", "--root", str(root), "--lang", "all", "--quiet"])
            text = (root / "CLAUDE.md").read_text()
            self.assertNotIn("· langs", text)
            self.assertIn("hidden", text)


class BootstrapTest(unittest.TestCase):
    def test_missing_parser_langs_detects_gap(self):
        files = [JAVAMINI / "src/App.java", PYMINI_FILE]
        saved = hologram._PARSERS["java"]
        hologram._PARSERS["java"] = None
        try:
            self.assertEqual(hologram._missing_parser_langs(files), {"java"})
        finally:
            hologram._PARSERS["java"] = saved
        # python never needs a parser
        self.assertEqual(hologram._missing_parser_langs([PYMINI_FILE]), set())

    def test_cli_exits_with_instructions_when_bootstrap_exhausted(self):
        saved = hologram._PARSERS["java"]
        hologram._PARSERS["java"] = None
        os.environ["HOLOGRAM_BOOTSTRAPPED"] = "1"  # pretend re-exec already happened
        try:
            with tempfile.TemporaryDirectory() as tmp:
                proj = Path(tmp) / "proj"
                shutil.copytree(JAVAMINI, proj)
                with self.assertRaises(SystemExit) as ctx:
                    run_cli(["build", "--root", str(proj), "--quiet"])
            self.assertIn("pip install", str(ctx.exception))
            self.assertIn("tree-sitter-java", str(ctx.exception))
        finally:
            hologram._PARSERS["java"] = saved
            del os.environ["HOLOGRAM_BOOTSTRAPPED"]

    def test_review_uses_the_same_missing_parser_bootstrap(self):
        saved = hologram._PARSERS["java"]
        hologram._PARSERS["java"] = None
        os.environ["HOLOGRAM_BOOTSTRAPPED"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                proj = Path(tmp) / "proj"
                shutil.copytree(JAVAMINI, proj)
                with self.assertRaises(SystemExit) as ctx:
                    run_cli(["review", "--root", str(proj)])
            self.assertIn("pip install", str(ctx.exception))
            self.assertIn("tree-sitter-java", str(ctx.exception))
        finally:
            hologram._PARSERS["java"] = saved
            del os.environ["HOLOGRAM_BOOTSTRAPPED"]

    def test_review_and_diff_bootstrap_language_present_only_in_revision(self):
        saved_parser = hologram._PARSERS["java"]
        saved_bootstrapped = os.environ.get("HOLOGRAM_BOOTSTRAPPED")
        hologram._PARSERS["java"] = None
        os.environ["HOLOGRAM_BOOTSTRAPPED"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                proj = Path(tmp) / "proj"
                proj.mkdir()
                source = proj / "Legacy.java"
                source.write_text(
                    "public class Legacy { public int value() { return 1; } }\n")
                for command in (
                    ["git", "init", "-q"],
                    ["git", "add", "-A"],
                    ["git", "-c", "user.email=t@t", "-c", "user.name=t",
                     "commit", "-qm", "base"],
                ):
                    subprocess.run(command, cwd=proj, check=True,
                                   capture_output=True)
                source.unlink()  # no Java path remains in the working tree

                for command in ("review", "diff"):
                    with self.subTest(command=command):
                        with self.assertRaises(SystemExit) as ctx:
                            run_cli([command, "HEAD", "--root", str(proj)])
                        self.assertIn("tree-sitter-java", str(ctx.exception))
        finally:
            hologram._PARSERS["java"] = saved_parser
            if saved_bootstrapped is None:
                os.environ.pop("HOLOGRAM_BOOTSTRAPPED", None)
            else:
                os.environ["HOLOGRAM_BOOTSTRAPPED"] = saved_bootstrapped


@needs_java
class PrintCommandTest(unittest.TestCase):
    def test_print_writes_digest_to_stdout_and_touches_nothing(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            shutil.copytree(JAVAMINI, proj)
            before = sorted(p.relative_to(proj) for p in proj.rglob("*"))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = run_cli(["print", "--root", str(proj)])
            self.assertEqual(code, 0)
            self.assertIn("PricingEngine", out.getvalue())
            self.assertTrue(
                out.getvalue().startswith("# hologram ·.java\n· "))
            self.assertRegex(
                out.getvalue().splitlines()[-1],
                r"^· [\d,]+ LOC · input [\d,]+ · output [\d,]+ tokens"
                r" · state \w{12}( · features [\w,]+)?$")
            after = sorted(p.relative_to(proj) for p in proj.rglob("*"))
            self.assertEqual(before, after)  # no CLAUDE.md created, nothing embedded


@needs_java
class UninstallTest(unittest.TestCase):
    def test_uninstall_removes_hooks_and_blocks_preserving_prose(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            claude = repo / "CLAUDE.md"
            claude.write_text("# My notes\n\nHand-written guidance.\n")
            run_cli(["init", "--root", str(repo), "--quiet"])
            self.assertIn("hologram:start", claude.read_text())
            self.assertTrue((repo / ".git" / "hooks" / "post-commit").exists())
            run_cli(["uninstall", "--root", str(repo), "--quiet"])
            content = claude.read_text()
            self.assertNotIn("hologram:start", content)
            self.assertIn("Hand-written guidance.", content)
            self.assertFalse((repo / ".git" / "hooks" / "post-commit").exists())
            self.assertFalse((repo / ".git" / "hooks" / "pre-commit").exists())

    def test_uninstall_keeps_foreign_hook_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            hook = repo / ".git" / "hooks" / "post-commit"
            hook.write_text("#!/bin/sh\necho existing\n")
            run_cli(["init", "--root", str(repo), "--quiet"])
            run_cli(["uninstall", "--root", str(repo), "--quiet"])
            content = hook.read_text()
            self.assertIn("echo existing", content)
            self.assertNotIn("hologram:managed", content)

    def test_uninstall_preserves_managed_rule_dir_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            (repo / ".cursor" / "rules").mkdir(parents=True)
            run_cli(["build", "--root", str(repo), "--quiet"])
            managed = repo / ".cursor" / "rules" / "hologram.mdc"
            self.assertTrue(managed.exists())
            run_cli(["uninstall", "--root", str(repo), "--quiet"])
            self.assertTrue(managed.exists())
            self.assertNotIn("hologram:start", managed.read_text())
            self.assertIn("alwaysApply: true", managed.read_text())

    def test_keep_blocks_limits_to_hooks(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_repo(Path(tmp))
            run_cli(["init", "--root", str(repo), "--quiet"])
            run_cli(["uninstall", "--root", str(repo), "--keep-blocks", "--quiet"])
            self.assertIn("hologram:start", (repo / "CLAUDE.md").read_text())
            self.assertFalse((repo / ".git" / "hooks" / "post-commit").exists())


class UninstallPythonTest(unittest.TestCase):
    def test_generated_rule_file_is_preserved_without_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_python_repo(Path(tmp))
            rules = repo / ".cursor" / "rules"
            rules.mkdir(parents=True)
            run_cli(["build", "--root", str(repo), "--quiet"])
            target = rules / "hologram.mdc"
            self.assertTrue(target.exists())

            run_cli(["uninstall", "--root", str(repo), "--quiet"])

            self.assertTrue(target.exists())
            self.assertNotIn("hologram:start", target.read_text())
            self.assertIn("alwaysApply: true", target.read_text())

    def test_managed_basename_with_user_prose_is_not_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_python_repo(Path(tmp))
            rules = repo / ".cursor" / "rules"
            rules.mkdir(parents=True)
            target = rules / "hologram.mdc"
            target.write_text("---\nalwaysApply: true\n---\n\nKeep this guidance.\n")
            run_cli(["build", "--root", str(repo), "--quiet"])
            self.assertIn("hologram:start", target.read_text())

            run_cli(["uninstall", "--root", str(repo), "--quiet"])

            self.assertTrue(target.exists())
            self.assertNotIn("hologram:start", target.read_text())
            self.assertIn("Keep this guidance.", target.read_text())


@needs_java
class SizeWarningTest(unittest.TestCase):
    def test_warns_over_threshold_but_embeds_exactly(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            shutil.copytree(JAVAMINI, proj)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                run_cli(["build", "--root", str(proj), "--warn-tokens", "10",
                         "--quiet"])
            self.assertIn("warning", err.getvalue())
            self.assertIn("--lang", err.getvalue())
            embedded = hologram.embedded_digest(proj / "CLAUDE.md")
            self.assertIn("PricingEngine", embedded)  # embedded exactly, not cut

    def test_zero_disables_warning(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            shutil.copytree(JAVAMINI, proj)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                run_cli(["build", "--root", str(proj), "--warn-tokens", "0",
                         "--quiet"])
            self.assertEqual(err.getvalue(), "")


class FeatureSelectionCliTest(unittest.TestCase):
    """--features is stamped into map metadata and recalled by later builds."""

    def _proj(self, tmp: Path) -> Path:
        root = tmp / "p"
        root.mkdir()
        (root / "app.py").write_text(
            "LIMIT = 7\n\n\nclass Service:\n"
            "    def run(self):\n        return self._step()\n\n"
            "    def _step(self):\n        return 1\n")
        return root

    def test_omitted_flag_keeps_the_minimal_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--quiet"])
            text = (root / "CLAUDE.md").read_text()
            self.assertIn("· features constants,private", text)
            self.assertIn("Service", text)            # class header
            self.assertIn("run()", text)              # public method, no params/types
            self.assertIn("- _step", text)            # private method inventory
            self.assertIn("LIMIT=7", text)            # constant
            self.assertNotRegex(text, r"run\(\) >\d")  # no count marker
            self.assertNotIn(" > ", text)
            self.assertNotIn(":int", text)
            # a rebuild without the option keeps the stamped default
            run_cli(["build", "--root", str(root), "--quiet"])
            self.assertIn("· features constants,private",
                          (root / "CLAUDE.md").read_text())

    def test_callcount_marker_needs_the_feature(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--quiet",
                     "--features", "callcount"])
            text = (root / "CLAUDE.md").read_text()
            # calls deselected, count selected: the marker replaces the chain
            self.assertRegex(text, r"run\(\) >\d")
            self.assertNotIn(" > ", text)
            self.assertIn(">N=calls", text)           # legend states it
            # dropping callcount with it takes the marker away again
            run_cli(["build", "--root", str(root), "--quiet",
                     "--features", "calls"])
            text = (root / "CLAUDE.md").read_text()
            self.assertNotRegex(text, r"run\(\) >\d")
            self.assertRegex(text, r"> _step")        # the chain is back

    def test_selection_stamped_recalled_and_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--features", "calls",
                     "--quiet"])
            text = (root / "CLAUDE.md").read_text()
            self.assertIn("· features calls", text)
            self.assertIn("> _step", text)
            self.assertNotIn("LIMIT=7", text)
            # a rebuild without the option keeps the recorded selection
            run_cli(["build", "--root", str(root), "--quiet"])
            self.assertIn("· features calls",
                          (root / "CLAUDE.md").read_text())
            # --features all restores every one and states no restriction
            run_cli(["build", "--root", str(root), "--features", "all",
                     "--quiet"])
            text = (root / "CLAUDE.md").read_text()
            self.assertNotIn("· features", text)
            self.assertIn("LIMIT=7", text)

    def test_none_is_a_selection_not_an_absent_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--features", "none",
                     "--quiet"])
            text = (root / "CLAUDE.md").read_text()
            self.assertIn("· features none", text)
            self.assertIn("Service", text)
            self.assertNotIn("> _step", text)
            # recalled as empty, not as "nothing stored, use everything"
            run_cli(["build", "--root", str(root), "--quiet"])
            self.assertIn("· features none",
                          (root / "CLAUDE.md").read_text())

    def test_comma_and_repeat_forms_agree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--features",
                     "calls,constants", "--quiet"])
            comma = (root / "CLAUDE.md").read_text()
            run_cli(["build", "--root", str(root), "--features", "calls",
                     "--features", "constants", "--quiet"])
            self.assertEqual(comma, (root / "CLAUDE.md").read_text())

    def test_unknown_feature_names_the_known_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(root), "--features",
                         "callchains", "--quiet"])
        message = str(ctx.exception)
        self.assertIn("unknown feature: callchains", message)
        self.assertIn("calls", message)
        self.assertIn("all, none", message)

    def test_if_stale_rebuilds_when_only_the_selection_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._proj(Path(tmp))
            run_cli(["build", "--root", str(root), "--quiet"])
            # sources are untouched, so only the selection can force this
            run_cli(["build", "--root", str(root), "--features", "calls",
                     "--if-stale", "--quiet"])
            self.assertIn("· features calls",
                          (root / "CLAUDE.md").read_text())
            run_cli(["build", "--root", str(root), "--features", "calls",
                     "--if-stale", "--quiet"])
            self.assertIn("· features calls",
                          (root / "CLAUDE.md").read_text())


class FeaturePickerTest(unittest.TestCase):
    """The interactive picker: reply handling, and its terminal requirement."""

    def test_replies_toggle_by_number_and_name(self):
        from hologram.cli import _apply_feature_reply
        every = frozenset(hologram.FEATURE_NAMES)
        self.assertEqual(_apply_feature_reply(every, ""), every)
        self.assertEqual(_apply_feature_reply(every, "a"), every)
        self.assertEqual(_apply_feature_reply(every, "n"), frozenset())
        self.assertEqual(_apply_feature_reply(every, "calls"),
                         every - {"calls"})
        self.assertEqual(_apply_feature_reply(frozenset(), "calls"),
                         frozenset({"calls"}))
        first = hologram.FEATURES[0][0]
        self.assertEqual(_apply_feature_reply(every, "1"), every - {first})
        self.assertEqual(_apply_feature_reply(every, "calls, tests"),
                         every - {"calls", "tests"})

    def test_an_unreadable_reply_changes_nothing(self):
        from hologram.cli import _apply_feature_reply
        every = frozenset(hologram.FEATURE_NAMES)
        # silently dropping the unknown word would deselect `calls` on a typo
        self.assertIsNone(_apply_feature_reply(every, "calls nonsense"))
        self.assertIsNone(_apply_feature_reply(every, "99"))

    def test_checklist_marks_the_current_selection(self):
        from hologram.cli import _feature_checklist
        listing = _feature_checklist(frozenset({"calls"}))
        self.assertIn("[x] calls", listing)
        self.assertIn("[ ] tests", listing)
        for name, description in hologram.FEATURES:
            self.assertIn(name, listing)
            self.assertIn(description, listing)

    def test_without_a_terminal_it_names_the_equivalent_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            proj.mkdir()
            (proj / "app.py").write_text("def run():\n    pass\n")
            with self.assertRaises(SystemExit) as ctx:
                run_cli(["build", "--root", str(proj), "--interactive",
                         "--quiet"])
            # the aborted picker must not have written anything
            self.assertFalse((proj / "CLAUDE.md").exists())
        self.assertIn("--features", str(ctx.exception))


class HookPythonSelectionTest(unittest.TestCase):
    def test_hook_uses_tool_venv_python_when_present(self):
        from hologram import _hook_python
        tool_dir = Path(__file__).resolve().parents[1]
        venv_py = tool_dir / ".venv" / "bin" / "python"
        expected = str(venv_py) if venv_py.exists() else "python3"
        self.assertEqual(_hook_python(), expected)


if __name__ == "__main__":
    unittest.main()
