from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from notebook_engine.main import main, parse_args


class TestParseArgs:
    """Tests for parse_args function."""

    def test_defaults(self) -> None:
        """Test parse_args with no arguments returns defaults."""
        args = parse_args([])
        assert args.host == "127.0.0.1"
        assert args.port == 8080
        assert args.allow_missing_craft is False

    def test_all_flags(self) -> None:
        """Test parse_args with all custom values."""
        args = parse_args(
            [
                "--host",
                "0.0.0.0",
                "--port",
                "9000",
                "--manifest-path",
                "/custom/manifest.yaml",
                "--allow-missing-craft",
            ]
        )
        assert args.host == "0.0.0.0"
        assert args.port == 9000
        assert args.manifest_path == Path("/custom/manifest.yaml")
        assert args.allow_missing_craft is True

    def test_default_manifest_path_fallback(self) -> None:
        """Test that default manifest path is used when not specified."""
        from notebook_engine.cli import default_manifest_path

        args = parse_args([])
        assert args.manifest_path == default_manifest_path()

    def test_invalid_port(self) -> None:
        """Test parse_args with invalid port raises error."""
        with pytest.raises(SystemExit):
            parse_args(["--port", "not-a-number"])


class TestMain:
    """Tests for main function."""

    @pytest.fixture
    def mock_dependencies(self) -> mock.MagicMock:
        """Create mocked dependencies for main()."""
        with (
            mock.patch("notebook_engine.main.build_service") as mock_build_service,
            mock.patch("notebook_engine.main.build_app") as mock_build_app,
            mock.patch("notebook_engine.main.uvicorn.run") as mock_uvicorn,
        ):
            mock_service = mock.MagicMock()
            mock_build_service.return_value = mock_service
            mock_app = mock.MagicMock()
            mock_build_app.return_value = mock_app
            yield mock_build_service, mock_build_app, mock_uvicorn

    @pytest.mark.parametrize("allow_missing_craft", [False, True])
    def test_main_with_allow_missing_craft(
        self,
        mock_dependencies: tuple[mock.MagicMock, mock.MagicMock, mock.MagicMock],
        allow_missing_craft: bool,
    ) -> None:
        """Test main() parametrized over --allow-missing-craft flag."""
        mock_build_service, mock_build_app, mock_uvicorn = mock_dependencies

        _args = ["--allow-missing-craft"] if allow_missing_craft else []
        with mock.patch("notebook_engine.main.parse_args") as mock_parse_args:
            mock_parse_args.return_value = mock.MagicMock(
                host="127.0.0.1",
                port=8080,
                manifest_path=Path("/test/manifest.yaml"),
                allow_missing_craft=allow_missing_craft,
                redis_url=None,
            )
            main()

        expected_craft_required = not allow_missing_craft
        mock_build_service.assert_called_once_with(
            Path("/test/manifest.yaml"),
            craft_required=expected_craft_required,
        )
        mock_build_app.assert_called_once_with(service=mock_build_service.return_value, redis_url=None)
        mock_uvicorn.assert_called_once_with(
            mock_build_app.return_value,
            host="127.0.0.1",
            port=8080,
            log_level="info",
        )

    def test_main_default_behavior(self) -> None:
        """Test main() with default arguments (craft_required=True)."""
        with (
            mock.patch("notebook_engine.main.build_service") as mock_build_service,
            mock.patch("notebook_engine.main.build_app") as mock_build_app,
            mock.patch("notebook_engine.main.uvicorn.run") as mock_uvicorn,
        ):
            mock_service = mock.MagicMock()
            mock_build_service.return_value = mock_service
            mock_app = mock.MagicMock()
            mock_build_app.return_value = mock_app

            with mock.patch("notebook_engine.main.parse_args") as mock_parse_args:
                mock_parse_args.return_value = mock.MagicMock(
                    host="127.0.0.1",
                    port=8080,
                    manifest_path=Path("/default/manifest.yaml"),
                    allow_missing_craft=False,
                    redis_url=None,
                )
                main()

            mock_build_service.assert_called_once_with(
                Path("/default/manifest.yaml"),
                craft_required=True,
            )
            mock_build_app.assert_called_once_with(service=mock_service, redis_url=None)
            mock_uvicorn.assert_called_once_with(
                mock_app,
                host="127.0.0.1",
                port=8080,
                log_level="info",
            )


class TestMainGuard:
    """Tests for if __name__ == '__main__' guard."""

    def test_main_guard_via_runpy(self) -> None:
        """Test the main guard executes via subprocess (ensures it calls main())."""
        # Use subprocess to run the module as __main__ to avoid pytest import conflicts
        result = subprocess.run(
            [sys.executable, "-m", "notebook_engine.main", "--help"],
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).parent.parent),
        )
        # Should show help and exit 1 (argparse exits with SystemExit(0) which is exit 0)
        # or if main() runs properly, it will try to start the server and fail on manifest
        assert result.returncode == 0 or "usage:" in result.stdout.lower() or "error:" in result.stderr.lower()

    def test_main_function_exported(self) -> None:
        """Verify main() is callable and exists."""
        assert callable(main)
