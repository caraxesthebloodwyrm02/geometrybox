"""Coverage gap-fill tests (second pass).

Targets:
  craft.py            67% → ≥90%   CommandCraftRenderer.render subprocess path
  blocks.py           93% → 98%+   normalize_block_create ValidationError + ordering checks
  service.py          97% → 99%+   audit OSError, load-existing manifest, preflight errors,
                                    CSV branches, compact archive_path, history-archive empty
  api.py              97% → 99%    get_registry no-breakers, health-dashboard Redis failure
  circuit_breaker.py  98% → 100%   _read_state invalid state value
  cli.py              94% → 99%+   lo7-compact --max-revisions / --archive-path
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest import mock

import fakeredis.aioredis
import httpx
import pytest

from notebook_engine.api import build_app, get_registry
from notebook_engine.blocks import BlockCreate, BlockValidationError, normalize_block_create
from notebook_engine.circuit_breaker import CircuitBreaker, State
from notebook_engine.cli import run_lo7_compact
from notebook_engine.craft import CommandCraftRenderer
from notebook_engine.manifest import CompassMetrics, create_default_manifest
from notebook_engine.service import NotebookService
from notebook_engine.test_doubles import FakeCraftRenderer, make_notebook_service


# ═══════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════


def _write_craft_script(
    path: Path,
    *,
    exit_code: int = 0,
    write_output: bool = True,
    use_relative_path: bool = False,
) -> None:
    artifact_expr = '"render.png"' if use_relative_path else '(Path(inp_s).parent / "artifact.png")'
    lines = [
        "import sys, json",
        "from pathlib import Path",
        "_, inp_s, outp_s, *rest = sys.argv",
    ]
    if write_output:
        lines += [
            f'payload = {{"artifact_path": str({artifact_expr}), "metadata": {{}}}}',
            'Path(outp_s).write_text(json.dumps(payload), encoding="utf-8")',
        ]
    else:
        lines.append('print("craft failed", file=sys.stderr)')
    lines.append(f"sys.exit({exit_code})")
    path.write_text("\n".join(lines), encoding="utf-8")
    path.chmod(0o755)


async def _send_lifespan(app, event_type: str) -> None:
    scope = {"type": "lifespan"}

    async def receive():
        return {"type": f"lifespan.{event_type}"}

    async def send(msg):
        pass

    await app(scope, receive, send)


# ═══════════════════════════════════════════════════════════════════════════
# craft.py — CommandCraftRenderer.render() subprocess path (lines 73–103)
# ═══════════════════════════════════════════════════════════════════════════


class TestCommandCraftRendererRender:
    def test_happy_path_returns_result(self, tmp_path: Path):
        script = tmp_path / "craft.py"
        _write_craft_script(script)
        renderer = CommandCraftRenderer(command=f"{sys.executable} {script}")
        manifest = create_default_manifest()
        metrics = CompassMetrics()
        result = renderer.render(
            manifest=manifest,
            metrics=metrics,
            profile="default",
            output_dir=tmp_path / "out",
        )
        assert result.renderer == "craft-server"
        assert result.profile == "default"
        assert result.artifact_path.endswith("artifact.png")

    def test_relative_artifact_path_is_resolved_to_absolute(self, tmp_path: Path):
        script = tmp_path / "craft.py"
        _write_craft_script(script, use_relative_path=True)
        renderer = CommandCraftRenderer(command=f"{sys.executable} {script}")
        out_dir = tmp_path / "out"
        result = renderer.render(
            manifest=create_default_manifest(),
            metrics=CompassMetrics(),
            profile="default",
            output_dir=out_dir,
        )
        resolved = Path(result.artifact_path)
        assert resolved.is_absolute()
        assert resolved == (out_dir / "render.png").resolve()

    def test_nonzero_exit_raises_runtime_error(self, tmp_path: Path):
        script = tmp_path / "craft.py"
        _write_craft_script(script, exit_code=1, write_output=False)
        renderer = CommandCraftRenderer(command=f"{sys.executable} {script}")
        with pytest.raises(RuntimeError, match="craft failed"):
            renderer.render(
                manifest=create_default_manifest(),
                metrics=CompassMetrics(),
                profile="default",
                output_dir=tmp_path / "out",
            )

    def test_no_output_file_raises_runtime_error(self, tmp_path: Path):
        script = tmp_path / "craft.py"
        _write_craft_script(script, exit_code=0, write_output=False)
        renderer = CommandCraftRenderer(command=f"{sys.executable} {script}")
        with pytest.raises(RuntimeError, match="did not produce"):
            renderer.render(
                manifest=create_default_manifest(),
                metrics=CompassMetrics(),
                profile="default",
                output_dir=tmp_path / "out",
            )

    def test_output_dir_is_created(self, tmp_path: Path):
        script = tmp_path / "craft.py"
        _write_craft_script(script)
        renderer = CommandCraftRenderer(command=f"{sys.executable} {script}")
        out_dir = tmp_path / "deeply" / "nested" / "out"
        renderer.render(
            manifest=create_default_manifest(),
            metrics=CompassMetrics(),
            profile="default",
            output_dir=out_dir,
        )
        assert out_dir.exists()


# ═══════════════════════════════════════════════════════════════════════════
# blocks.py — normalize_block_create uncovered branches (lines 155–160, 170, 172)
# ═══════════════════════════════════════════════════════════════════════════


class TestNormalizeBlockCreateUncoveredBranches:
    def test_validation_error_from_to_bounds_is_wrapped(self):
        # model_construct bypasses BlockCreate's own ge=0 check,
        # so BlockBounds(min_col=-1) raises pydantic.ValidationError
        payload = BlockCreate.model_construct(min_col=-1, max_col=5, min_row=0, max_row=3, label="", tone="amber")
        with pytest.raises(BlockValidationError):
            normalize_block_create(payload, margin_cols=0)

    def test_inverted_col_bounds_raises(self):
        # min_col (5) > max_col (3) — hits line 170
        payload = BlockCreate(min_col=5, max_col=3, min_row=0, max_row=2)
        with pytest.raises(BlockValidationError, match="min_col must be <= max_col"):
            normalize_block_create(payload, margin_cols=0)

    def test_inverted_row_bounds_raises(self):
        # min_row (4) > max_row (2) — hits line 172
        payload = BlockCreate(min_col=2, max_col=5, min_row=4, max_row=2)
        with pytest.raises(BlockValidationError, match="min_row must be <= max_row"):
            normalize_block_create(payload, margin_cols=0)


# ═══════════════════════════════════════════════════════════════════════════
# service.py — audit OSError suppressed (lines 102–104)
# ═══════════════════════════════════════════════════════════════════════════


class TestAuditOsErrorSuppressed:
    def test_oserror_on_audit_path_does_not_propagate(self, tmp_path: Path):
        # Create a file where the parent dir would need to be — mkdir raises OSError
        blocker = tmp_path / "not-a-dir"
        blocker.write_text("x", encoding="utf-8")
        root = Path(__file__).resolve().parents[1]
        svc = NotebookService(
            manifest_path=tmp_path / "nb.json",
            craft_renderer=FakeCraftRenderer(tmp_path),
            schema_path=root / "schemas" / "trust-event-v1.schema.json",
            bridge_schema_path=root / "schemas" / "gruff-proportion-v1.schema.json",
            manifest_schema_path=root / "schemas" / "notebook-manifest-v1.schema.json",
            audit_enabled=True,
            audit_path=blocker / "audit.ndjson",
        )
        svc.emit_audit_event(tool="test")  # must not raise


# ═══════════════════════════════════════════════════════════════════════════
# service.py — _load_manifest existing file (line 111)
# ═══════════════════════════════════════════════════════════════════════════


class TestLoadManifestExistingFile:
    def test_second_instantiation_reads_from_disk(self, tmp_path: Path):
        svc1 = make_notebook_service(tmp_path)
        original_id = svc1.get_manifest().notebook_id
        # manifest file now exists on disk — second init hits line 111
        svc2 = make_notebook_service(tmp_path)
        assert svc2.get_manifest().notebook_id == original_id


# ═══════════════════════════════════════════════════════════════════════════
# service.py — startup_preflight error paths (lines 125, 129)
# ═══════════════════════════════════════════════════════════════════════════


class TestStartupPreflightErrors:
    def test_missing_schema_raises(self, tmp_path: Path):
        svc = make_notebook_service(tmp_path)
        svc.schema_path = tmp_path / "nonexistent.json"
        with pytest.raises(RuntimeError, match="Missing required schema file"):
            svc.startup_preflight()

    def test_craft_not_ready_with_craft_required_raises(self, tmp_path: Path):
        svc = make_notebook_service(tmp_path, craft_renderer=CommandCraftRenderer(command=None), craft_required=True)
        with pytest.raises(RuntimeError, match="not configured"):
            svc.startup_preflight()


# ═══════════════════════════════════════════════════════════════════════════
# service.py — CSV import uncovered branches (lines 282, 290, 361, 369, 503)
# ═══════════════════════════════════════════════════════════════════════════


class TestCsvImportUncoveredBranches:
    def test_missing_required_field_produces_error(self, tmp_path: Path):
        svc = make_notebook_service(tmp_path)
        # min_col is empty — hits lines 282, 290
        csv = "min_col,max_col,min_row,max_row\n,4,1,2\n"
        result = svc.import_csv(csv, dry_run=True, partial=False)
        assert result["invalid_count"] == 1
        assert any("min_col" in str(e) for e in result["errors"])

    def test_max_col_exceeds_grid_width(self, tmp_path: Path):
        svc = make_notebook_service(tmp_path)
        # grid cols=40 → max allowed max_col is 39; pass 50 — hits line 361
        csv = "min_col,max_col,min_row,max_row\n2,50,1,2\n"
        result = svc.import_csv(csv, dry_run=True, partial=False)
        assert result["invalid_count"] == 1
        assert any("max_col" in str(e) for e in result["errors"])

    def test_max_row_exceeds_grid_height(self, tmp_path: Path):
        svc = make_notebook_service(tmp_path)
        # grid rows=30 → max allowed max_row is 29; pass 35 — hits line 369
        csv = "min_col,max_col,min_row,max_row\n2,5,1,35\n"
        result = svc.import_csv(csv, dry_run=True, partial=False)
        assert result["invalid_count"] == 1
        assert any("max_row" in str(e) for e in result["errors"])

    def test_all_invalid_in_partial_mode_returns_empty_imported(self, tmp_path: Path):
        svc = make_notebook_service(tmp_path)
        # Parse error in min_col; partial=True so no abort; nothing imported — hits line 503
        csv = "min_col,max_col,min_row,max_row\nabc,4,1,2\n"
        result = svc.import_csv(csv, dry_run=False, partial=True)
        assert result["imported_count"] == 0
        assert result.get("aborted") is None


# ═══════════════════════════════════════════════════════════════════════════
# service.py — compact with explicit archive_path (line 895)
# ═══════════════════════════════════════════════════════════════════════════


class TestCompactWithExplicitArchivePath:
    def test_compact_uses_manifest_archive_path(self, tmp_path: Path):
        svc = make_notebook_service(tmp_path, max_inline_history=500)
        manifest = svc.get_manifest()
        manifest.max_revisions = 3
        manifest.archive_path = str(tmp_path / "custom.archive.json")
        svc.replace_manifest(manifest, expected_revision_id=None, actor="test")
        for i in range(8):
            svc.create_block(BlockCreate(min_col=2, max_col=4, min_row=i, max_row=i + 1, tone="amber"))
        result = svc.compact(dry_run=False)
        assert result["archive_path"] == str(tmp_path / "custom.archive.json")
        assert Path(result["archive_path"]).exists()


# ═══════════════════════════════════════════════════════════════════════════
# service.py — _append_history_archive early-return on empty list (line 740)
# ═══════════════════════════════════════════════════════════════════════════


class TestAppendHistoryArchiveEmpty:
    def test_empty_revisions_returns_immediately(self, tmp_path: Path):
        svc = make_notebook_service(tmp_path)
        svc._append_history_archive([], [])  # must not raise or write
        assert not svc._history_archive_path.exists()


# ═══════════════════════════════════════════════════════════════════════════
# api.py — get_registry raises when no breakers configured (lines 315–320)
# ═══════════════════════════════════════════════════════════════════════════


class TestGetRegistry:
    def test_raises_when_breakers_not_in_app_state(self, tmp_path: Path):
        from fastapi import Request

        request = mock.MagicMock(spec=Request)
        request.app.state = mock.MagicMock(spec=[])
        with pytest.raises(RuntimeError, match="Circuit breakers are not available"):
            get_registry(request)

    def test_returns_breakers_when_configured(self, tmp_path: Path):
        from fastapi import Request

        fake_registry = object()
        request = mock.MagicMock(spec=Request)
        request.app.state.breakers = fake_registry
        assert get_registry(request) is fake_registry


# ═══════════════════════════════════════════════════════════════════════════
# api.py — health dashboard Redis ping failure (lines 139–140)
# ═══════════════════════════════════════════════════════════════════════════


class TestHealthDashboardRedisPingFailure:
    @pytest.mark.anyio
    async def test_dashboard_reports_redis_disconnected_on_ping_failure(self, tmp_path: Path):
        fake = fakeredis.aioredis.FakeRedis()
        svc = make_notebook_service(tmp_path)
        with mock.patch("redis.asyncio.from_url", return_value=fake):
            app = build_app(service=svc, redis_url="redis://fake:6379/0")
            await _send_lifespan(app, "startup")

        # Replace Redis with a mock whose ping() raises
        broken = mock.AsyncMock()
        broken.ping.side_effect = ConnectionError("refused")
        app.state.redis = broken

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/api/health/dashboard")

        assert res.status_code == 200
        assert res.json()["redis"]["connected"] is False

        with mock.patch("redis.asyncio.from_url", return_value=fake):
            await _send_lifespan(app, "shutdown")


# ═══════════════════════════════════════════════════════════════════════════
# circuit_breaker.py — _read_state falls back to CLOSED on invalid value (lines 143–144)
# ═══════════════════════════════════════════════════════════════════════════


class TestCircuitBreakerInvalidStateFallback:
    @pytest.mark.anyio
    async def test_invalid_state_value_falls_back_to_closed(self):
        redis = fakeredis.aioredis.FakeRedis()
        # Inject a state value that is not a valid State enum member
        await redis.hset("cb:test-breaker", "state", "corrupted-value")
        breaker = CircuitBreaker(name="test-breaker", redis=redis)
        state, _ = await breaker._read_state()
        assert state == State.CLOSED
        await redis.aclose()


# ═══════════════════════════════════════════════════════════════════════════
# cli.py — lo7-compact retention override branches (lines 148–153)
# ═══════════════════════════════════════════════════════════════════════════


class TestLo7CompactRetentionOverrides:
    def test_max_revisions_override_applies(self, tmp_path: Path, capsys):
        manifest_file = tmp_path / "nb.manifest.json"
        run_lo7_compact(["--manifest-path", str(manifest_file), "--max-revisions", "10", "--json"])
        out = json.loads(capsys.readouterr().out)
        assert "counts" in out  # dry-run format

    def test_max_events_override_applies(self, tmp_path: Path, capsys):
        manifest_file = tmp_path / "nb.manifest.json"
        run_lo7_compact(["--manifest-path", str(manifest_file), "--max-events", "50", "--json"])
        out = json.loads(capsys.readouterr().out)
        assert "counts" in out  # dry-run format

    def test_archive_path_override_applies(self, tmp_path: Path, capsys):
        manifest_file = tmp_path / "nb.manifest.json"
        custom_archive = tmp_path / "custom.archive.json"
        run_lo7_compact([
            "--manifest-path", str(manifest_file),
            "--max-revisions", "3",
            "--archive-path", str(custom_archive),
            "--json",
        ])
        out = json.loads(capsys.readouterr().out)
        assert "counts" in out  # dry-run format
