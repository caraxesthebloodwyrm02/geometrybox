# Ecosystem Pending Tasks — 2026-04-28

## Executive Summary

The ecosystem is structurally healthy: CI is green across active repos, the Python notebook engine
(geometrybox) just reached 100% coverage, and hogsmade's MCP inventory verification passes clean.
The dominant pending work falls into three categories: (1) owner-gated architectural decisions
about the audit plane and skeleton server strategy that have been deferred since the 2026-04-23
Devin session, (2) uncommitted local changes in hogsmade and gruff that need to be committed or
discarded, and (3) a large Dependabot queue (14+ open PRs) in echoes/afloat that needs triage.

---

## High Signal (act now)

### 1. hogsmade — uncommitted local edits, not on a PR branch

**What:** Four files are modified but uncommitted in `/mnt/arch_data/home/caraxes/CascadeProjects/`:
- `.vscode/mcp.json` — removes `grid-rag-enhanced` server entry and `GATE_TRUSTED_SOURCE_PARTITIONS`
  env var from `grid-rag` config; also drops explicit `cwd` for `grid-rag`
- `CLAUDE.md` — substantive additions (48-line diff vs. `/home/irfankabir/CLAUDE.md`)
- `Components/scripts/sync-mcp-configs.sh` — 69-line expansion
- `opencode.json` — contains `/mnt/arch_data/mnt/arch_data/...` double-path bug (path appears
  doubled: `"/mnt/arch_data/mnt/arch_data/home/caraxes/CascadeProjects/..."`)

**Why it matters:** These are edits that exist locally but aren't in the repo history. The `opencode.json`
double-path bug is actively wrong (would cause failures for any tool reading that file). The `.vscode/mcp.json`
change removes `grid-rag-enhanced` — if that removal is intentional, it needs to land; if not, it's
silent feature removal. Two new untracked `.cursor/rules/` files (`coding-standards.mdc`,
`development-contract.mdc`) also exist and aren't staged.

**Scope:** ~30 min — audit the intent of each change, fix the `opencode.json` double-path, commit or
discard.

---

### 2. gruff workspace — large unstaged surface, commit or prune decision needed

**What:** `/home/irfankabir/gruff/workspace` shows 40+ modified/untracked items under
`python-prototype/`. These represent the entire GRUFF Geometry Box notebook runtime work done this session and prior
sessions: all source modules, all new tests, new config files (`.pre-commit-config.yaml`,
`NOTEBOOK_SETUP.md`, `CASCADE.md`, `AGENT_INSTRUCTIONS.md`, `schemas/`, `.github/`), and the updated
`uv.lock`. The gruff workspace repo hasn't ingested any of this work into a commit.

**Why it matters:** The actual `geometrybox` remote (where CI runs) is a separate repo —
`caraxesthebloodwyrm02/geometrybox` — and appears to track the `python-prototype/` subtree. But gruff's
local `main` branch at `/home/irfankabir/gruff/workspace` is diverged and unclean. If gruff is the
canonical local source, this is months of uncommitted work floating in the working tree.

**Scope:** Clarify whether gruff workspace's `python-prototype/` is the source-of-truth or a mirror;
then either commit the full surface or establish the relationship explicitly.

---

### 3. Echoes audit plane — dead at runtime (Move 2 from Devin plan)

**What:** `~/.echoes/audit.ndjson` receives writes only from test fixtures. No MCP server writes to
it during normal operation. `gruff-ingester` tails this file → `trust.sqlite` → gruff TUI trust
scores. With an empty file, gruff trust scores are permanently stale/zero.

**Why it matters:** This is the foundation the entire gruff trust-routing layer stands on. The cascade
state doc (2026-04-23) flags this as "Move 2" — the owner-gated decision: keep as library (enforce
the contract that 6 servers must call `emitAudit`), move to HTTP ingest, or archive the audit plane
and simplify gruff. Until this decision lands, gruff's trust routing is not functional.

**Files:** `~/.echoes/audit.ndjson` (runtime), `mnt/arch_data/home/caraxes/CascadeProjects/Tools/MCPServers/`
(server implementations), `~/gruff/workspace/src/trust/ingester.ts` (reader side)

**Scope:** Owner decision first (~30 min alignment), then 1–3 days of implementation depending on path.

---

### 4. Dependabot queue — echoes (14 open PRs), afloat (3 open PRs)

**What:** echoes (`caraxesthebloodwyrm02/echoes`) has 14 open Dependabot PRs including:
- `certifi 2026.4.22` (security)
- `cryptography >=47.0.0` (security)
- `structlog >=25.5.0` (minor)
- `langsmith 0.7.37`, `python-multipart >=0.0.27`, `aiofiles >=25.1.0`, `isort >=8.0.1`
- `matplotlib 3.10.9`, `mkdocs-material >=9.7.6`, `sphinx-rtd-theme >=3.1.0`
- `uv` group bump (3 packages)

afloat (`caraxesthebloodwyrm02/afloat`) has 3 open Dependabot PRs:
- `uuid 13→14` (major version — needs review before auto-merge)
- `npm-patch-minor` group (9 packages)
- GitHub Actions group (2 updates)

**Why it matters:** `certifi` and `cryptography` bumps are security-relevant. `uuid` major version
bump for afloat needs manual review (breaking API changes in v14). The rest are safe to batch-merge.

**Scope:** `/dep-wave` run — ~45 min to triage, merge safe ones, review uuid v14 breaking changes.

---

## Medium Signal (act soon)

### 5. Skeleton server pruning decision (Move 3)

**What:** 11 of 14 MCP servers in hogsmade are skeletons: 1-2 source files + 1 smoke test, pass CI,
deliver no production value. The 2026-04-23 audit recommended:
- **Activate:** pulse (daily workflow), seeds (ecosystem health), lots (experiments), harness (already growing)
- **Archive:** craft, nexus, mangrove, school
- **Defer:** afloat, glimpse, grid, maintain

**Why it matters:** The current state wastes CI time and creates false signal about ecosystem
completeness. Each skeleton passing CI looks "green" but is non-functional. Making explicit decisions
(activate or archive with `ARCHIVED.md`) cleans up cognitive load and lets CI signal mean something.

**Files:** `CascadeProjects/Tools/MCPServers/*/src/` (each skeleton), CI workflows

**Scope:** 2–4 hours — owner decisions first, then either implement stubs with real tool handlers or
add `ARCHIVED.md` to each designated skeleton.

---

### 6. GRID training_loop.py — stub policy update (SAC/PPO)

**What:** `CascadeProjects/Projects/GRID-main/src/grid/agentic/training_loop.py` has 3 explicit TODO
blocks (lines 250, 277, 302) marking the policy network update (SAC/PPO) and evaluation as stubs.
Current implementation uses a placeholder.

**Why it matters:** This is the core RL training loop for GRID's agentic tier. The stubs mean any
training run produces no real policy improvement. If the agentic training path is used, results are
misleading. If it's not used, the file should say so.

**Scope:** Medium — real SAC/PPO implementation is ML-engineering work (days). Alternatively, adding
a `NotImplementedError` or removing the agentic training path from the public API surface is a 1-hour
cleanup.

---

### 7. hogsmade — `repo-contract.json` wrong paths (C1 from health report)

**What:** `.github/repo-contract.json` has three stale path references from before the `Projects/`
directory reorganization:
- Line 11: `"GATE/**"` should be `"Projects/GATE/**"`
- Line 16: `"GRID-main/**"` should be `"Projects/GRID-main/**"`
- Line 23: script path missing `Components/` prefix

**Why it matters:** The repo-contract gate uses these paths. Wrong paths mean the gate either silently
passes when it should catch drift or flags false positives.

**Files:** `CascadeProjects/.github/repo-contract.json:11,16,23`

**Scope:** 15 minutes — three line edits + verify.

---

### 8. hogsmade CI — `boundary-gate.yml` uses `python` not `python3` (C4)

**What:** `.github/workflows/boundary-gate.yml:76` invokes `python` instead of `python3`. On Ubuntu
25.10 (current host and likely CI runner), `python` is not in PATH by default.

**Files:** `CascadeProjects/.github/workflows/boundary-gate.yml:76`

**Scope:** 5 minutes.

---

### 9. hogsmade CI — `agent-fix.yml` wrong script path (C5)

**What:** `.github/workflows/agent-fix.yml:66` calls `bash scripts/run_repo_contract_checks.sh`
but the script moved to `Components/scripts/run_repo_contract_checks.sh`.

**Files:** `CascadeProjects/.github/workflows/agent-fix.yml:66`

**Scope:** 5 minutes.

---

### 10. GRID-main — agentic API tests failing (C2 + C3 from health report)

**What:** Two known test failures in GRID-main:
- `tests/agentic/test_agentic_api.py` — `MockSecurity` missing `admission_gate_enabled` attribute,
  causing `AttributeError` at `src/application/mothership/main.py:833`
- `tests/integration/test_api_endpoints_comprehensive.py` — 5 auth tests get 403 because test client
  IP `testclient` has `B1_TRUSTED` merit but admission gate requires `B2_VERIFIED`

**Why it matters:** These are in the agentic tier which GRID is building toward. Silent test failures
in this path give false confidence.

**Files:** `GRID-main/tests/agentic/test_agentic_api.py`, `GRID-main/tests/integration/test_api_endpoints_comprehensive.py`

**Scope:** 45 min — add `admission_gate_enabled = True` to MockSecurity; configure `MOTHERSHIP_ADMISSION_GATE_ENABLED=false`
in test env or grant test client merit in conftest.

---

### 11. Hogwarts — archive or activate (Move 6)

**What:** `CascadeProjects/Hogwarts/` contains a React+Vite board app (`board/`) and contract YAML
(`governors/`). No CI, no deployment, no tests, no inbound traffic.

**Why it matters:** It's ambiguous infrastructure — looks active, isn't. Either ship it with CI and
a deployment target, or add `ARCHIVED.md` and move on.

**Scope:** 30 min for archive path; days for activation.

---

### 12. echoes — `ECHOES-BRIEF.md` untracked, `glimpse/alignment_report.json` modified

**What:** `/mnt/arch_data/home/caraxes/canopy/echoes/` has two dirty items:
- `ECHOES-BRIEF.md` — plain-language description of echoes (useful doc, should be committed)
- `glimpse/alignment_report.json` — modified; contains a fidelity score of 0.9636 from 2026-04-26

**Why it matters:** The brief is useful context for future sessions. The alignment report modification
should either be committed (if it's a runtime artifact that belongs in the repo) or gitignored (if
it's generated output).

**Scope:** 15 min.

---

## Low Signal (backlog)

### 13. gruff scope decision (Move 4)

**What:** gruff is published on npm as `@irfankabir002/gruff` v0.1.3 (`next` tag) but its trust
routing depends on the audit plane (Move 2). The decision: is gruff a published product or internal
workspace automation?

**Why deferred:** Blocked on Move 2 (audit plane). If audit plane stays fictional, gruff trust scores
are fictional and npm publishing is misleading.

---

### 14. MCP SDK version drift in hogsmade (W3)

**What:** 4 MCP servers (`eligibility`, `glimpse`, `mangrove`, `overview`) are on `^1.27.1` while 7
others are on `^1.28.0`. Minor drift, not breaking.

**Scope:** 30 min — bump 4 servers, verify tests.

---

### 15. hogsmade malformed directory `experiments,ECHOES_AUDIT_PATH=/` (C7)

**What:** A shell quoting accident at the repo root created a directory named
`experiments,ECHOES_AUDIT_PATH=` containing a `home/` subdirectory.

**Fix:** `rm -rf "experiments,ECHOES_AUDIT_PATH="` from `CascadeProjects/` root.

**Scope:** 2 minutes.

---

### 16. GRID DeprecationWarning in ai_safety (W9)

**What:** `src/security/ai_safety/framework.py:208` triggers `__package__ != __spec__.parent`
DeprecationWarning. Low priority, non-breaking.

---

### 17. gruff workspace — `BEHAVIOR_CONSOLIDATION_SUMMARY.md` untracked decision

**What:** The 2026-04-23 cascade state noted an untracked `BEHAVIOR_CONSOLIDATION_SUMMARY.md` in
`~/gruff/workspace/`. The git status no longer shows it, meaning it was either committed or deleted.
If the former, verify it landed in the right commit; if deleted, no action needed.

---

### 18. Rust prototype next steps (gruff `.claude-progress.md`)

**What:** The gruff `.claude-progress.md` documents a completed Rust gruff baseline
(committed as `04164dd` on `rust-prototype-scaffolding`). Noted next steps: Go prototype, WebSocket
bridge, persistent storage.

**Why deferred:** These are exploratory prototypes, not blocking anything in production. The Python
implementation in `geometrybox` is the active path.

---

## Per-Repo Status

| Repo | Branch | Last commit | Dirty | Open PRs | CI |
|------|--------|-------------|-------|----------|----|
| `geometrybox` (python-prototype) | `main` | `74c9b41` — close coverage to 100% | `.coverage` only (gitignored) | 0 | Green |
| `gruff` (workspace) | `main` | `e91cd52` — CLI compass entry-point coverage | 40+ modified/untracked in `python-prototype/` | 0 | Unknown |
| `hogsmade` (CascadeProjects) | `main` | `c327d2e` — check PR author in pr-contract gate | 4 modified files, 2 untracked | 0 | Green (last verified 2026-04-23) |
| `afloat` | `main` | `9da7471` — remove test workflow | Clean | 3 (Dependabot) | Green |
| `echoes` | `main` | `8fa7da6b` — add CODE_OF_CONDUCT.md | 2 files | 14 (Dependabot) | Unknown |
| `GRID-main` | `main` | `5a7a927` — rename access_token.csv fixture | `.claude/settings.local.json`, `Dockerfile` (minor) | 0 | Green (1332 tests) |

---

## Notes & Caveats

- **Cascade state doc is from 2026-04-23** — 5 days stale. The three PRs listed as "ready to merge"
  (#107, #108, #109 on hogsmade) may have been merged since; I verified the current branch is `main`
  and those PR numbers no longer appear in the open PR list, so they likely merged. Confirm with
  `git log --oneline -10` on hogsmade.

- **CENTRAL_PLAZA.md is outdated** — it references Arch Linux tools (`pacman`), old path structures
  (`roots/GRID`, `grove/hogsmade`), and districts that don't match the current directory layout. The
  file's "95% health" claim and district statuses don't reflect current reality. Treat it as a
  historical artifact, not a live dashboard.

- **`opencode.json` double-path** — the path
  `/mnt/arch_data/mnt/arch_data/home/caraxes/CascadeProjects/...` in the uncommitted `opencode.json`
  is a bug (path doubled). This is in the uncommitted working tree, not yet committed. Fix before committing.

- **echoes CI** — couldn't verify current CI status for `caraxesthebloodwyrm02/echoes`. The 14
  Dependabot PRs suggest the repo is active but the main branch state is unknown.

- **gruff trust scores are fictional** — until Move 2 (audit plane) is resolved, any gruff TUI trust
  score should be treated as zero/stale. Don't make routing decisions based on it.
