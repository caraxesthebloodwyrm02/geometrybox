# Notebook Execution Setup - RESOLVED

## Problem Summary

Windsurf IDE was unable to execute Jupyter notebooks due to:

1. **Workspace root mismatch**: IDE workspace at `/home` (root-owned) vs project at `/home/irfankabir/gruff/workspace/python-prototype`
2. **Externally managed system Python**: `/bin/python3` (3.13.7) blocked pip installs via PEP 668
3. **Missing ipykernel**: System Python couldn't run notebook cells
4. **Venv discovery failure**: IDE couldn't find the project's `.venv`

## Resolution

### Files Created/Updated

| File | Purpose |
|------|---------|
| `.vscode/settings.json` | IDE settings with absolute paths |
| `python-prototype.code-workspace` | Workspace file for correct project loading |
| `~/.local/share/jupyter/kernels/notebook-engine/` | Jupyter kernel spec pointing to project venv |

### Current State

```
Project venv: /home/irfankabir/gruff/workspace/python-prototype/.venv/
Python: 3.14.4 (via uv)
Kernel: notebook-engine (3.14)
notebook_engine: Editable install (PEP 660)
ipykernel: 7.2.0
Tests: 161 pass, 91% coverage
```

## Usage Options

### Option A: Open Workspace File (Recommended)

1. In Windsurf: `File → Open Workspace from File...`
2. Select: `/home/irfankabir/gruff/workspace/python-prototype/python-prototype.code-workspace`
3. Open `notebooks/halo-session.ipynb`
4. Select kernel: `notebook-engine (3.14)`
5. Run cells

### Option B: Open Folder Directly

1. In Windsurf: `File → Open Folder...`
2. Select: `/home/irfankabir/gruff/workspace/python-prototype`
3. Open `notebooks/halo-session.ipynb`
4. Select kernel: `notebook-engine (3.14)`

### Option C: Browser JupyterLab

```bash
cd /home/irfankabir/gruff/workspace/python-prototype
.venv/bin/jupyter lab --no-browser --port 8888
```

Then open: `http://127.0.0.1:8888`

## Verification

```bash
# Verify venv works
cd /home/irfankabir/gruff/workspace/python-prototype
.venv/bin/python -c "import notebook_engine; print('OK')"

# List available kernels
.venv/bin/python -m jupyter kernelspec list

# Run tests
.venv/bin/python -m pytest tests/ -q
```

## Key Configuration

### `.vscode/settings.json`
```json
{
  "python.defaultInterpreterPath": "/home/irfankabir/gruff/workspace/python-prototype/.venv/bin/python",
  "jupyter.notebookFileRoot": "/home/irfankabir/gruff/workspace/python-prototype",
  "python.analysis.extraPaths": ["/home/irfankabir/gruff/workspace/python-prototype/src"]
}
```

### Kernel Spec
```json
{
  "argv": [
    "/home/irfankabir/gruff/workspace/python-prototype/.venv/bin/python",
    "-m", "ipykernel_launcher",
    "-f", "{connection_file}"
  ],
  "display_name": "notebook-engine (3.14)"
}
```

## Cleanup Performed

- Removed duplicate venv: `notebooks/.venv/`
- Removed unused script: `notebooks/setup-venv.sh`
- Consolidated to single project venv with editable install

## Troubleshooting

**Issue**: "Running cells requires ipykernel package"
- **Fix**: Select kernel `notebook-engine (3.14)` instead of Python 3

**Issue**: "Could not resolve interpreter path"
- **Fix**: Open the workspace file or folder directly (not `/home`)

**Issue**: Module not found: notebook_engine
- **Fix**: Package is editable-installed; ensure kernel uses project venv
