# Semantic extraction research — survey, measurements, recommendation

Deterministic (no-LLM) research into making hologram's semantic extraction
better answer *what is this project about?* and *how is it implemented?*.

**Provenance.** Every number in this report is quoted from the committed
`testdata/semantic_research/results.json` (40 rows, frozen 9-key schema,
commit `f4808c0`). This document was written as a *pure consumer* of that
artifact: nothing was re-measured while writing it, and no number here
differs from the JSON. The fact lines quoted under "added facts" for
`flows` and `manifest-entrypoints` come from the prototypes' deterministic
fact streams (the frozen 400-char excerpt window ends before the appended
snippet, so those two before/after pairs are byte-identical); they carry no
token claims.

**Estimator convention.** All token numbers use
`hologram.render.estimate_tokens` — **ceil(chars / 4)**, the repo's
dependency-free planning estimator. **No o200k tokenizer check was done**:
`tiktoken` is not a repository dependency and the scratch-venv path in
`tools/measure_tokens.py` is deliberately out of scope. Deltas are
comparable within this convention and to nothing else; do not read them as
provider-token claims.

## 0. Corpora and pins

Fixtures under `tests/fixtures/` (denylisted, passed as roots directly):
pymini, tsmini, webmini, javamini, polyglot — baseline maps of roughly
**74–809 est tokens** (pymini 74, polyglot 809 at the `all` profile, per
`baseline_tokens` in results.json). `self` (this repo) is the mid-scale
reference: **1,764** tokens (`all`) / 1,148 (`default`). The three
real-world corpora (acquired read-only *outside* the checkout under
`$SEMANTIC_RESEARCH_CORPORA`, defaults and exact commands in
`testdata/semantic_research/corpora.json`) land at **~4,800–5,200** tokens
(`all` profile):

| Corpus | Language | Pin (corpora.json) | Baseline `all` / `default` |
|---|---|---|---|
| spring-ai-examples | java | git commit `0c968731737b9cf077f7954f70bcbb24f0a24263` | 4,840 / 2,556 |
| kafka-streams-examples | java | git commit `9df6d342cc754926673d2ed6c41952616f3ad879` | 5,185 / 2,335 |
| angular-app | typescript | sha256 `dab242cf…5732c170` of the sorted (relpath, sha256) manifest (commit-less repo → snapshot pin) | 485 / 454 |

The spring pin contains one upstream Emacs lock-file symlink; the scan warns
and skips it deterministically (do not prune — that would deviate from the
pin).

## 1. Survey

**What already exists (extend-vs-rebuild honesty).** Several "new"
directions partially exist today, so each row below is classified as an
extension or a rebuild on purpose:

- **Makefile targets are extracted today** — the make extractor emits target
  landmarks (the polyglot map already renders `Makefile(C)` with its targets).
- **Route args render via `_decorator_notes`** (render layer), and the
  decorator allowlists (`ROUTE_DECORATORS`/`MARKER_DECORATORS`/`WIRED_DECORATORS`)
  already gate framework entrypoints.
- **`file_tokens` / `usage_tokens` are already computed** by
  `gather._gather` — a vocabulary pass needs zero new extraction.
- **Supers/implementors already render** (`:T=supers`, `←A|B=implementors`),
  and **constants render with secret-scrubbing** — `const_signature` in
  `symbols.py` drops `NAME=value` for secret-shaped names/values
  (`_SECRET_NAME_RE`/`_SECRET_VALUE_RE`) and long or container values.
- Comments and strings are **stripped upstream** (`strip_comments_and_strings`),
  so comment mining must re-read file text — that cost is part of the
  measurement.

Complexity legend: **S** ≈ a line-scanner or a render-layer change; **M** ≈
a new grammar query family or extractor path plus tests; **L** ≈ new IR or
cross-file analysis infrastructure. Token-cost estimates marked *est* are
order-of-magnitude projections from the measured prototypes (unmeasured
candidates); measured rows quote results.json.

| Candidate | Fact added | Pipelines | Complexity | Token cost / map | Classification | Reason |
|---|---|---|---|---|---|---|
| Deeper AST/grammar — type hierarchies (supers/implementors graph) | hierarchy edges between types | stdlib ast + tree-sitter (already parsed) | S | 0 new (already rendered) | reject | Already rendered as the supers/implementors annotations; re-emitting the graph adds tokens with zero new fact. |
| Deeper AST/grammar — generics & collection element types | `Map<String, OrderLine>`-style element types on fields/params | tree-sitter (generic type syntax) | M | *est* +50–150 at self scale (≈2–8 tok per generic type) | adopt-measure | Element type is the one generic fact that answers "what is this" — measure it behind a feature gate before committing tokens. |
| Deeper AST/grammar — enum/const registries | aggregated enum-value / constant registries per type | stdlib ast + tree-sitter | S | *est* +20–60 | adopt-measure | The `constants` feature and `const_signature` (with secret-scrubbing) already exist; aggregation is a render-layer extension, not a rebuild. |
| Deeper AST/grammar — config constants | framework config keys/values that steer behavior | stdlib ast / tree-sitter / narrow scanner | S | *est* +10–40 | adopt-measure | Must ride `const_signature`'s secret-scrubbing (`_SECRET_NAME_RE`/`_SECRET_VALUE_RE`) or the map leaks credentials; scrubbed, it is cheap orientation. |
| Dataflow / CFG-lite flows (entry→handler→repository chains) | one-line chain per framework entrypoint | pipeline output only (`calls` + `bindings` + decorator allowlists; no new parsing) | M | measured +53…+1,173 (results.json rows for `flows`) | adopt-measure | Best new-fact value on the Java corpora (+1,173 tok / 89 facts on spring-ai-examples) but ~24% of that baseline — only inside a budget trial, never unconditional. |
| Full dataflow (value/taint tracking across functions) | value-propagation facts | outside-pipeline (new IR over all languages) | L | unbounded | reject | Outside-pipeline IR with unbounded token growth; the measured CFG-lite chains already answer the entry→handler→repo question at bounded cost. |
| Docstring/comment mining (first-sentence doc facts) | first prose sentence per module/class/function | re-reads file text (comments stripped upstream): stdlib ast + tree-sitter comment nodes | S–M | measured +21…+4,597 (results.json rows for `docstrings`) | reject | Measured +4,597 tok = **2.6× the self baseline** for 233 first sentences — the same failure mode as the removed per-test-case names (⅓ of a large map); cost swamps the glance value. |
| Framework wiring beyond decorator allowlists (string-routed handlers, Django `urls.py`, Express `app.get`, ORM registration) | route-registry facts for decorator-less wiring | new narrow extractors per framework shape (TS route arrays, Python url confs, JS `app.<verb>`) | M | unmeasured as facts; measured coverage miss: webmini registry carries 2 path→component entries, 0 decorator entrypoints | adopt-measure | The measured `flow-coverage` row proves the decorator allowlist is blind to string-routed wiring — the exact "how is it implemented" gap; cost bounded by one fact per registry. |
| Import/dependency graphs (fan-in/fan-out, layering, cycles) | dependency edges, layer assignments, cycle warnings | imports stripped upstream — re-parse every file | M | *est* +100+; the popularity signal it approximates is already exposed cheaply | reject | Reject for now: the only meaningful corpus is `self`, and `usage_tokens`/grouped landmarks already expose the popularity signal cheaply; edges and cycles cost more than they tell. |
| Naming/domain vocabulary analysis | one `domain: a, b, c` line | none — `file_tokens`/`usage_tokens` already computed by `gather._gather` | S | measured +6…+45, exactly 1 fact (results.json rows for `domain-vocabulary`) | adopt-measure | Cheapest candidate on the board and a genuinely one-glanceable "what is this" sentence — check it against fixture token baselines before adopting. |
| Better compression of existing facts (extend `_factored_name_tokens` / grouped landmarks to new fact classes) | fewer tokens per fact (no new facts) | render layer only | M | negative delta (savings) | adopt-now | Pure representation win — exactly the repo's discipline ("output size is a representation decision, never truncation"); also the prerequisite that pays for the budget-gated candidates above. |
| Manifest mining (pyproject `[project.scripts]` / package.json `scripts` / Makefile targets) | declared entrypoints / make targets | outside-pipeline, explicit per-corpus path list (never a glob) | S | measured +11…+43 (results.json rows for `manifest-entrypoints`) | adopt-measure | Cheap "how do I run this"; Makefile targets are already extracted today, so this extends the existing make extractor rather than rebuilding it. |

## 2. Measurements

Four prototypes were registered and measured through the frozen harness
(`domain-vocabulary`, `manifest-entrypoints`, `docstrings`, `flows`). The
committed artifact is the single source of numbers; reproduce it byte-for-byte
with the pinned interpreter (never edit `results.json` by hand):

```bash
.venv/bin/python testdata/semantic_research/harness.py --out testdata/semantic_research/results.json
.venv/bin/python testdata/semantic_research/harness.py --self-check   # byte-compares a re-exec
.venv/bin/python -m unittest discover -s testdata/semantic_research -t testdata/semantic_research
```

Row schema: `baseline = build_digest(root, features=profile)`;
`proto_tokens = estimate_tokens(baseline + "\n" + render_snippet(facts))`;
`delta_tokens = proto_tokens − estimate_tokens(baseline)`. Profiles:
`default` = `hologram.DEFAULT_FEATURES`, `all` = every feature. Cells with no
facts are omitted (n/a policy), never zero-filled — the absent `tsmini`/`webmini`
rows are themselves evidence (§4). All numbers: **ceil(chars / 4); no o200k
tokenizer check was done** (tiktoken is not a repo dep).

### Measured grid (all 40 rows of results.json)

| Prototype | Corpus | Profile | Baseline tok | Proto tok | Δ tok | n_facts |
|---|---|---|---:|---:|---:|---:|
| docstrings | angular-app | all | 485 | 590 | 105 | 11 |
| docstrings | angular-app | default | 454 | 560 | 106 | 11 |
| docstrings | javamini | all | 233 | 256 | 23 | 2 |
| docstrings | javamini | default | 124 | 147 | 23 | 2 |
| docstrings | kafka-streams-examples | all | 5185 | 9273 | 4088 | 165 |
| docstrings | kafka-streams-examples | default | 2335 | 6423 | 4088 | 165 |
| docstrings | pymini | all | 74 | 95 | 21 | 3 |
| docstrings | pymini | default | 50 | 71 | 21 | 3 |
| docstrings | self | all | 1764 | 6361 | 4597 | 233 |
| docstrings | self | default | 1148 | 5745 | 4597 | 233 |
| docstrings | spring-ai-examples | all | 4840 | 6014 | 1174 | 67 |
| docstrings | spring-ai-examples | default | 2556 | 3730 | 1174 | 67 |
| domain-vocabulary | angular-app | all | 485 | 505 | 20 | 1 |
| domain-vocabulary | angular-app | default | 454 | 474 | 20 | 1 |
| domain-vocabulary | javamini | all | 233 | 268 | 35 | 1 |
| domain-vocabulary | javamini | default | 124 | 159 | 35 | 1 |
| domain-vocabulary | kafka-streams-examples | all | 5185 | 5228 | 43 | 1 |
| domain-vocabulary | kafka-streams-examples | default | 2335 | 2378 | 43 | 1 |
| domain-vocabulary | polyglot | all | 809 | 843 | 34 | 1 |
| domain-vocabulary | polyglot | default | 547 | 581 | 34 | 1 |
| domain-vocabulary | pymini | all | 74 | 80 | 6 | 1 |
| domain-vocabulary | pymini | default | 50 | 56 | 6 | 1 |
| domain-vocabulary | self | all | 1764 | 1796 | 32 | 1 |
| domain-vocabulary | self | default | 1148 | 1181 | 33 | 1 |
| domain-vocabulary | spring-ai-examples | all | 4840 | 4885 | 45 | 1 |
| domain-vocabulary | spring-ai-examples | default | 2556 | 2601 | 45 | 1 |
| flows | kafka-streams-examples | all | 5185 | 5609 | 424 | 15 |
| flows | kafka-streams-examples | default | 2335 | 2759 | 424 | 15 |
| flows | polyglot | all | 809 | 862 | 53 | 4 |
| flows | polyglot | default | 547 | 601 | 54 | 4 |
| flows | spring-ai-examples | all | 4840 | 6013 | 1173 | 89 |
| flows | spring-ai-examples | default | 2556 | 3729 | 1173 | 89 |
| flows | webmini | all | 163 | 213 | 50 | 1 |
| flows | webmini | default | 123 | 172 | 49 | 1 |
| manifest-entrypoints | angular-app | all | 485 | 527 | 42 | 5 |
| manifest-entrypoints | angular-app | default | 454 | 497 | 43 | 5 |
| manifest-entrypoints | polyglot | all | 809 | 828 | 19 | 1 |
| manifest-entrypoints | polyglot | default | 547 | 567 | 20 | 1 |
| manifest-entrypoints | self | all | 1764 | 1775 | 11 | 1 |
| manifest-entrypoints | self | default | 1148 | 1159 | 11 | 1 |

### Prototype 1 — `docstrings` (first-sentence doc mining)

Per corpus/profile as tabulated above; representative before/after on pymini
(`all`), where the appended snippet lands inside the 400-char excerpt window:

```text row=docstrings/pymini/all field=excerpt_before
# hologram ·.py
· C/R/I{fields} · f(args):Ret > calls · ×0=unused · !E=throws
app
 main() ×0 > price_order,OrderId,ItemId
 price_order(order,items):int
models
 ItemId,OrderId,UserId(R{value})
  check() !ValueError
? tests
 test_app
· 64 LOC · input 324 · output 74 tokens · state 26df0f260b4a

```

```text row=docstrings/pymini/all field=excerpt_after
# hologram ·.py
· C/R/I{fields} · f(args):Ret > calls · ×0=unused · !E=throws
app
 main() ×0 > price_order,OrderId,ItemId
 price_order(order,items):int
models
 ItemId,OrderId,UserId(R{value})
  check() !ValueError
? tests
 test_app
· 64 LOC · input 324 · output 74 tokens · state 26df0f260b4a

Order pricing entry point.
Domain models for the mini shop.
Tests for order pricing.
```

Added facts (visible in `excerpt_after`): `Order pricing entry point.`,
`Domain models for the mini shop.`, `Tests for order pricing.`
(n_facts = 3; the same prototype costs +4,597 tok on
`self` and +4,088 tok on kafka-streams-examples — see §3/§4).

### Prototype 2 — `domain-vocabulary` (naming analysis)

One `domain: …` line per corpus; pymini (`all`) before/after:

```text row=domain-vocabulary/pymini/all field=excerpt_before
# hologram ·.py
· C/R/I{fields} · f(args):Ret > calls · ×0=unused · !E=throws
app
 main() ×0 > price_order,OrderId,ItemId
 price_order(order,items):int
models
 ItemId,OrderId,UserId(R{value})
  check() !ValueError
? tests
 test_app
· 64 LOC · input 324 · output 74 tokens · state 26df0f260b4a

```

```text row=domain-vocabulary/pymini/all field=excerpt_after
# hologram ·.py
· C/R/I{fields} · f(args):Ret > calls · ×0=unused · !E=throws
app
 main() ×0 > price_order,OrderId,ItemId
 price_order(order,items):int
models
 ItemId,OrderId,UserId(R{value})
  check() !ValueError
? tests
 test_app
· 64 LOC · input 324 · output 74 tokens · state 26df0f260b4a

domain: ItemId, OrderId
```

Added fact (visible in `excerpt_after`): `domain: ItemId, OrderId`
(n_facts = 1, Δ = 6 tok).
Zero new extraction — `file_tokens`/`usage_tokens` were already computed.

### Prototype 3 — `flows` (CFG-lite entry→handler→repository chains)

polyglot (`all`) before/after — byte-identical because the 400-char excerpt
window ends before the appended snippet:

```text row=flows/polyglot/all field=excerpt_before
# hologram ·.yaml
· C/R/I/T{fields} E{values} T:target · f(args):Ret > calls · -=private · ×0=unused · !E=throws · p{a,b}s=pas,pbs · :T=supers · ←A|B=implementors · »=re-exports
Makefile(C)
 deploy(ENV,MANIFEST,REGION,IMAGE,FLAGS,CHANNEL) > build,prepare,audit
 build(CC)
 prepare(CC)
 audit(CC)
 release(ENV) > deploy
 test(FLAGS)
 lint(FLAGS)
 - _stage×0
Button.tsx
 Button({ label: string }) ×0 > 
```

```text row=flows/polyglot/all field=excerpt_after
# hologram ·.yaml
· C/R/I/T{fields} E{values} T:target · f(args):Ret > calls · -=private · ×0=unused · !E=throws · p{a,b}s=pas,pbs · :T=supers · ←A|B=implementors · »=re-exports
Makefile(C)
 deploy(ENV,MANIFEST,REGION,IMAGE,FLAGS,CHANNEL) > build,prepare,audit
 build(CC)
 prepare(CC)
 audit(CC)
 release(ENV) > deploy
 test(FLAGS)
 lint(FLAGS)
 - _stage×0
Button.tsx
 Button({ label: string }) ×0 > 
```

Added facts (from the `proto_flows` deterministic fact stream — fact text
only, no token claims; the token numbers for this corpus are the
`flows/polyglot/all` row above, n_facts = 4):

```text
flow: GET /api/orders/{id} OrdersController.Find
flow: GET /api/orders/{id} OrderController.find -> PricingEngine.quote -> PricingEngine.compute
flow: ROUTE OrderController.index
flow: GET /points/{id} find_point
```

### Prototype 4 — `manifest-entrypoints` (declared scripts / make targets)

polyglot (`default`) before/after — byte-identical for the same excerpt-window
reason:

```text row=manifest-entrypoints/polyglot/default field=excerpt_before
# hologram ·.yaml
· C/R/I · f(args) · -=private · »=re-exports
Makefile(C)
 deploy(...)
 build(...)
 prepare(...)
 audit(...)
 release(...)
 test(...)
 lint(...)
 - _stage
Button.tsx
 Button(...)
 - track
Panel.vue
 usePanel(...)
 Panel(C)
Sample.cs
 IPricer(I)
  Evaluate(...)
 OrderId(R)
 OrdersController(C)
  Find(...)
 PricingEngine(C)
  Evaluate(...)
  - Compute
 Status(E)
 = MaxItems=10
Sampl
```

```text row=manifest-entrypoints/polyglot/default field=excerpt_after
# hologram ·.yaml
· C/R/I · f(args) · -=private · »=re-exports
Makefile(C)
 deploy(...)
 build(...)
 prepare(...)
 audit(...)
 release(...)
 test(...)
 lint(...)
 - _stage
Button.tsx
 Button(...)
 - track
Panel.vue
 usePanel(...)
 Panel(C)
Sample.cs
 IPricer(I)
  Evaluate(...)
 OrderId(R)
 OrdersController(C)
  Find(...)
 PricingEngine(C)
  Evaluate(...)
  - Compute
 Status(E)
 = MaxItems=10
Sampl
```

Added fact (from the `proto_manifest` deterministic fact stream; the token
numbers are the `manifest-entrypoints/polyglot/default` row above,
n_facts = 1):

```text
make targets: deploy, build, prepare, audit, release, test, lint, _stage, %.o
```

The angular-app rows (n_facts = 5) are the `package.json` scripts
(`build`/`start`/`test`/`watch`/`ng`); `self` contributes exactly 1 fact
(pyproject `[project.scripts]`).

## 3. Recommendation

Ranked shortlist, each checked against the repo's documented constraints:
token economy is a representation decision (pay for new facts by compressing
elsewhere, never truncate); the three deliberately removed facts —
constructors (4.6% of a large map), `✓` test-reachability (discriminated
0.3%–42% depending on corpus, two thirds of its cost was the grouping it
prevented), and per-test-case names (⅓ of a large map) — are the rejection
precedent for anything whose cost outruns its glance value; determinism
(no LLM, no timestamps, no set-iteration leaks); and push-only design (facts
must be present at session start, never behind a query step).

1. **Adopt now — better compression of existing facts.** Extending
   `_factored_name_tokens` and grouped landmarks to the new fact classes is
   pure representation: no new facts, negative token delta, and it is the
   prerequisite that pays for everything budget-gated below. No determinism
   or push-only concerns (render layer only).
2. **Adopt-measure — domain vocabulary.** Measured at +6…+45 tok for exactly
   one fact, with zero new extraction; deterministic total order already
   specified (breadth → usage → literal tie-break). Measure against fixture
   token baselines before a render decision.
3. **Adopt-measure — manifest entrypoints.** Measured +11…+43 tok; answers
   "how do I run this" at the top of the map. Extends the existing Makefile
   extraction; the outside-pipeline explicit-path list keeps discovery
   deterministic.
4. **Adopt-measure — wiring beyond the decorator allowlists.** The measured
   `flow-coverage` miss (webmini: 2 path→component entries, 0 decorator
   entrypoints) is direct evidence of a blind spot in the "how is it
   implemented" question; one fact per registry bounds the cost.
5. **Adopt-measure — enum/const registries, config constants (secret-scrubbed
   via `const_signature`), generics/collection element types.** Medium value,
   unmeasured cost estimates (+10–150 tok band); gate each behind `FEATURES`
   and measure before committing.
6. **Adopt-measure, budget-gated — CFG-lite flows.** The strongest measured
   new-fact value on real Java code (+1,173 tok / 89 facts on spring-ai-examples,
   +424 / 15 on kafka-streams-examples) — and +24% of that baseline, which is
   exactly the size where the removed-facts precedent bites. Only ever enters
   as a feature class inside a budget trial with compression from item 1
   paying for it; deterministic receiver resolution through `bindings`
   preserves the determinism contract.
7. **Reject — docstring/comment mining.** Measured 2.6× baseline on `self`
   (+4,597 tok, 233 facts) and +4,088 on kafka-streams-examples: the
   per-test-case-names failure mode at larger scale. A capped-selection
   variant could be re-measured, but the full mining does not pay.
8. **Reject — import/dependency graphs.** Reject for now: the only meaningful
   corpus is `self`, imports are stripped upstream (re-parse cost), and the
   popularity signal is already exposed cheaply by `usage_tokens` and the
   grouped landmarks.
9. **Reject — full dataflow; re-rendering type hierarchies.** Full dataflow
   is outside-pipeline infrastructure with unbounded cost; type hierarchies
   already render and would be paid for twice.

## 4. Failure cases / does not pay

- **Small corpora are vacuous ground.** pymini's whole map is **74** tokens
  (`all`) and tsmini's **93** — vocabulary, fan-in and layering have nothing
  to chew on there: `domain-vocabulary` measures +6 tok on pymini and emits
  **no tsmini row at all** (the n/a omission policy), and the import-graph
  candidate has no cross-file structure to find edges in. Baseline scale runs
  74–809 tok across fixtures vs ~1,764 (`self`) vs ~4,800–5,200 (real Java
  corpora) — technique value scales with the map, and at fixture scale most
  candidates are noise.
- **Measured string-route coverage loss** (from `proto_flows`, the
  `flow-coverage` fact on webmini): `string-route registry 'routes' at
  app.routes.ts:3 carries 2 path→component entries; decorator entrypoints in
  this file: 0 — measured miss: the decorator pass sees none of these routes`.
  This is the quantified blind spot behind recommendation 4.
- **Language-dead receiver resolution.** Measured by
  `proto_flows.language_dead_notes` on polyglot: bash (3 callable symbols),
  lua (3), ruby (4) — **0 carry type bindings** (narrow scanners), so
  entry→handler chains are language-dead there; only bare same-container
  calls resolve. Dynamic languages lack `bindings`, full stop.
- **Per-technique does-not-pay cells (measured).** `docstrings` on pymini
  costs +21 tok against a 74-token baseline (+28%) for 3 facts — even the
  small-corpus cell is a bad buy, and `self` is catastrophic (+260%).
  `flows` on webmini emits **zero chain facts** (one coverage note only —
  no decorator entrypoints, no resolvable bindings). `manifest-entrypoints`
  on `self` adds +11 tok for 1 fact. `domain-vocabulary` on
  kafka-streams-examples adds +43 tok for 1 fact — marginal value per token
  at corpus scale. `docstrings` on javamini adds +23 tok for 2 facts.
- **Tokenizer status, explicitly:** every number above is ceil(chars / 4);
  no o200k tokenizer check was done (tiktoken is not a repository
  dependency).

## 5. Verification

- **Intended file set** for this task: `docs/semantic-extraction-research.md`
  (this document), `testdata/semantic_research/test_report_content.py`
  (machine checks: survey classification completeness, results.json
  consistency, does-not-pay section), and one edit to
  `testdata/semantic_research/test_invariants.py` extending its git-status
  allowlist with this report's path (the report is the one file this task is
  allowed to add outside `testdata/`; `docs/` is denylisted by the scan, so
  the tree stays invisible to hologram). Nothing else was created or
  modified; `hologram/`, `tools/`, `tests/`, and `CLAUDE.md` are untouched.
- **Pre-existing environment-owned modifications preserved untouched:**
  `antislop.toml` and the one-line generated-block footer state change in
  `CLAUDE.md` (`939ca162b28d -> cb1093aafed9`) exist in the primary working
  tree before any research work (recorded baseline sha256 in
  `testdata/semantic_research/README.md`); this worktree starts from clean
  commit `f4808c0` and adds no delta to either file.
- **Report test command** (pinned interpreter):
  `.venv/bin/python -m unittest discover -s testdata/semantic_research -t testdata/semantic_research -v`
  — `test_report_content.py` re-reads the committed `results.json` and this
  document and fails on any drift.
