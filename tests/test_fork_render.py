"""Fork: local render jobs, Deadline helpers, env-driven limits, execute_code envelope."""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from maya_mcp_server import render_jobs as rj
from maya_mcp_server import settings
from maya_mcp_server.security import SecurityConfig
from maya_mcp_server.types import CommandResponse


# ---------------------------------------------------------------------------
# Fake renderer: writes one PNG per frame into -rd, can be slow or fail
# ---------------------------------------------------------------------------

FAKE_RENDER = textwrap.dedent(
    """
    import sys, time, pathlib
    a = sys.argv[1:]
    get = lambda f, d=None: a[a.index(f) + 1] if f in a else d
    s, e, b = float(get("-s")), float(get("-e")), float(get("-b", "1"))
    out = pathlib.Path(get("-rd")); out.mkdir(parents=True, exist_ok=True)
    delay = float(get("-delay", "0"))
    if get("-fail"):
        print("Error: license not found"); sys.exit(3)
    f = s
    while f <= e + 1e-6:
        print(f"Rendering frame {f:g}", flush=True)
        time.sleep(delay)
        (out / f"img.{int(f):04d}.png").write_bytes(b"\\x89PNG\\r\\n\\x1a\\n")
        f += b
    print("done")
    """
)


@pytest.fixture
def fake_renderer(tmp_path: Path) -> list[str]:
    script = tmp_path / "fake_render.py"
    script.write_text(FAKE_RENDER, encoding="utf-8")
    return [sys.executable, str(script)]


async def _wait_terminal(job: rj.RenderJob, limit: float = 10.0) -> None:
    for _ in range(int(limit / 0.05)):
        if job.status in ("finished", "failed", "cancelled"):
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"job stuck in {job.status}")


class TestRenderJobs:
    async def test_job_finishes_and_reports_images(self, tmp_path, fake_renderer):
        mgr = rj.RenderJobManager()
        out = tmp_path / "images"
        cmd = rj.build_render_command(
            "X", "scene.mb", out, "redshift", "|cam|camShape", 1, 3, 1, None
        )
        cmd = fake_renderer + cmd[1:]
        job = await mgr.start(cmd, out, rj.frame_list(1, 3, 1), tmp_path, job_id="j1")
        await _wait_terminal(job)
        summary = job.summary()
        assert summary["status"] == "finished"
        assert summary["images_written"] == 3
        assert summary["progress"] == 1.0
        assert any("Rendering frame 3" in line for line in summary["log_tail"])

    async def test_failed_render_keeps_log(self, tmp_path, fake_renderer):
        mgr = rj.RenderJobManager()
        cmd = fake_renderer + ["-s", "1", "-e", "1", "-rd", str(tmp_path / "o"), "-fail", "1"]
        job = await mgr.start(cmd, tmp_path / "o", [1.0], tmp_path)
        await _wait_terminal(job)
        assert job.status == "failed"
        assert job.returncode == 3
        assert "license" in " ".join(job.log_tail())

    async def test_cancel_stops_running_job(self, tmp_path, fake_renderer):
        mgr = rj.RenderJobManager()
        cmd = fake_renderer + ["-s", "1", "-e", "50", "-rd", str(tmp_path / "o"), "-delay", "0.2"]
        job = await mgr.start(cmd, tmp_path / "o", rj.frame_list(1, 50, 1), tmp_path)
        await asyncio.sleep(0.3)
        await mgr.cancel(job.job_id)
        await _wait_terminal(job)
        assert job.status == "cancelled"
        assert job.summary()["images_written"] < 50

    async def test_parallel_limit(self, tmp_path, fake_renderer):
        mgr = rj.RenderJobManager(max_parallel=1)
        cmd = fake_renderer + ["-s", "1", "-e", "20", "-rd", str(tmp_path / "o"), "-delay", "0.1"]
        job = await mgr.start(cmd, tmp_path / "o", rj.frame_list(1, 20, 1), tmp_path)
        with pytest.raises(RuntimeError, match="still running"):
            await mgr.start(cmd, tmp_path / "o2", [1.0], tmp_path / "x")
        await mgr.cancel(job.job_id)
        await _wait_terminal(job)

    async def test_old_images_are_not_counted(self, tmp_path, fake_renderer):
        out = tmp_path / "o"
        out.mkdir()
        (out / "old.0001.png").write_bytes(b"x")
        mgr = rj.RenderJobManager()
        cmd = fake_renderer + ["-s", "5", "-e", "5", "-rd", str(out)]
        job = await mgr.start(cmd, out, [5.0], tmp_path)
        await _wait_terminal(job)
        assert [Path(p).name for p in job.summary()["images"]] == ["img.0005.png"]

    def test_log_lines_zero_means_no_log(self, tmp_path):
        log = tmp_path / "render.log"
        log.write_text("a\nb\nc\n")
        job = rj.RenderJob("j", ["x"], tmp_path, log, [1.0])
        assert job.log_tail(0) == []
        assert job.log_tail(2) == ["b", "c"]
        assert job.summary(log_lines=0)["log_tail"] == []

    def test_frame_list(self):
        assert rj.frame_list(1, 5, 2) == [1, 3, 5]
        with pytest.raises(ValueError):
            rj.frame_list(5, 1, 1)
        with pytest.raises(ValueError):
            rj.frame_list(1, 5, 0)

    def test_extra_args_are_plain_tokens(self):
        assert rj.validate_extra_args(["-gpu", "0"]) == ["-gpu", "0"]
        for bad in (["-x; del *"], ["a|b"], ["$(x)"], ["&"]):
            with pytest.raises(ValueError):
                rj.validate_extra_args(bad)

    def test_command_shape(self, tmp_path):
        cmd = rj.build_render_command(
            "R", "s.mb", tmp_path, "redshift", "cam", 10, 12, 1, "P:/projects/", ["-gpu", "0"]
        )
        assert cmd[:3] == ["R", "-r", "redshift"]
        assert cmd[-1] == "s.mb"
        assert cmd[cmd.index("-cam") + 1] == "cam"
        assert cmd[cmd.index("-proj") + 1] == "P:/projects/"

    def test_render_exe_override(self, tmp_path, monkeypatch):
        exe = tmp_path / "Render.exe"
        exe.write_text("")
        monkeypatch.setenv("MAYA_MCP_RENDER_EXE", str(exe))
        assert rj.find_render_executable(None) == str(exe)
        monkeypatch.setenv("MAYA_MCP_RENDER_EXE", str(tmp_path / "missing.exe"))
        assert rj.find_render_executable(None) is None

    def test_render_exe_from_maya_location(self, tmp_path, monkeypatch):
        monkeypatch.delenv("MAYA_MCP_RENDER_EXE", raising=False)
        (tmp_path / "bin").mkdir()
        name = "Render.exe" if sys.platform == "win32" else "Render"
        (tmp_path / "bin" / name).write_text("")
        assert rj.find_render_executable(str(tmp_path)) == str(tmp_path / "bin" / name)


# ---------------------------------------------------------------------------
# Deadline
# ---------------------------------------------------------------------------

GET_SLAVE = """\
HostName=RN-001
SlaveName=RN-001
SlaveEnabled=True
SlaveState=Idle
Pools=redshift,3d
Groups=gpu
HostName=RN-002
SlaveName=RN-002
SlaveEnabled=True
SlaveState=Offline
Pools=redshift
Groups=gpu

HostName=RN-003
SlaveName=RN-003
SlaveEnabled=False
SlaveState=Idle
Pools=cpu
Groups=
"""


class TestDeadline:
    def test_parse_blocks(self):
        blocks = rj.parse_key_values(GET_SLAVE)
        assert [b["SlaveName"] for b in blocks] == ["RN-001", "RN-002", "RN-003"]

    def test_repeated_inner_key_does_not_split_a_worker(self):
        text = "HostName=RN-004\nSlaveName=RN-004\nSlaveState=Stalled\nPools=a\nPools=b\n"
        text += "HostName=X\nSlaveName=X\nSlaveState=Idle\n"
        blocks = rj.parse_key_values(text)
        assert [b["SlaveName"] for b in blocks] == ["RN-004", "X"]
        assert blocks[0]["Pools"] == "a"

    def test_availability(self):
        workers = [rj.summarize_worker(b) for b in rj.parse_key_values(GET_SLAVE)]
        avail = {w["name"]: w["available"] for w in workers}
        assert avail == {"RN-001": True, "RN-002": False, "RN-003": False}

    def test_pool_filter(self):
        workers = [rj.summarize_worker(b) for b in rj.parse_key_values(GET_SLAVE)]
        assert [w["name"] for w in rj.filter_workers(workers, "redshift", None)] == [
            "RN-001",
            "RN-002",
        ]
        assert [w["name"] for w in rj.filter_workers(workers, "none", None)] == [
            "RN-001",
            "RN-002",
            "RN-003",
        ]

    def test_job_id(self):
        assert rj.parse_job_id("Result=Success\nJobID=65a1b2c3d4e5f6a7b8c9d0e1\n") == (
            "65a1b2c3d4e5f6a7b8c9d0e1"
        )
        assert rj.parse_job_id("Error: nope") is None

    def test_info_file_rejects_newlines(self, tmp_path):
        with pytest.raises(ValueError):
            rj.write_info_file(tmp_path / "j.job", {"Name": "a\nPlugin=Evil"})
        rj.write_info_file(tmp_path / "j.job", {"Name": "ok", "Pool": None, "Group": ""})
        assert (tmp_path / "j.job").read_text() == "Name=ok\n"

    def test_template_merge_order(self, tmp_path, monkeypatch):
        tpl = tmp_path / "studio.json"
        tpl.write_text(
            json.dumps(
                {
                    "job_info": {"Plugin": "MayaBatchStudio", "Pool": "redshift", "Priority": 70},
                    "plugin_info": {"Renderer": "redshift", "StrictErrorChecking": 0},
                }
            )
        )
        monkeypatch.setenv("MAYA_MCP_DEADLINE_TEMPLATE", str(tpl))
        t = rj.load_deadline_template()
        job = rj.merge_info(
            {"Plugin": "MayaBatch", "Priority": 50},
            t["job_info"],
            {"Pool": None, "Priority": 90, "Frames": "1-10"},
        )
        assert job == {
            "Plugin": "MayaBatchStudio",
            "Priority": 90,
            "Pool": "redshift",
            "Frames": "1-10",
        }

    def test_template_errors(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("[1]")
        with pytest.raises(ValueError):
            rj.load_deadline_template(str(bad))
        with pytest.raises(ValueError):
            rj.load_deadline_template(str(tmp_path / "missing.json"))
        assert rj.load_deadline_template("") == {"job_info": {}, "plugin_info": {}}

    def test_blank_line_inside_a_block_does_not_split_it(self):
        # Deadline's documented -GetSlave output (keys in alphabetical
        # order) has a blank line between the CurrentTask* and Slave* keys
        text = (
            "AWSInfo=\nCurrentJobId=65a1b2c3d4e5f6a7b8c9d0e1\n"
            "CurrentJobName=shot010_v003.mb lighting\nCurrentTaskStatus=Rendering\n\n"
            "SlaveName=RN-010\nSlaveState=Rendering\nPools=redshift\nGroups=gpu\n"
            "AWSInfo=\nCurrentJobId=\nCurrentJobName=\n\n"
            "SlaveName=RN-011\nSlaveState=Idle\nPools=redshift\nGroups=gpu\n"
        )
        workers = [rj.summarize_worker(b) for b in rj.parse_key_values(text)]
        assert [w["name"] for w in workers] == ["RN-010", "RN-011"]
        assert workers[0]["current_job"] == "shot010_v003.mb lighting"
        assert workers[0]["current_job_id"] == "65a1b2c3d4e5f6a7b8c9d0e1"
        assert workers[1]["current_job"] == ""

    def test_named_group_excludes_workers_without_groups(self):
        workers = [rj.summarize_worker(b) for b in rj.parse_key_values(GET_SLAVE)]
        # RN-003 has no groups: it cannot take jobs of group "gpu"
        assert [w["name"] for w in rj.filter_workers(workers, None, "gpu")] == [
            "RN-001",
            "RN-002",
        ]
        assert len(rj.filter_workers(workers, None, "none")) == 3
        nameless = {"name": "Deadline", "pools": [], "groups": [], "available": False}
        assert rj.filter_workers([nameless], "redshift", None) == []
        assert rj.filter_workers([nameless], None, None) == [nameless]

    def test_job_summary(self):
        info = {
            "JobId": "65a1b2c3d4e5f6a7b8c9d0e1",
            "Name": "shot010_v003.mb lighting",
            "Status": "Active",
            "Frames": "0-2",
            "TaskCount": "3",
            "CompletedChunks": "2",
            "RenderingChunks": "1",
            "QueuedChunks": "0",
            "FailedChunks": "0",
            "OutputDirectory0": "P:/projects/test/images",
        }
        s = rj.summarize_job(info)
        assert s["status"] == "Active" and s["name"] == "shot010_v003.mb lighting"
        assert s["tasks"]["tasks"] == 3 and s["tasks"]["completed"] == 2
        assert s["tasks"]["pending"] is None
        assert s["progress"] == pytest.approx(0.667)
        assert s["output_dirs"] == ["P:/projects/test/images"]
        assert rj.summarize_job({})["status"] == "Unknown"

    def test_job_summary_live_key_names(self):
        # key names as a live Deadline 10.3 prints them for -GetJob
        info = {
            "ID": "65a1b2c3d4e5f6a7b8c9d0e1",
            "Name": "shot010_v003.mb lighting",
            "Status": "Completed",
            "Frames": "0,1,2",
            "FramesList": "0-2",
            "TaskCount": "3",
            "CompletedChunks": "3",
            "ErrorReports": "0",
            "OutputDirectories": "P:/projects/test/images,P:/projects/test/aov",
            "TotalRenderTime": "00:03:17.0720000",
        }
        s = rj.summarize_job(info)
        assert s["job_id"] == "65a1b2c3d4e5f6a7b8c9d0e1"
        assert s["frames"] == "0-2" and s["progress"] == 1.0 and s["errors"] == 0
        assert s["output_dirs"] == ["P:/projects/test/images", "P:/projects/test/aov"]
        assert s["render_time"] == "00:03:17.0720000"
        running = rj.summarize_job({"CompletedDateTimeString": "01/01/0001 00:00:00"})
        assert running["completed"] == ""

    async def test_job_status_rejects_bad_ids(self):
        with pytest.raises(ValueError):
            await rj.deadline_job("deadlinecommand", "abc; rm -rf /")

    async def test_job_status_via_fake_deadlinecommand(self, tmp_path, monkeypatch):
        seen: list[list[str]] = []

        async def fake_run(exe, args, timeout=60.0):
            seen.append(list(args))
            return "JobId=65a1b2c3d4e5f6a7b8c9d0e1\nStatus=Completed\nTaskCount=3\n"

        monkeypatch.setattr(rj, "run_deadlinecommand", fake_run)
        out = await rj.deadline_job("dc", "65a1b2c3d4e5f6a7b8c9d0e1", raw=True)
        assert seen == [["-GetJob", "65a1b2c3d4e5f6a7b8c9d0e1"]]
        assert out["status"] == "Completed" and out["raw"]["TaskCount"] == "3"

    async def test_workers_via_fake_deadlinecommand(self, tmp_path):
        script = tmp_path / "dc.py"
        script.write_text(
            "import sys\n"
            "if sys.argv[1] == '-GetSlaveNames':\n"
            "    print('RN-001'); print('RN-002')\n"
            "else:\n"
            f"    print({GET_SLAVE!r})\n"
        )
        wrapper = tmp_path / "deadlinecommand"
        wrapper.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
        wrapper.chmod(0o755)
        if sys.platform == "win32":
            pytest.skip("shell wrapper is POSIX-only")
        workers = await rj.deadline_workers(str(wrapper))
        assert {w["name"] for w in workers} == {"RN-001", "RN-002", "RN-003"}


# ---------------------------------------------------------------------------
# Env limits
# ---------------------------------------------------------------------------


class TestSettings:
    def test_defaults(self):
        cfg = SecurityConfig.from_env({})
        assert cfg.rate_limit_write_max_calls == 20
        assert cfg.rate_limit_enabled is True
        assert cfg.pattern_exclusions == frozenset()

    def test_overrides(self):
        cfg = SecurityConfig.from_env(
            {
                "MAYA_MCP_RATE_LIMIT_WRITE": "200",
                "MAYA_MCP_RATE_LIMIT": "off",
                "MAYA_MCP_MAX_CODE_SIZE": "2000000",
                "MAYA_MCP_ALLOW_RULES": "code-subprocess, nope",
            }
        )
        assert cfg.rate_limit_write_max_calls == 200
        assert cfg.rate_limit_enabled is False
        assert cfg.max_code_size == 2_000_000
        assert ("code-subprocess", "execute_code", "code") in cfg.pattern_exclusions
        assert not any(r == "nope" for r, _, _ in cfg.pattern_exclusions)

    def test_bad_values_fall_back(self):
        assert settings.env_float("X", 5.0, {"X": "abc"}) == 5.0
        assert settings.env_float("X", 5.0, {"X": "-1"}) == 5.0
        assert settings.env_bool("X", True, {"X": "maybe"}) is True
        assert settings.response_timeout({"MAYA_MCP_TIMEOUT": "120"}) == 120.0


# ---------------------------------------------------------------------------
# execute_code tool: envelope with print output, timeout bounds, undo default
# ---------------------------------------------------------------------------


@pytest.fixture
def server_with_client(monkeypatch):
    from maya_mcp_server import server

    client = MagicMock()
    client.append_output = MagicMock()
    client.get_buffered_output = AsyncMock()
    manager = MagicMock()
    manager.get_client = AsyncMock(return_value=client)
    monkeypatch.setattr(server, "_session_manager", manager)
    fn = getattr(server.execute_code, "fn", server.execute_code)
    return fn, client


class TestExecuteCodeTool:
    async def test_plain_result_without_output(self, server_with_client):
        fn, client = server_with_client
        client.execute_code = AsyncMock(
            return_value=CommandResponse(result=[1, 2], error=None, output={"stdout": ""})
        )
        assert await fn("x", result_type="JSON") == [1, 2]
        kwargs = client.execute_code.call_args.kwargs
        assert kwargs["undo"] is True and kwargs["capture_output"] is True

    async def test_envelope_with_prints(self, server_with_client):
        fn, client = server_with_client
        client.execute_code = AsyncMock(
            return_value=CommandResponse(
                result=None, error=None, output={"stdout": "hi\n", "stderr": "", "truncated": False}
            )
        )
        assert await fn("print('hi')") == {
            "result": None,
            "stdout": "hi\n",
            "stderr": "",
            "truncated": False,
        }

    async def test_error_carries_output(self, server_with_client):
        from maya_mcp_server.client import MayaExecutionError

        fn, client = server_with_client
        client.execute_code = AsyncMock(
            return_value=CommandResponse(
                result=None,
                error={"type": "ValueError", "message": "boom", "traceback": ""},
                output={"stdout": "step 1 ok\n", "stderr": ""},
            )
        )
        with pytest.raises(MayaExecutionError, match="step 1 ok"):
            await fn("x")

    async def test_timeout_bounds(self, server_with_client, monkeypatch):
        from maya_mcp_server.security import InputValidationError

        fn, client = server_with_client
        monkeypatch.setenv("MAYA_MCP_MAX_TIMEOUT", "100")
        with pytest.raises(InputValidationError):
            await fn("x", timeout=500)
        with pytest.raises(InputValidationError):
            await fn("x", timeout=0)

    async def test_undo_can_be_switched_off(self, server_with_client, monkeypatch):
        fn, client = server_with_client
        client.execute_code = AsyncMock(return_value=CommandResponse(result=None, error=None))
        monkeypatch.setenv("MAYA_MCP_UNDO_DEFAULT", "off")
        await fn("x")
        assert client.execute_code.call_args.kwargs["undo"] is False
        await fn("x", undo=True)
        assert client.execute_code.call_args.kwargs["undo"] is True


# ---------------------------------------------------------------------------
# Maya-side render snapshot (maya_stub): the live scene is left as found
# ---------------------------------------------------------------------------


@pytest.fixture
def fork_module(maya_env):
    import importlib

    sys.modules.pop("maya_mcp_server.fork_module", None)
    fm = importlib.import_module("maya_mcp_server.fork_module")
    c = maya_env.cmds
    c.createNode("renderGlobals", name="defaultRenderGlobals")
    c.createNode("resolution", name="defaultResolution")
    c.createNode("RedshiftOptions", name="redshiftOptions")
    for plug, value in [
        ("defaultRenderGlobals.currentRenderer", "redshift"),
        ("defaultRenderGlobals.startFrame", 1.0),
        ("defaultRenderGlobals.endFrame", 100.0),
        ("defaultRenderGlobals.byFrameStep", 1.0),
        ("defaultRenderGlobals.animation", True),
        ("defaultRenderGlobals.imageFilePrefix", ""),
        ("defaultResolution.width", 1920),
        ("defaultResolution.height", 1080),
        ("defaultResolution.deviceAspectRatio", 1.777),
        ("redshiftOptions.unifiedMaxSamples", 256),
    ]:
        c.setAttr(plug, value)
    shot = c.camera(name="shotCam")
    c.camera(name="persp2")
    for cam in c.ls(type="camera"):
        c.setAttr(cam + ".renderable", True)
    c.file(modified=False)
    fm._test_shot = shot  # type: ignore[attr-defined]
    yield fm, c
    sys.modules.pop("maya_mcp_server.fork_module", None)


class TestRenderSnapshot:
    def test_settings_applied_to_copy_and_restored(self, fork_module, tmp_path):
        fm, c = fork_module
        shot_tr, cam_shape = fm._test_shot[0], fm._test_shot[1]
        out = fm.render_snapshot(
            str(tmp_path / "job" / "scene.mb"),
            camera=shot_tr,
            width=960,
            height=540,
            start=10,
            end=12,
            overrides={"redshiftOptions.unifiedMaxSamples": 32, "nope.attr": 1},
        )
        assert "error" not in out, out
        assert Path(out["scene_copy"]).is_file()
        assert out["camera"].endswith(cam_shape)
        assert "nope.attr" in out["skipped"]
        # live scene untouched
        assert c.getAttr("defaultResolution.width") == 1920
        assert c.getAttr("defaultRenderGlobals.startFrame") == 1.0
        assert c.getAttr("redshiftOptions.unifiedMaxSamples") == 256
        assert all(c.getAttr(cam + ".renderable") for cam in c.ls(type="camera"))
        assert c.file(query=True, modified=True) is False

    def test_modified_flag_kept_when_dirty(self, fork_module, tmp_path):
        fm, c = fork_module
        c.file(modified=True)
        fm.render_snapshot(str(tmp_path / "s.mb"), width=100, height=100)
        assert c.file(query=True, modified=True) is True

    def test_unknown_camera(self, fork_module, tmp_path):
        fm, _ = fork_module
        out = fm.render_snapshot(str(tmp_path / "s.mb"), camera="ghost")
        assert out["error"]["code"] == "camera_not_found"


# ---------------------------------------------------------------------------
# deadline_submit mirrors a customized studio Maya submitter
# ---------------------------------------------------------------------------

_SCENE_INFO = {
    "scene_path": "P:/projects/test/Maya2023/scenes/shot010_v003.mb",
    "scene_modified": False,
    "maya_version": "2023",
    "renderer": "redshift",
    "project": "P:/projects/test/Maya2023/",
    "images_dir": "P:/projects/test/Maya2023/images",
    "start_frame": 1001.0,
    "end_frame": 1100.0,
    "by_frame": 1.0,
    "deadline_path": "",
}


@pytest.fixture
def submit_tool(monkeypatch, tmp_path):
    from fastmcp import FastMCP

    from maya_mcp_server import fork_tools

    calls: list[tuple] = []

    async def fake_call(session_key, fn, *args, **kwargs):
        calls.append((fn, args, kwargs))
        return dict(_SCENE_INFO) if fn == "scene_render_info" else {"saved": True}

    async def fake_workers(exe):
        return [rj.summarize_worker(b) for b in rj.parse_key_values(GET_SLAVE)]

    submitted: list[list[str]] = []

    async def fake_run(exe, args, timeout=60.0):
        submitted.append(list(args))
        return "Result=Success\nJobID=abc123def456\n"

    dc = tmp_path / "deadlinecommand"
    dc.write_text("")
    monkeypatch.setenv("MAYA_MCP_DEADLINE_COMMAND", str(dc))
    monkeypatch.setenv("MAYA_MCP_RENDER_DIR", str(tmp_path / "jobs"))
    monkeypatch.delenv("MAYA_MCP_DEADLINE_TEMPLATE", raising=False)
    monkeypatch.setattr(fork_tools, "_call", fake_call)
    monkeypatch.setattr(rj, "deadline_workers", fake_workers)
    monkeypatch.setattr(rj, "run_deadlinecommand", fake_run)
    mcp = FastMCP("t")
    fork_tools.register_fork_tools(mcp)

    async def run(**kwargs):
        tool = await mcp.get_tool("deadline_submit")
        fn = getattr(tool, "fn", tool)
        return json.loads(await fn(**kwargs))

    return run, calls, submitted


class TestDeadlineSubmit:
    async def test_dry_run_matches_studio_fields(self, submit_tool):
        run, _, submitted = submit_tool
        out = await run(
            dry_run=True,
            name="lighting",
            department="3D",
            pool="redshift",
            secondary_pool="3d",
            gpu_devices="0,1",
            render_layers=["beauty", "fx"],
            camera="shotCam",
            skip_existing=True,
            pre_task_script="//fileserver/share/DeadlineRepository10/custom/scripts/Jobs/x.py",
        )
        job, plug = out["job_info"], out["plugin_info"]
        assert job["Plugin"] == "MayaBatch"
        assert job["Name"] == "shot010_v003.mb lighting"
        assert job["Department"] == "3D"
        assert job["Pool"] == "redshift" and job["SecondaryPool"] == "3d"
        assert job["Frames"] == "1001-1100"
        assert job["PreTaskScript"].endswith("/Jobs/x.py")
        assert "PreJobScript" not in job
        assert plug["Renderer"] == "Redshift"
        assert plug["SceneFile"] == _SCENE_INFO["scene_path"]
        assert plug["GPUsSelectDevices"] == "0,1"
        assert plug["RenderLayer"] == "beauty,fx"
        assert plug["Camera"] == "shotCam"
        assert plug["SkipExistingFrames"] == "True"
        assert plug["Build"] == "None" and plug["RenderSetupIncludeLights"] == 1
        assert out["available_workers"] == ["RN-001"]
        assert submitted == []

    async def test_submit_returns_job_id(self, submit_tool):
        run, _, submitted = submit_tool
        out = await run(pool="redshift")
        assert out["job_id"] == "abc123def456"
        job_file = Path(submitted[0][0])
        assert "Plugin=MayaBatch" in job_file.read_text()
        assert len(submitted[0]) == 2  # scene not attached

    async def test_dry_run_warns_about_unsaved_changes(self, submit_tool, monkeypatch):
        from maya_mcp_server import fork_tools
        from maya_mcp_server.client import MayaExecutionError

        run, _, submitted = submit_tool

        async def dirty_call(session_key, fn, *args, **kwargs):
            return dict(_SCENE_INFO, scene_modified=True)

        monkeypatch.setattr(fork_tools, "_call", dirty_call)
        out = await run(dry_run=True, pool="redshift")
        assert any("unsaved changes" in w for w in out["warnings"])
        with pytest.raises(MayaExecutionError, match="unsaved changes"):
            await run(pool="redshift")
        assert submitted == []

    async def test_refuses_without_available_worker(self, submit_tool):
        from maya_mcp_server.client import MayaExecutionError

        run, _, _ = submit_tool
        with pytest.raises(MayaExecutionError, match="no available Deadline Worker"):
            await run(pool="cpu")

    async def test_gpu_rules(self, submit_tool):
        from maya_mcp_server.security import InputValidationError

        run, _, _ = submit_tool
        with pytest.raises(InputValidationError):
            await run(dry_run=True, gpu_devices="0,")
        with pytest.raises(InputValidationError):
            await run(dry_run=True, gpu_devices="0", concurrent_tasks=2)
        with pytest.raises(InputValidationError):
            await run(dry_run=True, gpu_devices="0", gpus_per_task=1)


class TestFxUndo:
    async def test_ncache_create_is_one_undo_step(self, monkeypatch):
        from fastmcp import FastMCP

        from maya_mcp_server import fork_tools

        calls: list[tuple] = []

        async def fake_call(session_key, fn, *args, **kwargs):
            calls.append((fn, kwargs))
            return {"cache_nodes": ["c1"]}

        monkeypatch.setattr(fork_tools, "_call", fake_call)
        mcp = FastMCP("t")
        fork_tools.register_fork_tools(mcp)
        tool = await mcp.get_tool("fx_ncache_create")
        await getattr(tool, "fn", tool)(nodes=["nParticle1"], timeout=60)
        assert calls[0][0] == "ncache_create" and calls[0][1]["undo"] is True


class TestLocalPath:
    def test_unc_is_shared(self):
        assert rj.is_local_path("//fileserver/share/x.mb") is False
        assert rj.is_local_path("\\\\fileserver\\share\\x.mb") is False

    def test_relative_is_unknown(self):
        assert rj.is_local_path("scenes/x.mb") is None

    @pytest.mark.skipif(sys.platform == "win32", reason="drive type is real on Windows")
    def test_drive_letter_unknown_off_windows(self):
        assert rj.is_local_path("D:/work/x.mb") is None
