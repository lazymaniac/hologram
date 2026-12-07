# Semantic-research measurement harness

Deterministic, no-LLM measurement scaffolding for semantic-extraction research
("what is this project about?" / "how is it implemented?"). All code lives here
(`testdata` is denylisted by the scan, so this directory is invisible to
`hologram` and to the repo's own test profiles). The primary tree's working
copy lives beside this harness; nothing here is imported by `hologram/`,
`tools/`, `tests/`, or `CLAUDE.md`.

## Files

- `facts.py` — frozen fact schema: `make_fact(kind, file, line, text)` builds
  a dict with exactly `{kind, file, line, text, tokens}`; `sort_facts` gives
  the total order `(kind, file, line, text)` (shuffled input converges);
  `render_snippet` is the single snippet format (sorted texts joined by `\n`);
  `count_tokens` delegates to `hologram.render.estimate_tokens`.
- `harness.py` — explicit `PROTOTYPES` tuple (starts empty; a prototype
  registers only when finished, fail-loud, no dynamic discovery), `CORPORA`
  (javamini/pymini/tsmini/webmini/polyglot → `tests/fixtures/<name>`, passed
  directly since `fixtures`/`testdata` are denylisted; `self` → repo root;
  plus the three real-world corpora pinned in `corpora.json`, resolved under
  `$SEMANTIC_RESEARCH_CORPORA` — see below), `PROFILES` (`default` =
  `hologram.DEFAULT_FEATURES`, `all` = `frozenset(hologram.FEATURE_NAMES)`),
  a frozen `Ctx` dataclass built from one `gather._gather` call per corpus,
  and the measurement CLI.
- `corpora.json` — pins and exact acquisition commands for the real-world
  corpora, plus baseline est-token sizes. No timestamps.
- `proto_docstrings.py` — t3 prototype `docstrings`: first-sentence
  doc-comment facts. Re-reads file text (comments are stripped upstream),
  Python via stdlib `ast`, other languages via tree-sitter comment nodes
  gated by `hologram.has_parser` (grammar-less interpreter → zero
  non-Python facts, never a crash). License/author headers are stripped by a
  documented rule.
- `proto_flows.py` — t3 prototype `flows`: CFG-lite entry→handler→
  repository chains from `ctx.symbols` calls/bindings plus the decorator
  allowlists; one compact chain fact per entrypoint. Also emits measured
  `flow-coverage` facts for decorator-less string-path route registries and
  exposes `language_dead_notes(ctx)` (computed notes for the report's
  failure-cases section: dynamic narrow-scanner languages lack type
  bindings, so receiver resolution is unavailable there).
- `test_facts_harness.py`, `test_invariants.py`, `test_corpora.py`,
  `test_proto_docstrings_flows.py` — the suites below.

## Frozen measurement contract

- Row schema (9 keys): `proto, corpus, profile, baseline_tokens,
  proto_tokens, delta_tokens, n_facts, excerpt_before, excerpt_after`.
  Excerpts are deterministic first-400-char prefixes, presentation only.
- `baseline = hologram.build_digest(root, features=profile)`;
  `proto_tokens = estimate_tokens(baseline + "\n" + render_snippet(facts))`;
  `delta_tokens = proto_tokens − estimate_tokens(baseline)`.
- Rows ordered by `(proto, corpus, profile)`; output is
  `json.dumps(rows, sort_keys=True)` + one trailing newline on stdout only,
  all status to stderr. `--out PATH` writes the same bytes. `--self-check`
  re-execs itself into a temp file and byte-compares.
- n/a policy: `(proto, corpus)` cells with no facts are OMITTED from rows,
  never zero-filled. An empty registry emits valid JSON `[]`.
- Determinism: no timestamps, no unsorted set iteration anywhere.

## Real-world corpora (pinned, outside the checkout)

Three user-authorized real-world measurement corpora are acquired
**read-only, outside the repo checkout**, under the corpora root
`$SEMANTIC_RESEARCH_CORPORA` (default `~/workspace/semantic-research-corpora`).
The originals in `~/workspace` are never mutated — the Java corpora come from
`git archive` of pinned commits (which ignores dirty working trees) and
`angular-app` is a commit-less repo snapshotted with `rsync`. Pins, sources,
exact acquisition commands, and baseline est-token sizes are recorded in
`corpora.json`; `harness.CORPORA` resolves the three labels as
`<corpora_root>/<label>`, and a missing root is skipped with a stderr note —
no row, no crash (rows carry labels only, so output bytes never depend on
where the corpora exist).

**No copy may contain a `.git` directory**: `gather.scan_files` takes the
git-ls-files branch when `<root>/.git` exists, and a commit-less repo there
would silently scan zero files (an empty map).

Acquisition (idempotent, deterministic; reproduce from `corpora.json`):

```bash
export SEMANTIC_RESEARCH_CORPORA=${SEMANTIC_RESEARCH_CORPORA:-$HOME/workspace/semantic-research-corpora}
mkdir -p "$SEMANTIC_RESEARCH_CORPORA"/spring-ai-examples \
         "$SEMANTIC_RESEARCH_CORPORA"/kafka-streams-examples \
         "$SEMANTIC_RESEARCH_CORPORA"/angular-app
git -C ~/workspace/spring-ai-examples \
  archive 0c968731737b9cf077f7954f70bcbb24f0a24263 | tar -x -C "$SEMANTIC_RESEARCH_CORPORA/spring-ai-examples"
git -C ~/workspace/kafka-streams-examples \
  archive 9df6d342cc754926673d2ed6c41952616f3ad879 | tar -x -C "$SEMANTIC_RESEARCH_CORPORA/kafka-streams-examples"
rsync -a --exclude .git --exclude node_modules --exclude dist --exclude .angular \
  ~/workspace/angular-app/ "$SEMANTIC_RESEARCH_CORPORA/angular-app/"
```

`angular-app`'s pin is the sha256 of its sorted `(relpath, sha256)` manifest
(recompute with the `manifest_recipe` command in `corpora.json`):

```bash
cd "$SEMANTIC_RESEARCH_CORPORA/angular-app" && \
  find . -type f | sed 's|^\./||' | sort | \
  while IFS= read -r f; do printf '%s  %s\n' "$(shasum -a 256 "$f" | cut -d' ' -f1)" "$f"; done | \
  shasum -a 256
# -> dab242cf689825750903a84b6778f738c142d090137a1afec839b5475732c170
```

Baseline map sizes (`hologram.render.estimate_tokens` over
`build_digest`, all-features profile): spring-ai-examples 4,840 ·
kafka-streams-examples 5,185 · angular-app 485 (default-feature sizes are
recorded alongside in `corpora.json`). The spring-ai-examples pin contains one
upstream Emacs lock-file symlink (`.#SpringAiJavaFunctionCallbackApplication.java`);
the scan warns and skips it deterministically — do not prune it.

Privacy: the copies come only from the three named project directories;
nothing in the copies or in this directory references any private benchmark
material (`test_corpora.py` enforces the forbidden-name list for the
committed JSON and, when the trees are present, for the copies themselves).

## Reproduction (pin `.venv/bin/python`)

From the repo root, with the repo's `.venv` present:

```bash
.venv/bin/python -m unittest discover -s testdata/semantic_research -t testdata/semantic_research
.venv/bin/python testdata/semantic_research/harness.py            # rows JSON on stdout ([] today)
.venv/bin/python testdata/semantic_research/harness.py --self-check   # exits 0
git status --porcelain                                            # only testdata/semantic_research/** + the two environment files
```

The harness runs unchanged with or without `$SEMANTIC_RESEARCH_CORPORA`:
absent corpus roots print a stderr skip note and produce no rows for their
labels. The registry is no longer empty (t2 registers
`domain-vocabulary`/`manifest-entrypoints`; t3 registers `docstrings` and
`flows`), so stdout carries rows over the fixture corpora either way; the
real-corpus rows appear only where the root exists.

## Estimator convention

All token numbers here use `hologram.render.estimate_tokens` —
**ceil(chars / 4)**, the repo's dependency-free planning estimator
(`(len(text) + 3) // 4`). **No o200k tokenizer check was done**: `tiktoken`
is not a repository dependency and the scratch-venv path in
`tools/measure_tokens.py` is deliberately out of scope for this harness.
Every measurement is comparable within this convention and to nothing else;
do not read these deltas as provider-token claims.

## Pre-existing environment-owned baseline (do not "fix")

These deltas exist before any harness work and belong to the environment,
not to this directory:

- ` M antislop.toml` and ` M CLAUDE.md` in the **primary working tree**
  (`/Users/sebastian/workspace/hologram`). The CLAUDE.md delta is the
  one-line generated-block footer state change `939ca162b28d -> cb1093aafed9`
  (nothing outside that footer line changes).
- Recorded baseline — sha256 of `git diff -- CLAUDE.md` in the primary tree:

  baseline-sha256: c030a0f1eb3b8dfe34d8cbe17cb418b654796b426d5a19302bbcac565c9097c6

  (`test_invariants.py` extracts this hash from this file; in the allocated
  worktree CLAUDE.md starts clean, where an empty diff is trivially
  "no NEW delta"; any other diff fails the suite.)
- `python3 hologram.py check --root .` already exits **1** in the primary
  tree at plan time (observed: exit 1 there, exit 0 in a fresh checkout)
  because of a pipx-vs-checkout fingerprint divergence: the pipx-installed
  `hologram-map 0.19.0` binary hashes different tool bytes than the checkout
  it compares against. The invariant this suite enforces is therefore
  **"no NEW delta"**, not exit 0 — do not rebuild CLAUDE.md to chase the
  pre-existing divergence.