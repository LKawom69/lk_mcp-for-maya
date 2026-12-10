"""Opt-in file log (fork): MAYA_MCP_LOG_FILE / MAYA_MCP_LOG_LEVEL / --log-file."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest

from maya_mcp_server import settings
from maya_mcp_server.__main__ import setup_logging
from maya_mcp_server.client import MayaClient, MayaConnectionError
from maya_mcp_server.session_manager import SessionManager


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


class TestSettings:
    def test_log_file_default_none(self) -> None:
        assert settings.log_file({}) is None

    def test_log_file_expands_home(self) -> None:
        assert settings.log_file({"MAYA_MCP_LOG_FILE": "~/mcp.log"}).endswith("mcp.log")
        assert "~" not in settings.log_file({"MAYA_MCP_LOG_FILE": "~/mcp.log"})

    @pytest.mark.parametrize(
        ("raw", "level"),
        [(None, logging.INFO), ("debug", logging.DEBUG), ("WARNING", logging.WARNING)],
    )
    def test_log_level(self, raw: str | None, level: int) -> None:
        env = {} if raw is None else {"MAYA_MCP_LOG_LEVEL": raw}
        assert settings.log_level(env) == level

    def test_bad_log_level_falls_back_to_info(self) -> None:
        assert settings.log_level({"MAYA_MCP_LOG_LEVEL": "chatty"}) == logging.INFO


class TestSetupLogging:
    def test_without_file_only_stderr(self, monkeypatch) -> None:
        monkeypatch.delenv("MAYA_MCP_LOG_FILE", raising=False)
        assert setup_logging(0) is None
        assert logging.getLogger().level == logging.WARNING

    def test_file_gets_info_while_stderr_stays_at_warning(self, tmp_path, monkeypatch) -> None:
        log = tmp_path / "sub" / "server.log"
        monkeypatch.setenv("MAYA_MCP_LOG_FILE", str(log))
        monkeypatch.delenv("MAYA_MCP_LOG_LEVEL", raising=False)
        assert setup_logging(0) == str(log)
        logging.getLogger("maya_mcp_server.session_manager").info("Discovered Maya session")
        logging.getLogger("maya_mcp_server.session_manager").debug("not in the file")
        for handler in logging.getLogger().handlers:
            handler.flush()
        text = log.read_text(encoding="utf-8")
        assert "Discovered Maya session" in text and "not in the file" not in text
        stderr = [
            h
            for h in logging.getLogger().handlers
            if type(h) is logging.StreamHandler  # the file handler subclasses it
        ]
        assert stderr and stderr[0].level == logging.WARNING

    def test_cli_path_wins_and_debug_level(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("MAYA_MCP_LOG_FILE", str(tmp_path / "env.log"))
        monkeypatch.setenv("MAYA_MCP_LOG_LEVEL", "DEBUG")
        cli = tmp_path / "cli.log"
        assert setup_logging(0, str(cli)) == str(cli)
        logging.getLogger("x").debug("probe detail")
        for handler in logging.getLogger().handlers:
            handler.flush()
        assert "probe detail" in cli.read_text(encoding="utf-8")
        assert not (tmp_path / "env.log").exists()

    def test_unusable_path_does_not_stop_the_server(self, tmp_path, capsys) -> None:
        blocker = tmp_path / "a_file"
        blocker.write_text("x")
        assert setup_logging(0, str(blocker / "server.log")) is None
        assert "cannot open log file" in capsys.readouterr().err


class TestProbeLogging:
    @pytest.mark.asyncio
    async def test_failed_probe_is_logged_at_info(self, mocker, caplog) -> None:
        client = MagicMock(spec=MayaClient)
        client.connect = AsyncMock(side_effect=MayaConnectionError("Connection refused"))
        client.disconnect = AsyncMock()
        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=client)
        manager = SessionManager()
        with caplog.at_level(logging.INFO, logger="maya_mcp_server.session_manager"):
            assert await manager._probe_port("127.0.0.1", 7001) is None
        assert "Probe of 127.0.0.1:7001 failed:" in caplog.text
        assert "Connection refused" in caplog.text

    @pytest.mark.asyncio
    async def test_cooldown_is_logged(self, mocker, caplog) -> None:
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[{"address": "127.0.0.1", "port": 7001, "process_id": 1}],
        )
        manager = SessionManager()
        mocker.patch.object(manager, "_probe_port", new_callable=AsyncMock, return_value=None)
        with caplog.at_level(logging.DEBUG, logger="maya_mcp_server.session_manager"):
            await manager._scan_for_sessions()
            await manager._scan_for_sessions()
        assert "next probe in 60s" in caplog.text
        assert "next probe after 60s" in caplog.text
        assert manager._probe_port.await_count == 1
