from __future__ import annotations

import os
import runpy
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
        args = parse_args([
            "--host", "0.0.0.0",
            "--port", "9000",
            "--manifest-path", "/custom/manifest.yaml",
            "--allow-missing-craft",
        ])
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
        with mock.patch("notebook_engine.main.build_service") as mock_build_service, \
             mock.patch("notebook_engine.main.build_app") as mock_build_app, \
             mock.patch("notebook_engine.main.uvicorn.run") as mock_uvicorn:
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

        args = ["--allow-missing-craft"] if allow_missing_craft else []
        with mock.patch("notebook_engine.main.parse_args") as mock_parse_args:
            mock_parse_args.return_value = mock.MagicMock(
                host="127.0.0.1",
                port=8080,
                manifest_path=Path("/test/manifest.yaml"),
                allow_missing_craft=allow_missing_craft,
            )
            main()

        expected_craft_required = not allow_missing_craft
        mock_build_service.assert_called_once_with(
            Path("/test/manifest.yaml"),
            craft_required=expected_craft_required,
        )
        mock_build_app.assert_called_once_with(service=mock_build_service.return_value)
        mock_uvicorn.assert_called_once_with(
            mock_build_app.return_value,
            host="127.0.0.1",
            port=8080,
            log_level="info",
        )

    def test_main_default_behavior(self) -> None:
        """Test main() with default arguments (craft_required=True)."""
        with mock.patch("notebook_engine.main.build_service") as mock_build_service, \
             mock.patch("notebook_engine.main.build_app") as mock_build_app, \
             mock.patch("notebook_engine.main.uvicorn.run") as mock_uvicorn:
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
                )
                main()

            mock_build_service.assert_called_once_with(
                Path("/default/manifest.yaml"),
                craft_required=True,
            )
            mock_build_app.assert_called_once_with(service=mock_service)
            mock_uvicorn.assert_called_once_with(
                mock_app,
                host="127.0.0.1",
                port=8080,
                log_level="info",
            )


class TestMainGuard:
    """Tests for if __name__ == '__main__' guard."""

    def test_main_guard_exists_in_source(self) -> None:
        """Test that the __main__ guard exists in main.py source."""
        # Read the source file directly
        source_path = Path(__file__).parent.parent / "src" / "notebook_engine" / "main.py"
        source = source_path.read_text()
        # Check that main.py contains the guard pattern
        assert '__name__' in source and '__main__' in source
        # The module should have code that calls main()
        assert 'main()' in source

    def test_main_function_exported(self) -> None:
        """Verify main() is callable and exists."""
        assert callable(main)


class TestMainModuleExecution:
    """Tests that execute main.py as a script."""

    def test_main_module_executes_when_run_as_script(self) -> None:
        """Test running main.py as __main__ with --help executes successfully."""
        import subprocess

        project_root = Path(__file__).parent.parent
        env = os.environ.copy()
        env["LO7_CRAFT_RENDER_COMMAND"] = "echo test"

        result = subprocess.run(
            [sys.executable, "-m", "notebook_engine.main", "--help"],
            cwd=project_root,
            capture_output=True,
            text=True,
            env=env,
        )

        assert result.returncode == 0
        assert "notebook-engine" in result.stdout

    def test_main_guard_via_runpy(self) -> None:
        """Cover the if __name__ == '__main__': main() line via runpy."""
        import runpy

        with mock.patch.object(sys, "argv", ["notebook_engine.main"]), \
             mock.patch("notebook_engine.cli.build_service", return_value=mock.MagicMock()), \
             mock.patch("notebook_engine.api.build_app", return_value=mock.MagicMock()), \
             mock.patch("uvicorn.run") as mock_run:
            runpy.run_module("notebook_engine.main", run_name="__main__")

        mock_run.assert_called_once()
