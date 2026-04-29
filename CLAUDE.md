# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# notebook-engine — LO7 Notebook Runtime

A manifest-first, Python-native runtime for collaborative notebook editing with manifest persistence, optimistic concurrency control, compass rendering, and Gruff bridge integration. This is the canonical implementation; Go/Rust runtimes remain frozen at grid baselines until feature parity is explicitly scoped.

## Quick Commands

```bash
# Setup
uv sync --group dev

# Development server (includes WebSocket endpoint)
uv run notebook-engine --manifest-path data/notebook.manifest.json --allow-missing-craft

# With strict craft renderer (requires LO7_CRAFT_RENDER_COMMAND env var)
uv run notebook-engine --manifest-path data/notebook.manifest.json

# Run tests (275 pass in ~1.75s)
uv run pytest -q

# Single test file
uv run pytest tests/test_api.py -v

# Lint + type-check
uv run ruff check src tests

# Format
uv run ruff format src tests

# CLI tools
uv run lo7-manifest show --json                    # inspect manifest
uv run lo7-compass render --profile diagnostic    # render compass output
uv run lo7-compass emit-bridge --json              # emit Gruff bridge payload
uv run lo7-heatmap --output data/heatmap.html     # generate heatmap
```

## Architecture Overview

### Core Data Model

**`NotebookManifest`** (immutable file format, mutable in-memory):
- Single source of truth for all notebook state
- Persisted to JSON with versioning: `notebook.manifest.json` + optional `.history.jsonl` sidecar
- Contains: blocks, revisions, events, grid config, compass state, integration metadata
- Monotonic counters (`next_revision_number`, `next_event_sequence`) prevent off-by-one bugs
- Retention policy: caps revisions/events in-memory; older pairs archived to JSONL

**`NotebookRevision`** (one per mutation):
- Immutable snapshot marker with `snapshot_hash` computed from grid + blocks (excludes metadata)
- Tracks actor, summary, parent revision ID for linear history
- Used for optimistic concurrency: endpoints accept `expected_revision_id` to prevent clobber

**`NotebookEvent`** (audit trail):
- Kind: `manifest.updated`, `revision.created`, `compass.render.{started|completed|failed}`, `export.generated`
- Monotonic event sequence + timestamp for de-duplication (especially WebSocket replay)

**`Block`** (geometric primitive):
- Grid cell bounds (min/max col, row), label, tone, UUID
- Validated against grid config margins; tone in `{mint, azure, sky, indigo, violet, fuschia, pink, rose, ruby, crimson}`
- CSV import with partial+dry-run modes; row errors reported per-index

### Service Layer

**`NotebookService`** (main:43-288):
- Loads/saves manifest with atomic writes (fsync guarantee)
- Manages grid lifecycle: validates block mutations against margins
- Implements concurrency: revision-based optimistic locking on block mutations and bulk CSV import
- Emits audit events to `~/.echoes/audit.ndjson` (hookable path via `LO7_AUDIT_PATH`)
- Bridges compass rendering via `CraftRenderer` subprocess abstraction (configurable via `LO7_CRAFT_RENDER_COMMAND`)
- Exports markdown, heatmap, and Gruff bridge payloads

**`CraftRenderer`** (craft.py):
- External subprocess contract: `craft-wrapper <input-json> <output-json> <profile> gruff_compass_x`
- Optional (pass `--allow-missing-craft` to skip); strict by default
- Responses captured as `ArtifactRef` with path + metadata

**`GruffCompassPayload`** / **`build_gruff_payload`** (bridge.py):
- Serializes compass metrics, compass state, and blocks as bridge JSON
- Target: `bridges/gruff-echoes/receiver.py` (HTTP POST endpoint stub; real: Echoes FastAPI)
- Matches `gruff-proportion-v1` schema

### Resilience

**`CircuitBreaker`** (circuit_breaker.py):
- Redis-backed (optional; fallback in-memory) state machine: `closed` → `open` → `half_open` → `closed`
- Wraps compass render, heatmap export, and bridge payload emission
- Config: `failure_threshold=3`, `recovery_timeout=60s`, `half_open_max_calls=1`

**`RateLimiter`** (rate_limiter.py):
- Token bucket over sliding window (configurable window, token refill per window)
- Per-endpoint scoping: block mutations, manifest updates, CSV import

### WebSocket Hub

**`WsHub`** (service.py:~280-330):
- Per-connection timeout (default 5s); slow/dead peers auto-dropped
- Broadcast shaping: monotonic `evt` frame IDs for client de-duplication
- Initial `hello` includes `revisionId`, manifest, blocks, and revisions tail
- Event kinds: `hello`, `manifest.updated`, `revision.created`, `compass.render.*`, `export.generated`

## Module Organization

```
src/notebook_engine/
├── main.py              # CLI entrypoint (argparse); uvicorn config
├── api.py               # FastAPI app factory; middleware stack (CORS, structlog)
├── service.py           # NotebookService class; manifest I/O, mutations, exports
├── manifest.py          # Pydantic models: NotebookManifest, Block, Revision, Event, Compass*
├── blocks.py            # Block validation, normalization, CSV parsing + margin checks
├── grid.py              # UniversalGrid; bounds checking, margin enforcement
├── craft.py             # CraftRenderer subprocess contract
├── circuit_breaker.py    # CircuitBreaker state machine (Redis optional)
├── rate_limiter.py      # RateLimiter token bucket
├── bridge.py            # GruffCompassPayload serialization
├── errors.py            # ErrorEnvelope (structured error responses); typed exceptions
├── cli.py               # CLI: lo7-manifest, lo7-heatmap, lo7-compass subcommands
├── test_doubles.py      # Fixtures: make_notebook_service, no-op CraftRenderer
└── static/              # HTML/JS statics (notebook UI)

tests/
├── test_api.py              # HTTP endpoint tests (health, block CRUD, concurrency)
├── test_blocks.py           # Block validation, tone parsing, margin enforcement
├── test_grid.py             # UniversalGrid bounds checking
├── test_cli_*.py            # CLI subcommand coverage
├── test_circuit_breaker.py  # CircuitBreaker state transitions
├── test_rate_limiter.py     # RateLimiter token bucket behavior
├── test_craft_render.py     # CraftRenderer subprocess mocking
├── test_compaction.py       # Manifest history archival + rotation
├── test_ws_integration.py   # WebSocket protocol + event frame ordering
└── test_*_coverage.py       # Gap-fill tests for branch coverage

data/
└── notebook.manifest.json   # Default dev manifest
```

## Testing Strategy

**Fast suite:** 275 tests in ~1.75s; pytest-asyncio for async endpoints.

**Coverage model:**
- `test_api.py`: endpoint contract, status codes, revision conflict handling
- `test_blocks.py`: validation, tone normalization, CSV row errors
- `test_grid.py`: bounds, margin enforcement, grid config changes
- `test_circuit_breaker.py`: state machine (closed→open→half_open), failure counts
- `test_rate_limiter.py`: token depletion, window sliding, async behavior
- `test_craft_render.py`: subprocess lifecycle, JSON contract, stderr capture
- `test_ws_integration.py`: frame ordering, hello state, event de-duplication, timeout behavior
- `test_compaction.py`: history rotation, archival JSONL format, sidecar creation

**Test doubles:** `make_notebook_service(tmp_path)` creates in-memory service with no-op renderer.

## API Surface

Full reference in `docs/notebook-engine-guide.md` (markdown+WebSocket protocol). Key patterns:

- **Optimistic concurrency:** Mutating endpoints (`POST /api/blocks`, `PUT /api/manifest`, `POST /api/blocks/clear`, CSV import) accept optional `expected_revision_id`. Return 409 if stale.
- **CSV import modes:**
  - `partial=false` (default): single bad row aborts; 422 with per-row errors.
  - `partial=true`: commits good rows, reports bad rows in response.
  - `dry_run=true`: validate without committing.
- **Compass rendering:** `POST /api/compass/render?profile={default|diagnostic|bridge}` wraps CraftRenderer (circuit-breaker guarded).
- **WebSocket:** monotonic frame IDs; initial hello includes manifest + blocks + revision tail.

## Development Patterns

### Adding a Block Mutation

1. Normalize input: `normalize_block_create()` (cli.py, blocks.py)
2. Load manifest: `self._load_manifest()` 
3. Validate bounds: `self.grid.validate_bounds()`
4. Create revision + event: `_next_revision_id()`, `_next_event_id()`
5. Atomically save: `self._save_manifest()` (with fsync)
6. Broadcast: `self._hub.broadcast_manifest_updated()`
7. Emit audit: `self.emit_audit_event(tool="block.create", ...)`

### CSV Import Flow

1. Parse rows (csv module)
2. Validate each row (bounds, tone, margins)
3. Collect errors; if `partial=false` and errors present, return 422 early
4. On success: create revision + events (one per block); save manifest; broadcast; return success count

### Compass Rendering

1. Compute metrics: `CompassMetrics` from blocks, grid config
2. Call `craft_renderer.render()` (subprocess)
3. On timeout or exit code ≠0, update `compass.last_error` in manifest
4. On success, persist `ArtifactRef` to `compass.last_artifacts`
5. Broadcast `compass.render.{started|completed|failed}` events

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `LO7_CRAFT_RENDER_COMMAND` | (none) | Path to craft wrapper binary; required unless `--allow-missing-craft` set |
| `LO7_AUDIT_PATH` | `~/.echoes/audit.ndjson` | Append-only audit log destination |
| `LO7_DISABLE_AUDIT_EMIT` | (false) | Skip audit writes if set to true/1/yes/on |
| `REDIS_URL` | (none, use in-memory) | Redis connection for circuit-breaker state; circuit-breaker used iff provided |

## Dependency Groups

- `dev`: pytest, ruff, pytest-cov, pytest-asyncio, fakeredis (for local testing)
- `compass`: rich, tiktoken, numpy (visualization + token counts)
- `bridge`: aiohttp, pyyaml, httpx (Gruff payload emission)
- `craft`: scikit-learn, networkx (ML spine for compass fold_contrast)
- `resilience`: redis[asyncio] (optional circuit-breaker state store)
- `lo7-full`: compose all functional groups (production wheel)

Install with: `uv sync --group <name>` or `uv sync --group lo7-full` for all.

## Pre-Commit Hooks

Defined in `.pre-commit-config.yaml` (from CI workflow ref:f308671):
- ruff check (linting)
- ruff format (format validation)
- type check stubs

## See Also

- **`docs/notebook-engine-guide.md`** — daily workflow, craft integration, API reference, wire protocol
- **`docs/LO7_NOTEBOOK_PROTOTYPE.md`** — design rationale, manifest format evolution
- **`docs/LO7_RUNBOOK.md`** — troubleshooting, common scenarios
- **`docs/GRUFF_WALLBOARD_BRIDGE.md`** — bridge protocol, Gruff integration
