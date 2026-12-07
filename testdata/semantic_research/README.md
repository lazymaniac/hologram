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
  directly since `fixtures`/`testdata` are denylisted; `self` → repo root),
  `PROFILES` (`default` = `hologram.DEFAULT_FEATURES`, `all` =
  `frozenset(hologram.FEATURE_NAMES)`), a frozen `Ctx` dataclass built from
  one `gather._gather` call per corpus, and the measurement CLI.
- `test_facts_harness.py`, `test_invariants.py` — the suites below.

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

## Reproduction (pin `.venv/bin/python`)

From the repo root, with the repo's `.venv` present:

```bash
.venv/bin/python -m unittest discover -s testdata/semantic_research -t testdata/semantic_research
.venv/bin/python testdata/semantic_research/harness.py            # rows JSON on stdout ([] today)
.venv/bin/python testdata/semantic_research/harness.py --self-check   # exits 0
git status --porcelain                                            # only testdata/semantic_research/** + the two environment files
```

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