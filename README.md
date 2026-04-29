# gruff (python-prototype)

This is the canonical GRUFF Geometry Box notebook runtime. It owns manifest persistence, revisions, events, heatmap output, craft-backed compass renders, and Gruff bridge payload emission.

## Run

```bash
cd python-prototype
uv sync --group dev
uv run gruff --manifest-path data/notebook.manifest.json --allow-missing-craft
```

For strict craft mode:

```bash
export GRUFF_CRAFT_RENDER_COMMAND="/absolute/path/to/craft-wrapper"
uv run gruff --manifest-path data/notebook.manifest.json
```

## CLI

```bash
uv run gruff-manifest show --json
uv run gruff-heatmap --output data/heatmap.html --json
uv run gruff-compass metrics --json
uv run gruff-compass render --profile diagnostic --json
uv run gruff-compass emit-bridge --json
```

## Test

```bash
cd python-prototype
./.venv/bin/pytest -q
```

## API Highlights

- `GET /api/manifest`
- `PUT /api/manifest`
- `GET /api/revisions`
- `GET /api/events`
- `GET /api/exports/markdown`
- `POST /api/exports/csv-import`
- `GET /api/compass/status`
- `POST /api/compass/render`
- `GET /api/bridge/payload`
- `POST /api/bridge/payload`
- `WS /ws`

The broader integration story is documented in [notebook-engine-guide.md](/home/irfankabir/gruff/workspace/docs/notebook-engine-guide.md).
