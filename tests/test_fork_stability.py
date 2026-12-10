"""Fork fixes: stream desync after timeout/cancel, stale injection state,
per-call undo chunk and print() capture.

The desync tests drive a real asyncio peer that answers like Maya does: one
request at a time, in order, even when the client stopped waiting. Before the
fix the next call read the previous call's answer (native port) or failed on
an id mismatch forever (Qt channel).
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest

from maya_mcp_server import client as client_mod
from maya_mcp_server import maya_mcp_helper as helper
from maya_mcp_server.client import (
    MayaClient,
    MayaQtClient,
    MayaTimeoutError,
    ensure_module_injected,
    exec_module_code,
    forget_injections,
    module_call,
)
from maya_mcp_server.types import CommandResponse, ResultType


SLOW_S = 0.6
TIMEOUT_S = 0.2


# ---------------------------------------------------------------------------
# Peers that behave like Maya: serial, late answers still arrive
# ---------------------------------------------------------------------------


class _SerialPeer:
    def __init__(self, framed: bool) -> None:
        self.framed = framed
        self.connections = 0
        self._server: asyncio.base_events.Server | None = None
        self.port = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._conn, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    @staticmethod
    def _answer(code: str) -> Any:
        return f"answer:{code}"

    async def _conn(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        try:
            while True:
                if self.framed:
                    header = await reader.readexactly(helper.FRAME_HEADER_SIZE)
                    req = json.loads(await reader.readexactly(int.from_bytes(header, "big")))
                    if req["method"] == "ping":
                        out = {"id": req["id"], "result": "pong", "error": None}
                    else:
                        code = req["params"].get("code", "")
                        if "slow" in code:
                            await asyncio.sleep(SLOW_S)
                        out = {"id": req["id"], "result": self._answer(code), "error": None}
                    writer.write(helper.encode_frame(json.dumps(out).encode()))
                else:
                    line = (await reader.readline()).decode()
                    if not line:
                        return
                    if line.strip() == "1+1":
                        writer.write(b"2\n\x00")
                        await writer.drain()
                        continue
                    match = re.search(r"execute\('([^']*)'", line)
                    code = match.group(1) if match else line.strip()
                    if "slow" in code:
                        await asyncio.sleep(SLOW_S)
                    body = json.dumps({"result": self._answer(code), "error": None})
                    writer.write(body.encode() + b"\n\x00")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


@pytest.fixture(params=["native", "qt"])
async def serial_client(request):
    framed = request.param == "qt"
    peer = _SerialPeer(framed=framed)
    await peer.start()
    cls = MayaQtClient if framed else MayaClient
    c = cls("127.0.0.1", peer.port, timeout=TIMEOUT_S)
    await c.connect()
    try:
        yield c, peer
    finally:
        await c.disconnect()
        await peer.stop()


class TestNoDesyncAfterTimeout:
    async def test_next_call_gets_its_own_answer(self, serial_client):
        c, peer = serial_client
        with pytest.raises(MayaTimeoutError, match="reset"):
            await c.execute_code("slow_render()")
        # wait until the late answer has certainly been sent
        await asyncio.sleep(SLOW_S + 0.1)
        for code in ("a()", "b()", "c()"):
            r = await c.execute_code(code, timeout=2.0)
            assert r.result == f"answer:{code}"
        assert peer.connections == 2  # one reconnect, not one per call

    async def test_per_call_timeout_overrides_default(self, serial_client):
        c, _ = serial_client
        r = await c.execute_code("slow_ok()", timeout=2.0)
        assert r.result == "answer:slow_ok()"

    async def test_cancelled_request_does_not_poison_channel(self, serial_client):
        c, _ = serial_client
        task = asyncio.create_task(c.execute_code("slow_cancelled()", timeout=5.0))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(SLOW_S + 0.1)
        r = await c.execute_code("after()", timeout=2.0)
        assert r.result == "answer:after()"

    async def test_ping_after_timeout(self, serial_client):
        c, _ = serial_client
        with pytest.raises(MayaTimeoutError):
            await c.execute_code("slow()")
        await asyncio.sleep(SLOW_S + 0.1)
        assert await c.ping() is True

    async def test_deliberate_disconnect_does_not_reconnect(self, serial_client):
        c, _ = serial_client
        await c.disconnect()
        with pytest.raises(Exception, match="[Nn]ot connected"):
            await c.execute_code("x()")


# ---------------------------------------------------------------------------
# Stale injection state after a Maya restart
# ---------------------------------------------------------------------------


class _RestartableMaya:
    """Fake framed client whose Maya side can 'restart' (lose modules)."""

    framed_channel = True
    key = "127.0.0.1:50001"

    def __init__(self) -> None:
        self.modules: set[str] = set()
        self.writes = 0

    def restart(self) -> None:
        self.modules.clear()

    async def write_module(self, name: str, code: str, overwrite: bool = False) -> str:
        self.modules.add(name)
        self.writes += 1
        return "ok"

    async def execute_code(
        self, code: str, result_type: ResultType | str = ResultType.NONE
    ) -> CommandResponse:
        m = re.search(r"import (?:json, )?(_mcp_\w+)", code)
        if m and m.group(1) not in self.modules:
            return CommandResponse(
                result=None,
                error={
                    "type": "builtins.ModuleNotFoundError",
                    "message": f"No module named '{m.group(1)}'",
                },
            )
        return CommandResponse(result=json.dumps({"ok": True}), error=None)


@pytest.fixture
def fake_module(tmp_path: Path) -> Path:
    src = tmp_path / "_mcp_forktest.py"
    src.write_text("def hello():\n    return {'ok': True}\n", encoding="utf-8")
    return src


class TestInjectionSurvivesRestart:
    async def test_missing_module_is_reinjected_once(self, fake_module):
        injected: set[str] = set()
        maya = _RestartableMaya()
        kwargs = dict(
            module_name="_mcp_forktest",
            source_path=fake_module,
            tmp_prefix="_mcp_forktest_",
            injected_sessions=injected,
        )
        await ensure_module_injected(maya, None, **kwargs)
        assert "_default" in injected and maya.writes == 1

        maya.restart()  # host still believes "_default" is injected
        await ensure_module_injected(maya, None, **kwargs)
        assert maya.writes == 1  # cache hit, as before

        result = await exec_module_code(maya, module_call("_mcp_forktest", "hello"))
        assert result == {"ok": True}
        assert maya.writes == 2

    async def test_forget_injections_clears_default_key(self, fake_module):
        injected: set[str] = set()
        maya = _RestartableMaya()
        await ensure_module_injected(
            maya,
            None,
            module_name="_mcp_forktest",
            source_path=fake_module,
            tmp_prefix="_mcp_forktest_",
            injected_sessions=injected,
        )
        forget_injections(maya.key)
        assert "_default" not in injected
        assert injected in client_mod._INJECTION_SETS or any(
            s is injected for s in client_mod._INJECTION_SETS
        )

    async def test_unknown_module_error_is_not_retried(self):
        maya = _RestartableMaya()
        resp = CommandResponse(
            result=None, error={"message": "No module named '_mcp_not_registered_xyz'"}
        )
        assert client_mod._missing_helper_module(resp) is None
        assert maya.writes == 0


# ---------------------------------------------------------------------------
# Maya-side execute(): undo chunk, print capture, JSON fallback
# ---------------------------------------------------------------------------


class TestHelperExecute:
    def test_print_output_returned(self):
        out = json.loads(helper.execute("print('hello')\n1+1", "JSON", capture_output=True))
        assert out["error"] is None
        assert json.loads(out["result"]) == 2
        assert out["output"]["stdout"] == "hello\n"
        assert out["output"]["truncated"] is False

    def test_no_output_key_without_capture(self):
        out = json.loads(helper.execute("1+1", "JSON"))
        assert "output" not in out

    def test_streams_restored_after_error(self):
        import sys

        before = sys.stdout
        out = json.loads(
            helper.execute("print('x'); raise ValueError('boom')", capture_output=True)
        )
        assert sys.stdout is before
        assert out["error"]["message"] == "boom"
        assert out["output"]["stdout"] == "x\n"

    def test_non_json_result_falls_back(self):
        code = "class V:\n    def __iter__(self):\n        return iter([1.0, 2.0, 3.0])\nV()"
        out = json.loads(helper.execute(code, "JSON"))
        assert out["error"] is None
        assert json.loads(out["result"]) == [1.0, 2.0, 3.0]

    def test_undo_chunk_wraps_call(self, maya_env):
        maya_env.cmds.undoInfo(state=True)
        maya_env.scene.undo_calls.clear()
        out = json.loads(
            helper.execute("x = 1", undo=True, capture_output=True, undo_name="mcp_test")
        )
        calls = maya_env.scene.undo_calls
        assert any(c.get("openChunk") and c.get("chunkName") == "mcp_test" for c in calls)
        assert calls[-1].get("closeChunk") is True
        assert out["undo_chunk"] is True

    def test_undo_chunk_closed_on_error(self, maya_env):
        maya_env.cmds.undoInfo(state=True)
        maya_env.scene.undo_calls.clear()
        helper.execute("raise RuntimeError('x')", undo=True)
        assert maya_env.scene.undo_calls[-1].get("closeChunk") is True

    def test_dispatch_passes_flags(self):
        resp = helper.dispatch_request(
            {
                "id": "r1",
                "method": "execute",
                "params": {"code": "print(3)", "result_type": "NONE", "capture_output": True},
            }
        )
        assert resp["output"]["stdout"] == "3\n"
