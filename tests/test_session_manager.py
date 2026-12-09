"""Tests for SessionManager."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from maya_mcp_server.client import MayaClient, MayaConnectionError
from maya_mcp_server.security import SessionLookupError
from maya_mcp_server.session_manager import SessionManager
from maya_mcp_server.types import ClientType, PortType, SessionInfo


# ============================================================================
# Fixtures
# ============================================================================


@pytest.fixture
def session_manager() -> SessionManager:
    """Create a SessionManager instance for testing."""
    return SessionManager(scan_interval=10.0, client_type=ClientType.QT)


@pytest.fixture
def mock_client() -> MagicMock:
    """Create a mock MayaClient."""
    client = MagicMock()
    client.host = "127.0.0.1"
    client.port = 50000
    client.key = "127.0.0.1:50000"
    client.ping = AsyncMock(return_value=True)
    client.session_info = AsyncMock(
        return_value=SessionInfo(
            session_key="127.0.0.1:50000",
            host="127.0.0.1",
            port=50000,
            pid=12345,
            user="testuser",
            maya_version="2024",
            scene_name="test.ma",
            scene_path="/path/to/test.ma",
        )
    )
    client.connect = AsyncMock()
    client.disconnect = AsyncMock()
    client.bootstrap = AsyncMock(return_value=client)
    client.install_stream_capture = AsyncMock()
    client.uninstall_stream_capture = AsyncMock()
    return client


# ============================================================================
# Properties Tests
# ============================================================================


class TestSessionManagerProperties:
    """Test SessionManager properties."""

    def test_init_defaults(self) -> None:
        """Test default initialization."""
        manager = SessionManager()
        assert manager.scan_interval == 10.0
        assert manager.client_type == ClientType.QT
        assert manager.session_count == 0

    def test_init_custom_values(self) -> None:
        """Test initialization with custom values."""
        manager = SessionManager(scan_interval=30.0, client_type=ClientType.NATIVE)
        assert manager.scan_interval == 30.0
        assert manager.client_type == ClientType.NATIVE

    def test_session_key(self, session_manager: SessionManager) -> None:
        """Test _session_key generates correct keys."""
        assert session_manager._session_key("127.0.0.1", 7001) == "127.0.0.1:7001"
        assert session_manager._session_key("localhost", 8000) == "localhost:8000"

    def test_session_count(self, session_manager: SessionManager, mock_client: MagicMock) -> None:
        """Test session_count property."""
        assert session_manager.session_count == 0
        session_manager._sessions["127.0.0.1:50000"] = mock_client
        assert session_manager.session_count == 1


# ============================================================================
# Start/Stop Tests
# ============================================================================


class TestStartStop:
    """Test start and stop methods."""

    @pytest.mark.asyncio
    async def test_start_scans_for_sessions(self, session_manager: SessionManager, mocker) -> None:
        """Test start calls _scan_for_sessions."""
        mock_scan = mocker.patch.object(
            session_manager, "_scan_for_sessions", new_callable=AsyncMock
        )

        await session_manager.start()
        # fork: the first scan runs in the background; tool calls wait for it
        await session_manager.wait_for_initial_scan(timeout=5)

        assert session_manager._running is True
        mock_scan.assert_called_once()
        await session_manager.stop()

    @pytest.mark.asyncio
    async def test_start_idempotent(self, session_manager: SessionManager, mocker) -> None:
        """Test start is idempotent."""
        mock_scan = mocker.patch.object(
            session_manager, "_scan_for_sessions", new_callable=AsyncMock
        )

        await session_manager.start()
        await session_manager.start()
        await session_manager.wait_for_initial_scan(timeout=5)

        # Should only scan once
        mock_scan.assert_called_once()
        await session_manager.stop()

    @pytest.mark.asyncio
    async def test_start_does_not_wait_for_a_slow_scan(
        self, session_manager: SessionManager, mocker
    ) -> None:
        """A hung Maya must not block the MCP handshake (fork)."""
        gate = asyncio.Event()

        async def slow_scan() -> None:
            await gate.wait()

        mocker.patch.object(session_manager, "_scan_for_sessions", side_effect=slow_scan)
        await asyncio.wait_for(session_manager.start(), timeout=1)
        gate.set()
        await session_manager.wait_for_initial_scan(timeout=5)
        await session_manager.stop()

    @pytest.mark.asyncio
    async def test_stop_disconnects_sessions(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Test stop disconnects all sessions."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client
        session_manager._stream_capture_installed.add("127.0.0.1:50000")
        session_manager._running = True

        await session_manager.stop()

        mock_client.disconnect.assert_called_once()
        assert session_manager._sessions == {}
        assert session_manager._stream_capture_installed == set()
        assert session_manager._running is False

    @pytest.mark.asyncio
    async def test_stop_handles_disconnect_error(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Test stop handles disconnect errors gracefully."""
        mock_client.disconnect = AsyncMock(side_effect=Exception("Disconnect failed"))
        session_manager._sessions["127.0.0.1:50000"] = mock_client
        session_manager._running = True

        # Should not raise
        await session_manager.stop()

        assert session_manager._sessions == {}


# ============================================================================
# Scan Tests
# ============================================================================


class TestScanForSessions:
    """Test _scan_for_sessions method."""

    @pytest.mark.asyncio
    async def test_scan_discovers_sessions(
        self, session_manager: SessionManager, mock_client: MagicMock, mocker
    ) -> None:
        """Test scanning discovers new sessions."""
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[
                {"address": "127.0.0.1", "port": 7001, "process_id": 12345},
            ],
        )
        mocker.patch.object(
            session_manager, "_probe_port", new_callable=AsyncMock, return_value=mock_client
        )

        await session_manager._scan_for_sessions()

        assert "127.0.0.1:50000" in session_manager._sessions
        assert session_manager._config_to_session["127.0.0.1:7001"] == "127.0.0.1:50000"

    @pytest.mark.asyncio
    async def test_scan_skips_communication_ports(
        self, session_manager: SessionManager, mocker
    ) -> None:
        """Test scanning skips ports in communication range."""
        mock_probe = mocker.patch.object(session_manager, "_probe_port", new_callable=AsyncMock)
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[
                {"address": "127.0.0.1", "port": 50500, "process_id": 12345},  # In range
                {"address": "127.0.0.1", "port": 55000, "process_id": 12345},  # In range
            ],
        )

        await session_manager._scan_for_sessions()

        mock_probe.assert_not_called()

    @pytest.mark.asyncio
    async def test_scan_skips_already_probed_config_ports(
        self, session_manager: SessionManager, mock_client: MagicMock, mocker
    ) -> None:
        """Test scanning skips config ports already used."""
        session_manager._config_to_session["127.0.0.1:7001"] = "127.0.0.1:50000"
        mock_probe = mocker.patch.object(session_manager, "_probe_port", new_callable=AsyncMock)
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[
                {"address": "127.0.0.1", "port": 7001, "process_id": 12345},
            ],
        )

        await session_manager._scan_for_sessions()

        mock_probe.assert_not_called()

    @pytest.mark.asyncio
    async def test_scan_handles_probe_failure(
        self, session_manager: SessionManager, mocker
    ) -> None:
        """Test scanning handles probe failures gracefully."""
        mocker.patch.object(
            session_manager, "_probe_port", new_callable=AsyncMock, return_value=None
        )
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[
                {"address": "127.0.0.1", "port": 7001, "process_id": 12345},
            ],
        )

        await session_manager._scan_for_sessions()

        assert session_manager.session_count == 0


# ============================================================================
# Probe Port Tests
# ============================================================================


class TestProbePort:
    """Test _probe_port method."""

    @pytest.mark.asyncio
    async def test_probe_port_success(
        self, session_manager: SessionManager, mock_client: MagicMock, mocker
    ) -> None:
        """Test successful port probing."""
        mock_maya_client = MagicMock(spec=MayaClient)
        mock_maya_client.connect = AsyncMock()
        mock_maya_client.disconnect = AsyncMock()
        mock_maya_client.bootstrap = AsyncMock(return_value=mock_client)

        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=mock_maya_client)

        result = await session_manager._probe_port("127.0.0.1", 7001)

        assert result is mock_client
        mock_maya_client.connect.assert_called_once()
        mock_maya_client.bootstrap.assert_called_once_with(client_type="qt")
        mock_maya_client.disconnect.assert_called_once()

    @pytest.mark.asyncio
    async def test_probe_port_connection_error(
        self, session_manager: SessionManager, mocker
    ) -> None:
        """Test probe returns None on connection error."""
        mock_maya_client = MagicMock(spec=MayaClient)
        mock_maya_client.connect = AsyncMock(side_effect=MayaConnectionError("Connection refused"))

        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=mock_maya_client)

        result = await session_manager._probe_port("127.0.0.1", 7001)

        assert result is None

    @pytest.mark.asyncio
    async def test_probe_port_other_error(self, session_manager: SessionManager, mocker) -> None:
        """Test probe returns None on other errors and disconnects."""
        mock_maya_client = MagicMock(spec=MayaClient)
        mock_maya_client.connect = AsyncMock()
        mock_maya_client.bootstrap = AsyncMock(side_effect=RuntimeError("Unexpected error"))
        mock_maya_client.disconnect = AsyncMock()

        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=mock_maya_client)

        result = await session_manager._probe_port("127.0.0.1", 7001)

        assert result is None
        mock_maya_client.disconnect.assert_called_once()


# ============================================================================
# Prune Tests
# ============================================================================


class TestPruneDeadSessions:
    """Test _prune_dead_sessions method."""

    @pytest.mark.asyncio
    async def test_prune_removes_dead_sessions(self, session_manager: SessionManager) -> None:
        """Test pruning removes sessions that don't respond to ping."""
        dead_client = MagicMock()
        dead_client.key = "127.0.0.1:50000"
        dead_client.ping = AsyncMock(return_value=False)
        dead_client.disconnect = AsyncMock()

        session_manager._sessions["127.0.0.1:50000"] = dead_client
        session_manager._config_to_session["127.0.0.1:7001"] = "127.0.0.1:50000"

        await session_manager._prune_dead_sessions()

        assert "127.0.0.1:50000" not in session_manager._sessions
        assert "127.0.0.1:7001" not in session_manager._config_to_session
        dead_client.disconnect.assert_called_once()

    @pytest.mark.asyncio
    async def test_prune_keeps_alive_sessions(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Test pruning keeps sessions that respond to ping."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client
        session_manager._config_to_session["127.0.0.1:7001"] = "127.0.0.1:50000"

        await session_manager._prune_dead_sessions()

        assert "127.0.0.1:50000" in session_manager._sessions

    @pytest.mark.asyncio
    async def test_prune_clears_stream_capture_if_dead(
        self, session_manager: SessionManager
    ) -> None:
        """Test pruning clears stream capture tracking if session is dead."""
        dead_client = MagicMock()
        dead_client.key = "127.0.0.1:50000"
        dead_client.ping = AsyncMock(return_value=False)
        dead_client.disconnect = AsyncMock()

        session_manager._sessions["127.0.0.1:50000"] = dead_client
        session_manager._stream_capture_installed.add("127.0.0.1:50000")

        await session_manager._prune_dead_sessions()

        assert "127.0.0.1:50000" not in session_manager._stream_capture_installed

    @pytest.mark.asyncio
    async def test_prune_handles_ping_exception(self, session_manager: SessionManager) -> None:
        """Test pruning handles ping exceptions as dead sessions."""
        error_client = MagicMock()
        error_client.key = "127.0.0.1:50000"
        error_client.ping = AsyncMock(side_effect=Exception("Connection lost"))
        error_client.disconnect = AsyncMock()

        session_manager._sessions["127.0.0.1:50000"] = error_client

        await session_manager._prune_dead_sessions()

        assert "127.0.0.1:50000" not in session_manager._sessions


# ============================================================================
# List Sessions Tests
# ============================================================================


class TestListSessions:
    """Test list_sessions method."""

    @pytest.mark.asyncio
    async def test_list_sessions_empty(self, session_manager: SessionManager) -> None:
        """Test list_sessions returns empty list when no sessions."""
        result = await session_manager.list_sessions()
        assert result == []

    @pytest.mark.asyncio
    async def test_list_sessions_returns_info(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Test list_sessions returns session info."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client

        result = await session_manager.list_sessions()

        assert len(result) == 1
        assert result[0].session_key == "127.0.0.1:50000"
        assert result[0].host == "127.0.0.1"
        assert result[0].port == 50000
        assert result[0].pid == 12345

    @pytest.mark.asyncio
    async def test_list_sessions_handles_error(self, session_manager: SessionManager) -> None:
        """Test list_sessions handles session_info errors."""
        error_client = MagicMock()
        error_client.key = "127.0.0.1:50000"
        error_client.session_info = AsyncMock(side_effect=Exception("Connection lost"))

        session_manager._sessions["127.0.0.1:50000"] = error_client

        result = await session_manager.list_sessions()

        # Should return empty list (error is logged, session will be pruned later)
        assert result == []


# ============================================================================
# Get Session Tests
# ============================================================================


class TestGetSession:
    """Test get_session method."""

    @pytest.mark.asyncio
    async def test_get_session_found(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Test get_session returns client when found."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client

        result = await session_manager.get_session("127.0.0.1", 50000)

        assert result is mock_client

    @pytest.mark.asyncio
    async def test_get_session_not_found(self, session_manager: SessionManager) -> None:
        """Test get_session returns None when not found."""
        result = await session_manager.get_session("127.0.0.1", 50000)
        assert result is None


# ============================================================================
# Get Client Tests
# ============================================================================


class TestGetClient:
    """Test get_client method."""

    @pytest.mark.asyncio
    async def test_get_client_explicit_session_key(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Test get_client with explicit session_key."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client

        result = await session_manager.get_client("127.0.0.1:50000")

        assert result is mock_client
        mock_client.install_stream_capture.assert_called_once()
        assert "127.0.0.1:50000" in session_manager._stream_capture_installed

    @pytest.mark.asyncio
    async def test_get_client_auto_select_single_session(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Test get_client auto-selects when only one session exists."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client

        result = await session_manager.get_client()

        assert result is mock_client
        mock_client.install_stream_capture.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_client_no_sessions_raises(self, session_manager: SessionManager) -> None:
        """Test get_client raises when no sessions available."""
        with pytest.raises(SessionLookupError, match="No Maya sessions available"):
            await session_manager.get_client()

    @pytest.mark.asyncio
    async def test_get_client_multiple_sessions_requires_explicit(
        self, session_manager: SessionManager
    ) -> None:
        """Test get_client raises when multiple sessions and no explicit session_key."""
        client1 = MagicMock()
        client1.key = "127.0.0.1:50000"
        client2 = MagicMock()
        client2.key = "127.0.0.1:50001"

        session_manager._sessions["127.0.0.1:50000"] = client1
        session_manager._sessions["127.0.0.1:50001"] = client2

        with pytest.raises(SessionLookupError, match="Multiple sessions available"):
            await session_manager.get_client()

    @pytest.mark.asyncio
    async def test_get_client_session_not_found(self, session_manager: SessionManager) -> None:
        """Test get_client raises when specified session not found."""
        with pytest.raises(SessionLookupError, match="Session 127.0.0.1:50000 not found"):
            await session_manager.get_client("127.0.0.1:50000")

    @pytest.mark.asyncio
    async def test_get_client_skips_stream_capture_if_installed(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Test get_client skips stream capture installation if already done."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client
        session_manager._stream_capture_installed.add("127.0.0.1:50000")

        result = await session_manager.get_client("127.0.0.1:50000")

        assert result is mock_client
        mock_client.install_stream_capture.assert_not_called()

    @pytest.mark.asyncio
    async def test_get_client_handles_stream_capture_error(
        self, session_manager: SessionManager
    ) -> None:
        """Test get_client handles stream capture installation errors."""
        client = MagicMock()
        client.key = "127.0.0.1:50000"
        client.install_stream_capture = AsyncMock(side_effect=Exception("Stream capture failed"))

        session_manager._sessions["127.0.0.1:50000"] = client

        # Should not raise, just log warning
        result = await session_manager.get_client("127.0.0.1:50000")

        assert result is client
        # Stream capture should not be marked as installed
        assert "127.0.0.1:50000" not in session_manager._stream_capture_installed


# ============================================================================
# Add Session Tests
# ============================================================================


class TestAddSession:
    """Test add_session method (T-05: bootstrap return value must be stored)."""

    @pytest.mark.asyncio
    async def test_add_session_stores_bootstrap_client(
        self, session_manager: SessionManager, mocker
    ) -> None:
        """D-013 regression: bootstrap() returns the working-port client.
        The session must store THAT client under its communication-port key,
        not the config-port client."""
        config_client = MagicMock(spec=MayaClient)
        config_client.connect = AsyncMock()
        config_client.disconnect = AsyncMock()
        config_client.key = "127.0.0.1:7001"
        work_client = MagicMock()
        work_client.key = "127.0.0.1:50000"
        config_client.bootstrap = AsyncMock(return_value=work_client)

        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=config_client)

        result = await session_manager.add_session("127.0.0.1", 7001)

        assert result is work_client
        assert session_manager._sessions["127.0.0.1:50000"] is work_client
        assert "127.0.0.1:7001" not in session_manager._sessions
        assert session_manager._config_to_session["127.0.0.1:7001"] == "127.0.0.1:50000"
        config_client.connect.assert_called_once()
        config_client.bootstrap.assert_called_once_with(client_type="qt")
        config_client.disconnect.assert_called_once()

    @pytest.mark.asyncio
    async def test_add_session_idempotent_via_config_key(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Re-adding an already-bootstrapped config port returns the session."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client
        session_manager._config_to_session["127.0.0.1:7001"] = "127.0.0.1:50000"

        result = await session_manager.add_session("127.0.0.1", 7001)

        assert result is mock_client
        mock_client.connect.assert_not_called()

    @pytest.mark.asyncio
    async def test_add_session_existing(
        self, session_manager: SessionManager, mock_client: MagicMock
    ) -> None:
        """Adding a key that is itself a live session returns it directly."""
        session_manager._sessions["127.0.0.1:50000"] = mock_client

        result = await session_manager.add_session("127.0.0.1", 50000)

        assert result is mock_client
        mock_client.connect.assert_not_called()

    @pytest.mark.asyncio
    async def test_add_session_connection_fails(
        self, session_manager: SessionManager, mocker
    ) -> None:
        """Test add_session raises on connection failure."""
        mock_maya_client = MagicMock(spec=MayaClient)
        mock_maya_client.connect = AsyncMock(side_effect=MayaConnectionError("Connection refused"))

        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=mock_maya_client)

        with pytest.raises(MayaConnectionError):
            await session_manager.add_session("127.0.0.1", 7001)

    @pytest.mark.asyncio
    async def test_add_session_bootstrap_failure_disconnects(
        self, session_manager: SessionManager, mocker
    ) -> None:
        """If bootstrap raises, the config client is still disconnected."""
        config_client = MagicMock(spec=MayaClient)
        config_client.connect = AsyncMock()
        config_client.disconnect = AsyncMock()
        config_client.key = "127.0.0.1:7001"
        config_client.bootstrap = AsyncMock(side_effect=RuntimeError("boom"))

        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=config_client)

        with pytest.raises(RuntimeError, match="boom"):
            await session_manager.add_session("127.0.0.1", 7001)

        config_client.disconnect.assert_called_once()
        assert session_manager.session_count == 0


class TestCodedSessionErrors:
    """F-1 (D-019): session lookup failures raise coded PipelineError
    subclasses so the MCP layer surfaces a [code] prefix."""

    async def test_no_sessions_raises_coded(self, session_manager) -> None:
        from maya_mcp_server.security import SessionLookupError

        with pytest.raises(SessionLookupError) as ei:
            await session_manager.get_client()
        assert ei.value.code == "session_unavailable"
        assert "[session_unavailable]" in str(ei.value)
        assert ei.value.suggestion

    async def test_unknown_session_raises_coded(self, session_manager, mock_client) -> None:
        from maya_mcp_server.security import SessionLookupError

        session_manager._sessions["127.0.0.1:50000"] = mock_client
        with pytest.raises(SessionLookupError) as ei:
            await session_manager.get_client("127.0.0.1:9999")
        assert ei.value.code == "session_unavailable"

    async def test_ambiguous_sessions_raises_coded(self, session_manager, mock_client) -> None:
        from maya_mcp_server.security import SessionLookupError

        other = MagicMock()
        other.key = "127.0.0.1:50001"
        session_manager._sessions["127.0.0.1:50000"] = mock_client
        session_manager._sessions["127.0.0.1:50001"] = other
        with pytest.raises(SessionLookupError) as ei:
            await session_manager.get_client()
        assert ei.value.code == "session_unavailable"

    async def test_init_bad_client_type_raises_coded(self) -> None:
        from maya_mcp_server.security import InputValidationError
        from maya_mcp_server.server import initialize_session_manager

        with pytest.raises(InputValidationError) as ei:
            await initialize_session_manager(client_type="bogus")
        assert ei.value.code == "invalid_input"
        assert "[invalid_input]" in str(ei.value)


# ============================================================================
# T-05: _failed_ports dedup + localhost-only scan enforcement
# ============================================================================


class TestFailedPortsDedup:
    """D-013: a config port that fails probing must not be re-probed every
    scan cycle - failures are deduplicated with a retry cooldown."""

    @pytest.mark.asyncio
    async def test_failed_port_not_reprobed_within_cooldown(self, mocker) -> None:
        mgr = SessionManager(
            scan_interval=10.0, client_type=ClientType.QT, failed_port_retry_after=60.0
        )
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[{"address": "127.0.0.1", "port": 7001, "process_id": 1}],
        )
        probe = mocker.patch.object(mgr, "_probe_port", new_callable=AsyncMock, return_value=None)

        await mgr._scan_for_sessions()
        await mgr._scan_for_sessions()
        await mgr._scan_for_sessions()

        assert probe.call_count == 1
        assert "127.0.0.1:7001" in mgr._failed_ports

    @pytest.mark.asyncio
    async def test_failed_port_retried_after_cooldown(self, mocker) -> None:
        mgr = SessionManager(
            scan_interval=10.0, client_type=ClientType.QT, failed_port_retry_after=0.0
        )
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[{"address": "127.0.0.1", "port": 7001, "process_id": 1}],
        )
        probe = mocker.patch.object(mgr, "_probe_port", new_callable=AsyncMock, return_value=None)

        await mgr._scan_for_sessions()
        await mgr._scan_for_sessions()

        assert probe.call_count == 2

    async def test_failed_record_cleared_when_port_gone(self, mocker) -> None:
        mgr = SessionManager(
            scan_interval=10.0, client_type=ClientType.QT, failed_port_retry_after=60.0
        )
        scans = iter(
            [
                [{"address": "127.0.0.1", "port": 7001, "process_id": 1}],
                [],
            ]
        )
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            side_effect=lambda: iter(next(scans)),
        )
        mocker.patch.object(mgr, "_probe_port", new_callable=AsyncMock, return_value=None)

        await mgr._scan_for_sessions()
        assert "127.0.0.1:7001" in mgr._failed_ports
        await mgr._scan_for_sessions()
        assert "127.0.0.1:7001" not in mgr._failed_ports

    async def test_successful_probe_clears_failure(self, mocker, mock_client) -> None:
        mgr = SessionManager(
            scan_interval=10.0, client_type=ClientType.QT, failed_port_retry_after=0.0
        )
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[{"address": "127.0.0.1", "port": 7001, "process_id": 1}],
        )
        probe = mocker.patch.object(mgr, "_probe_port", new_callable=AsyncMock, return_value=None)
        await mgr._scan_for_sessions()
        probe.return_value = mock_client
        await mgr._scan_for_sessions()
        assert "127.0.0.1:7001" not in mgr._failed_ports
        assert "127.0.0.1:50000" in mgr._sessions


class TestLoopbackScanEnforcement:
    """D-013: auto-discovery is localhost-only. Non-loopback listener
    addresses are skipped; unspecified (0.0.0.0/::) normalize to loopback."""

    @pytest.mark.asyncio
    async def test_scan_skips_non_loopback_address(self, mocker) -> None:
        mgr = SessionManager()
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[{"address": "192.168.1.20", "port": 7001, "process_id": 1}],
        )
        probe = mocker.patch.object(mgr, "_probe_port", new_callable=AsyncMock)

        await mgr._scan_for_sessions()

        probe.assert_not_called()
        assert mgr.session_count == 0

    @pytest.mark.asyncio
    async def test_scan_normalizes_unspecified_to_loopback(self, mocker) -> None:
        mgr = SessionManager()
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[{"address": "0.0.0.0", "port": 7001, "process_id": 1}],
        )
        probe = mocker.patch.object(mgr, "_probe_port", new_callable=AsyncMock, return_value=None)

        await mgr._scan_for_sessions()

        probe.assert_called_once_with("127.0.0.1", 7001)


class TestNonPythonExemption:
    """D-059: a port that answers the probe as non-Python goes on this
    session's do-not-probe list - it comes off only when the port stops
    LISTENing."""

    def _mel_client(self, mocker) -> MagicMock:
        client = MagicMock()
        client.connect = AsyncMock()
        client.bootstrap = AsyncMock(
            side_effect=MayaConnectionError("Port is not Python (detected: mel)")
        )
        client._port_type = PortType.MEL
        client.disconnect = AsyncMock()
        return client

    @pytest.mark.asyncio
    async def test_probe_mel_port_marks_exemption(
        self, session_manager: SessionManager, mocker
    ) -> None:
        client = self._mel_client(mocker)
        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=client)

        assert await session_manager._probe_port("127.0.0.1", 7001) is None
        assert "127.0.0.1:7001" in session_manager._non_python_ports
        client.disconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_probe_unknown_port_not_exempted(
        self, session_manager: SessionManager, mocker
    ) -> None:
        client = self._mel_client(mocker)
        client._port_type = PortType.UNKNOWN
        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=client)

        assert await session_manager._probe_port("127.0.0.1", 7001) is None
        assert session_manager._non_python_ports == set()

    @pytest.mark.asyncio
    async def test_add_session_mel_port_marks_exemption(
        self, session_manager: SessionManager, mocker
    ) -> None:
        client = self._mel_client(mocker)
        mocker.patch("maya_mcp_server.session_manager.MayaClient", return_value=client)

        with pytest.raises(MayaConnectionError):
            await session_manager.add_session("127.0.0.1", 7001)
        assert "127.0.0.1:7001" in session_manager._non_python_ports

    @pytest.mark.asyncio
    async def test_exempt_port_skipped_in_scan(
        self, session_manager: SessionManager, mocker
    ) -> None:
        session_manager._non_python_ports.add("127.0.0.1:7001")
        probe = mocker.patch.object(session_manager, "_probe_port", new_callable=AsyncMock)
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[{"address": "127.0.0.1", "port": 7001, "process_id": 1}],
        )

        await session_manager._scan_for_sessions()

        probe.assert_not_called()
        assert "127.0.0.1:7001" in session_manager._non_python_ports

    @pytest.mark.asyncio
    async def test_exemption_lifts_when_port_stops_listening(
        self, session_manager: SessionManager, mocker
    ) -> None:
        session_manager._non_python_ports.add("127.0.0.1:7001")
        mocker.patch("maya_mcp_server.session_manager.get_maya_listening_ports", return_value=[])

        await session_manager._scan_for_sessions()

        assert "127.0.0.1:7001" not in session_manager._non_python_ports


class TestPortFilter:
    """D-059: include/exclude port filter (upstream #1 workaround
    productized as MAYA_MCP_INCLUDE_PORTS / MAYA_MCP_EXCLUDE_PORTS)."""

    def test_parse_port_filter(self) -> None:
        from maya_mcp_server.session_manager import _parse_port_filter

        assert _parse_port_filter(None) is None
        assert _parse_port_filter("") is None
        assert _parse_port_filter("7001") == {7001}
        assert _parse_port_filter("7001, 7005-7007") == {7001, 7005, 7006, 7007}
        with pytest.raises(ValueError):
            _parse_port_filter("not-a-port")

    def test_env_fallback(self, monkeypatch) -> None:
        monkeypatch.setenv("MAYA_MCP_INCLUDE_PORTS", "7001,7003")
        monkeypatch.setenv("MAYA_MCP_EXCLUDE_PORTS", "7009")
        mgr = SessionManager()
        assert mgr.include_ports == {7001, 7003}
        assert mgr.exclude_ports == {7009}

    def test_ctor_overrides_env(self, monkeypatch) -> None:
        monkeypatch.setenv("MAYA_MCP_INCLUDE_PORTS", "1")
        mgr = SessionManager(include_ports={42})
        assert mgr.include_ports == {42}

    @pytest.mark.asyncio
    async def test_include_limits_probe(self, mocker) -> None:
        mgr = SessionManager(include_ports={7001})
        probe = mocker.patch.object(mgr, "_probe_port", new_callable=AsyncMock)
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[
                {"address": "127.0.0.1", "port": 7001, "process_id": 1},
                {"address": "127.0.0.1", "port": 7002, "process_id": 1},
            ],
        )

        await mgr._scan_for_sessions()

        probe.assert_awaited_once_with("127.0.0.1", 7001)

    @pytest.mark.asyncio
    async def test_exclude_skips_port(self, mocker) -> None:
        mgr = SessionManager(exclude_ports={7002})
        probe = mocker.patch.object(mgr, "_probe_port", new_callable=AsyncMock)
        mocker.patch(
            "maya_mcp_server.session_manager.get_maya_listening_ports",
            return_value=[
                {"address": "127.0.0.1", "port": 7001, "process_id": 1},
                {"address": "127.0.0.1", "port": 7002, "process_id": 1},
            ],
        )

        await mgr._scan_for_sessions()

        probe.assert_awaited_once_with("127.0.0.1", 7001)
