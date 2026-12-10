"""Fork tools: local background renders, opt-in Deadline, FX helpers.

Maya-side work goes through the lazily injected _mcp_fork module
(fork_module.py); process handling stays host-side (render_jobs.py).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any

from maya_mcp_server import render_jobs as rj
from maya_mcp_server.client import (
    MayaExecutionError,
    ensure_module_injected,
    exec_module_code,
    module_call,
)
from maya_mcp_server.pipeline import TOOL_ANNOTATIONS
from maya_mcp_server.security import InputValidationError
from maya_mcp_server.settings import env_int, max_call_timeout


logger = logging.getLogger(__name__)

_MODULE_SOURCE = Path(__file__).parent / "fork_module.py"
_fork_injected: set[str] = set()

_jobs: rj.RenderJobManager | None = None

# redshiftOptions.imageFormat (a long, not an enum). Every value was checked
# with a real render (Redshift 3.5.14, Maya 2023): 0 iff, 2 png, 3 tga,
# 4 jpg, 5 tif locally; 1 exr on Deadline.
_RS_IMAGE_FORMATS = {"iff": 0, "exr": 1, "png": 2, "tga": 3, "jpg": 4, "tif": 5}

# defaultRenderGlobals.currentRenderer -> name in the Deadline Maya submitter
_DEADLINE_RENDERERS = {
    "redshift": "Redshift",
    "arnold": "Arnold",
    "vray": "Vray",
    "mayasoftware": "MayaSoftware",
    "mayahardware2": "MayaHardware2",
    "renderman": "Renderman22",
}


def job_manager() -> rj.RenderJobManager:
    global _jobs
    if _jobs is None:
        _jobs = rj.RenderJobManager(max_parallel=env_int("MAYA_MCP_RENDER_PARALLEL", 1))
    return _jobs


async def _ensure_fork_injected(client: Any, session_key: str | None) -> None:
    await ensure_module_injected(
        client,
        session_key,
        module_name="_mcp_fork",
        source_path=_MODULE_SOURCE,
        tmp_prefix="_mcp_fork_src_",
        injected_sessions=_fork_injected,
    )


def _check(result: Any) -> dict[str, Any]:
    if isinstance(result, dict) and isinstance(result.get("error"), dict):
        err = result["error"]
        msg = f"{err.get('code', 'error')}: {err.get('message', '')}"
        if err.get("suggestion"):
            msg += f" ({err['suggestion']})"
        raise MayaExecutionError(msg)
    if not isinstance(result, dict):
        raise MayaExecutionError(f"unexpected reply from Maya: {result!r}")
    return result


async def _call(
    session_key: str | None,
    fn: str,
    *args: Any,
    timeout: float | None = None,
    undo: bool = False,
    **kwargs: Any,
) -> dict[str, Any]:
    from maya_mcp_server.server import get_session_manager

    client = await get_session_manager().get_client(session_key)
    await _ensure_fork_injected(client, session_key)
    result = await exec_module_code(
        client, module_call("_mcp_fork", fn, *args, **kwargs), timeout=timeout, undo=undo
    )
    return _check(result)


def _timeout(value: float | None, default: float) -> float:
    t = default if value is None else value
    cap = max_call_timeout()
    if not (0 < t <= cap):
        raise InputValidationError(f"timeout must be > 0 and <= {cap:g}s (MAYA_MCP_MAX_TIMEOUT)")
    return t


def register_fork_tools(mcp: Any) -> None:
    """Register render, Deadline and FX tools on the FastMCP instance."""

    # ------------------------------------------------------------------ render

    @mcp.tool(annotations=TOOL_ANNOTATIONS["scene_render_start"])  # type: ignore[untyped-decorator]
    async def scene_render_start(
        camera: str | None = None,
        start: float | None = None,
        end: float | None = None,
        step: float = 1.0,
        width: int | None = None,
        height: int | None = None,
        output_dir: str | None = None,
        overrides: dict[str, Any] | None = None,
        image_format: str | None = "png",
        extra_args: list[str] | None = None,
        low_priority: bool = True,
        session_key: str | None = None,
    ) -> str:
        """Start a local preview render in the background (Render.exe, own process).

        Writes a copy of the current scene with the given settings applied
        (camera, frames, resolution, overrides), then renders that copy with
        Maya's command-line renderer and the scene's current renderer
        (Redshift here). The live scene and its unsaved-changes flag stay as
        they were; the Maya window stays usable while the job runs.

        Returns at once with a job_id; poll render_job_status, stop with
        render_job_cancel. Not Deadline: farm jobs only via deadline_submit,
        and only when the user asks for the farm.

        Args:
            camera: camera transform or shape to render (default: the
                scene's renderable cameras).
            start/end/step: frame range (default: current frame only).
            width/height: preview resolution, e.g. 960x540.
            output_dir: where images go (default: a per-job folder).
            overrides: "node.attr": value pairs applied to the copy only,
                e.g. {"redshiftOptions.unifiedMaxSamples": 64}.
            image_format: png (default) | jpg | exr | tif | tga | iff for
                Redshift previews; None keeps the scene's format.
            extra_args: additional Render.exe flags, plain tokens only.
            low_priority: run below normal CPU priority (Windows).
        """
        if (width is None) != (height is None):
            raise InputValidationError("give width and height together")
        for v in (width, height):
            if v is not None and not (16 <= v <= 16384):
                raise InputValidationError("width/height must be 16..16384")
        if overrides is not None and not all(isinstance(k, str) and "." in k for k in overrides):
            raise InputValidationError('overrides keys must be "node.attr"')
        if image_format is not None and image_format.lower() not in _RS_IMAGE_FORMATS:
            raise InputValidationError(f"image_format must be one of {sorted(_RS_IMAGE_FORMATS)}")
        try:
            extra = rj.validate_extra_args(extra_args)
        except ValueError as exc:
            raise InputValidationError(str(exc)) from exc

        info = await _call(session_key, "scene_render_info")
        if start is None:
            start = float(info.get("current_frame") or 1)
        if end is None:
            end = start
        try:
            frames = rj.frame_list(float(start), float(end), float(step))
        except ValueError as exc:
            raise InputValidationError(str(exc)) from exc
        exe = rj.find_render_executable(info.get("maya_location"))
        if exe is None:
            raise MayaExecutionError(
                "Maya's command-line renderer (Render.exe) was not found next to "
                f"MAYA_LOCATION={info.get('maya_location')!r}; set MAYA_MCP_RENDER_EXE"
            )
        job_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        job_dir = rj.jobs_root() / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        out_dir = Path(output_dir).expanduser() if output_dir else job_dir / "images"
        # The copy carries the scene's own name: Render.exe names images
        # after the file it renders (<scene>.<frame>.<ext>).
        scene_name = os.path.splitext(os.path.basename(str(info.get("scene_path") or "")))[0]
        copy_name = re.sub(r"[^A-Za-z0-9_.-]", "_", scene_name or "untitled") + ".mb"
        all_overrides = dict(overrides or {})
        if image_format is not None and str(info.get("renderer")) == "redshift":
            all_overrides.setdefault(
                "redshiftOptions.imageFormat", _RS_IMAGE_FORMATS[image_format.lower()]
            )
        snap = await _call(
            session_key,
            "render_snapshot",
            str(job_dir / copy_name),
            camera=camera,
            width=width,
            height=height,
            start=start,
            end=end,
            step=step,
            overrides=all_overrides or None,
        )
        renderer = str(snap.get("renderer") or info.get("renderer") or "redshift")
        command = rj.build_render_command(
            exe,
            str(snap["scene_copy"]),
            out_dir,
            renderer,
            snap.get("camera"),
            float(start),
            float(end),
            float(step),
            snap.get("project") or None,
            extra,
        )
        try:
            job = await job_manager().start(
                command, out_dir, frames, job_dir, job_id=job_id, low_priority=low_priority
            )
        except RuntimeError as exc:
            raise MayaExecutionError(str(exc)) from exc
        reply_obj = job.summary(log_lines=0)
        reply_obj.update(
            {
                "renderer": renderer,
                "command": command,
                "skipped_overrides": snap.get("skipped", []),
            }
        )
        return json.dumps(reply_obj, indent=2)

    @mcp.tool(annotations=TOOL_ANNOTATIONS["render_job_status"])  # type: ignore[untyped-decorator]
    async def render_job_status(job_id: str | None = None, log_lines: int = 25) -> str:
        """Status of a local render job: running/finished/failed/cancelled,
        images written so far, progress (images / frames) and the log tail.

        Without job_id: every job of this server run, newest first, no log.
        """
        mgr = job_manager()
        if job_id is None:
            jobs = sorted(mgr.jobs.values(), key=lambda j: j.started_at, reverse=True)
            return json.dumps([j.summary(log_lines=0) for j in jobs], indent=2)
        try:
            job = mgr.get(job_id)
        except KeyError:
            raise InputValidationError(f"unknown render job {job_id!r}") from None
        return json.dumps(job.summary(log_lines=max(0, min(log_lines, 400))), indent=2)

    @mcp.tool(annotations=TOOL_ANNOTATIONS["render_job_cancel"])  # type: ignore[untyped-decorator]
    async def render_job_cancel(job_id: str) -> str:
        """Stop a running local render job (the whole renderer process tree).
        Images already written stay on disk."""
        try:
            job = await job_manager().cancel(job_id)
        except KeyError:
            raise InputValidationError(f"unknown render job {job_id!r}") from None
        return json.dumps(job.summary(log_lines=5), indent=2)

    # ---------------------------------------------------------------- deadline

    async def _deadline_exe(session_key: str | None) -> str:
        exe = rj.find_deadlinecommand()
        if exe is None:
            try:
                info = await _call(session_key, "scene_render_info")
                exe = rj.find_deadlinecommand(info.get("deadline_path"))
            except Exception:
                exe = None
        if exe is None:
            raise MayaExecutionError(
                "deadlinecommand not found (DEADLINE_PATH unset); set MAYA_MCP_DEADLINE_COMMAND"
            )
        return exe

    @mcp.tool(annotations=TOOL_ANNOTATIONS["deadline_workers"])  # type: ignore[untyped-decorator]
    async def deadline_workers(
        pool: str | None = None,
        group: str | None = None,
        name: str | None = None,
        raw: bool = False,
        session_key: str | None = None,
    ) -> str:
        """List Deadline Workers with state (Idle/Rendering/Offline/Stalled...),
        enabled flag, pools, groups and the job each one is on. Read-only;
        use before deadline_submit or when the user asks whether the farm
        is up.

        Args:
            pool/group: only Workers assigned to this pool/group.
            name: only Workers whose name contains this text.
            raw: add every key Deadline printed for each Worker (for
                checking field names; combine with name to keep it short).
        """
        exe = await _deadline_exe(session_key)
        try:
            workers = await rj.deadline_workers(exe, raw=raw)
        except RuntimeError as exc:
            raise MayaExecutionError(str(exc)) from exc
        matching = rj.filter_workers(workers, pool, group)
        if name:
            matching = [w for w in matching if name.lower() in str(w["name"]).lower()]
        return json.dumps(
            {
                "workers": matching,
                "available": sum(1 for w in matching if w["available"]),
                "total": len(matching),
            },
            indent=2,
        )

    @mcp.tool(annotations=TOOL_ANNOTATIONS["deadline_submit"])  # type: ignore[untyped-decorator]
    async def deadline_submit(
        frames: str | None = None,
        camera: str | None = None,
        name: str | None = None,
        comment: str = "submitted via mcp-for-maya",
        department: str | None = None,
        pool: str | None = None,
        secondary_pool: str | None = None,
        group: str | None = None,
        priority: int = 50,
        chunk_size: int = 1,
        render_layers: list[str] | None = None,
        gpus_per_task: int = 0,
        gpu_devices: str | None = None,
        concurrent_tasks: int = 1,
        machine_limit: int = 0,
        task_timeout_minutes: int = 0,
        skip_existing: bool = False,
        submit_suspended: bool = False,
        pre_job_script: str | None = None,
        post_job_script: str | None = None,
        pre_task_script: str | None = None,
        post_task_script: str | None = None,
        save_scene: bool = False,
        attach_scene: bool = False,
        output_dir: str | None = None,
        require_available_worker: bool = True,
        dry_run: bool = False,
        session_key: str | None = None,
    ) -> str:
        """Submit the open scene to Deadline. ONLY when the user explicitly
        asks for a farm/Deadline render - previews belong to scene_render_start.

        Writes the same MayaBatch job a customized studio Maya submitter
        writes: job name = scene file name (+ name), Department,
        SecondaryPool, pre/post job+task scripts, Redshift GPU options,
        render layers, camera and SkipExistingFrames. A JSON template in
        MAYA_MCP_DEADLINE_TEMPLATE can still replace any default.

        Checks first: the scene is saved to disk (save_scene=True saves it in
        place) and at least one enabled Worker in the pool/group is
        Idle/Rendering/StartingJob - otherwise refuses unless
        require_available_worker=False. dry_run=True returns the job and
        plugin info without submitting.

        Args:
            frames: Deadline frame list, e.g. "1-100", "1,5,10-20x2"
                (default: render settings range).
            render_layers: render setup layers to render (default: all
                renderable).
            gpus_per_task / gpu_devices: Redshift GPUs; gpu_devices like
                "0" or "0,1" (then gpus_per_task must be 0 and
                concurrent_tasks 1).
            pre_job_script ...: .py files the Workers can reach, e.g. under
                //fileserver/share/DeadlineRepository10/custom/scripts/Jobs.
            attach_scene: send the scene file with the job instead of
                pointing Workers at its path (for non-shared paths).
        """
        if not (0 <= priority <= 100):
            raise InputValidationError("priority must be 0..100")
        if chunk_size < 1 or concurrent_tasks < 1 or concurrent_tasks > 16:
            raise InputValidationError("chunk_size >= 1, concurrent_tasks 1..16")
        if min(gpus_per_task, machine_limit, task_timeout_minutes) < 0:
            raise InputValidationError("gpus_per_task/machine_limit/task_timeout_minutes >= 0")
        if frames is not None and not re.fullmatch(r"[0-9x,:\- ]+", frames):
            raise InputValidationError("frames: digits, '-', ',', 'x' only, e.g. 1-100x2")
        if gpu_devices:
            if not re.fullmatch(r"\d{1,2}(,\d{1,2})*", gpu_devices):
                raise InputValidationError('gpu_devices like "0" or "0,1,2", no trailing comma')
            if gpus_per_task:
                raise InputValidationError("gpu_devices and gpus_per_task exclude each other")
            if concurrent_tasks > 1:
                raise InputValidationError("with gpu_devices, concurrent_tasks must be 1")
        for label, script in (
            ("pre_job_script", pre_job_script),
            ("post_job_script", post_job_script),
            ("pre_task_script", pre_task_script),
            ("post_task_script", post_task_script),
        ):
            if script is not None and not script.lower().endswith(".py"):
                raise InputValidationError(f"{label} must be a .py file")
        layers = None
        if render_layers:
            if not all(re.fullmatch(r"[A-Za-z0-9_:|]+", layer) for layer in render_layers):
                raise InputValidationError("render_layers: plain layer names only")
            layers = ",".join(render_layers)

        if save_scene and not dry_run:
            await _call(session_key, "save_scene")
        info = await _call(session_key, "scene_render_info")
        scene = str(info.get("scene_path") or "")
        if not scene:
            raise MayaExecutionError("the scene has never been saved; Deadline needs a file")
        unsaved = (
            "the scene has unsaved changes that Deadline would not see; "
            "save in Maya or call again with save_scene=True"
        )
        if info.get("scene_modified") and not dry_run:
            raise MayaExecutionError(unsaved)
        warnings: list[str] = []
        if info.get("scene_modified") and not save_scene:
            # dry_run must show what the real submit would refuse
            warnings.append(unsaved + " - a real submit refuses until then")
        local = rj.is_local_path(scene)
        if local is None:
            local = bool(re.match(r"^[cC]:[\\/]", scene))
        if local and not attach_scene:
            warnings.append(
                f"scene {scene} is on a local drive; Workers cannot read it - "
                "use attach_scene=True or save under a network path (a mapped project drive)"
            )
        out_dir_local = rj.is_local_path(str(output_dir or info.get("images_dir") or ""))
        if out_dir_local:
            warnings.append("output folder is on a local drive; Workers cannot write there")
        exe = await _deadline_exe(session_key)
        try:
            workers = rj.filter_workers(await rj.deadline_workers(exe), pool, group)
        except RuntimeError as exc:
            raise MayaExecutionError(f"worker check failed: {exc}") from exc
        available = [w for w in workers if w["available"]]
        if require_available_worker and not available:
            raise MayaExecutionError(
                f"no available Deadline Worker (pool={pool!r}, group={group!r}; "
                f"{len(workers)} known: "
                + ", ".join(f"{w['name']}={w['state']}" for w in workers[:10])
                + "). Start a Worker, or pass require_available_worker=False to queue anyway."
            )
        if frames is None:
            s, e, b = info["start_frame"], info["end_frame"], info.get("by_frame") or 1
            frames = f"{s:g}-{e:g}" + (f"x{b:g}" if b != 1 else "")
        out = (output_dir or info.get("images_dir") or "").replace("\\", "/")
        # studio_maya: the scene file name is the job name, the Job Name box a suffix
        job_name = os.path.basename(scene) + (f" {name}" if name else "")
        renderer = str(info.get("renderer") or "File")
        renderer = _DEADLINE_RENDERERS.get(renderer.lower(), renderer)
        try:
            template = rj.load_deadline_template()
        except ValueError as exc:
            raise InputValidationError(str(exc)) from exc
        job_info = rj.merge_info(
            {
                "Plugin": "MayaBatch",
                "Comment": comment,
                "Pool": "none",
                "Group": "none",
                "Priority": priority,
                "TaskTimeoutMinutes": 0,
                "EnableAutoTimeout": "False",
                "ConcurrentTasks": 1,
                "LimitConcurrentTasksToNumberOfCpus": "True",
                "MachineLimit": 0,
                "OnJobComplete": "Nothing",
                "ChunkSize": chunk_size,
                "OutputDirectory0": out,
            },
            template["job_info"],
            {
                "Name": job_name,
                "Department": department,
                "Pool": pool,
                "SecondaryPool": secondary_pool,
                "Group": group,
                "Priority": priority if priority != 50 else None,
                "TaskTimeoutMinutes": task_timeout_minutes or None,
                "ConcurrentTasks": concurrent_tasks if concurrent_tasks != 1 else None,
                "MachineLimit": machine_limit or None,
                "InitialStatus": "Suspended" if submit_suspended else None,
                "Frames": frames,
                "ChunkSize": chunk_size if chunk_size != 1 else None,
                "PreJobScript": pre_job_script,
                "PostJobScript": post_job_script,
                "PreTaskScript": pre_task_script,
                "PostTaskScript": post_task_script,
            },
        )
        plugin_info = rj.merge_info(
            {
                "Version": info.get("maya_version"),
                "Build": "None",
                "ProjectPath": info.get("project"),
                "StrictErrorChecking": "True",
                "UseLegacyRenderLayers": 0,
                "RenderSetupIncludeLights": 1,
                "LocalRendering": "False",
                "MaxProcessors": 0,
                "FrameNumberOffset": 0,
                "OutputFilePath": out,
                "Renderer": renderer,
                "GPUsPerTask": 0,
                "GPUsSelectDevices": "",
                "StartupScript": "",
                "CommandLineOptions": "",
                "UseOnlyCommandLineOptions": 0,
                "IgnoreError211": "False",
                "RenderLayer": "",
                "Camera": "",
                "SkipExistingFrames": "False",
            },
            template["plugin_info"],
            {
                "SceneFile": None if attach_scene else scene,
                "GPUsPerTask": gpus_per_task or None,
                "GPUsSelectDevices": gpu_devices,
                "RenderLayer": layers,
                "Camera": camera,
                "SkipExistingFrames": "True" if skip_existing else None,
            },
        )
        if dry_run:
            return json.dumps(
                {
                    "dry_run": True,
                    "template": os.environ.get("MAYA_MCP_DEADLINE_TEMPLATE") or None,
                    "job_info": {k: v for k, v in job_info.items() if v not in (None, "")},
                    "plugin_info": {k: v for k, v in plugin_info.items() if v not in (None, "")},
                    "available_workers": [w["name"] for w in available],
                    "warnings": warnings,
                },
                indent=2,
            )
        sub_dir = rj.jobs_root() / ("deadline-" + time.strftime("%Y%m%d-%H%M%S"))
        sub_dir.mkdir(parents=True, exist_ok=True)
        job_file, plugin_file = sub_dir / "maya_job_info.job", sub_dir / "maya_plugin_info.job"
        try:
            rj.write_info_file(job_file, job_info)
            rj.write_info_file(plugin_file, plugin_info)
        except ValueError as exc:
            raise InputValidationError(str(exc)) from exc
        args = [str(job_file), str(plugin_file)] + ([scene] if attach_scene else [])
        try:
            text = await rj.run_deadlinecommand(exe, args, timeout=180)
        except RuntimeError as exc:
            raise MayaExecutionError(str(exc)) from exc
        job_id = rj.parse_job_id(text)
        if job_id is None:
            raise MayaExecutionError(f"Deadline did not return a JobID: {text.strip()[-500:]}")
        return json.dumps(
            {
                "job_id": job_id,
                "name": job_name,
                "frames": frames,
                "available_workers": [w["name"] for w in available],
                "output_dir": out,
                "warnings": warnings,
            },
            indent=2,
        )

    @mcp.tool(annotations=TOOL_ANNOTATIONS["deadline_job_status"])  # type: ignore[untyped-decorator]
    async def deadline_job_status(
        job_id: str,
        raw: bool = False,
        session_key: str | None = None,
    ) -> str:
        """Status of a Deadline job (deadlinecommand -GetJob): status, task
        counts (completed/rendering/queued/failed...), progress, errors and
        output folders. Read-only. job_id is the id deadline_submit
        returned. render_job_status is for local preview renders only.

        Args:
            raw: add every key Deadline printed for the job.
        """
        exe = await _deadline_exe(session_key)
        try:
            summary = await rj.deadline_job(exe, job_id.strip(), raw=raw)
        except ValueError as exc:
            raise InputValidationError(str(exc)) from exc
        except RuntimeError as exc:
            raise MayaExecutionError(str(exc)) from exc
        return json.dumps(summary, indent=2)

    # --------------------------------------------------------------------- FX

    @mcp.tool(annotations=TOOL_ANNOTATIONS["fx_nparticle_emitter"])  # type: ignore[untyped-decorator]
    async def fx_nparticle_emitter(
        name: str = "mcp_nParticle",
        emitter_type: str = "omni",
        rate: float = 100.0,
        position: list[float] | None = None,
        surface: str | None = None,
        speed: float = 1.0,
        nucleus: str | None = None,
        session_key: str | None = None,
    ) -> str:
        """Create an emitter with an nParticle object on a nucleus solver
        (one undo step). emitter_type: omni | directional | volume | surface
        (surface needs a mesh in `surface`). Fine-tune afterwards with
        execute_code (e.g. nParticleShape attributes)."""
        result = await _call(
            session_key,
            "nparticle_emitter",
            name=name,
            emitter_type=emitter_type,
            rate=rate,
            position=position,
            surface=surface,
            speed=speed,
            nucleus=nucleus,
            undo=True,
        )
        return json.dumps(result, indent=2)

    @mcp.tool(annotations=TOOL_ANNOTATIONS["fx_ncache_create"])  # type: ignore[untyped-decorator]
    async def fx_ncache_create(
        nodes: list[str],
        directory: str | None = None,
        start: float | None = None,
        end: float | None = None,
        one_file: bool = False,
        name: str = "",
        replace: bool = True,
        timeout: float | None = None,
        session_key: str | None = None,
    ) -> str:
        """Simulate and write an nCache (mcx) for nParticle/nCloth/hair nodes,
        like nCache > Create New Cache. Blocks Maya while simulating; the
        default timeout is 1800 s (MAYA_MCP_MAX_TIMEOUT caps it).
        directory: default is the project's cache/nCache folder.

        One undo step: undo detaches the new cache nodes again. The written
        cache files always stay on disk."""
        if not nodes:
            raise InputValidationError("nodes must name at least one nParticle/nCloth")
        result = await _call(
            session_key,
            "ncache_create",
            nodes,
            directory=directory,
            start=start,
            end=end,
            one_file=one_file,
            name=name,
            replace=replace,
            timeout=_timeout(timeout, 1800.0),
            # without a chunk Maya records the cache and the selection reset
            # as separate steps: the first Ctrl+Z seemed to do nothing
            undo=True,
        )
        return json.dumps(result, indent=2)

    @mcp.tool(annotations=TOOL_ANNOTATIONS["fx_ncache_list"])  # type: ignore[untyped-decorator]
    async def fx_ncache_list(session_key: str | None = None) -> str:
        """List cacheFile nodes with path, name, enabled flag and frame range."""
        return json.dumps(await _call(session_key, "ncache_list"), indent=2)

    @mcp.tool(annotations=TOOL_ANNOTATIONS["fx_ncache_delete"])  # type: ignore[untyped-decorator]
    async def fx_ncache_delete(
        nodes: list[str],
        session_key: str | None = None,
    ) -> str:
        """Detach nCaches from nParticle/nCloth nodes so they simulate live
        again. Cache files always stay on disk."""
        result = await _call(session_key, "ncache_delete", nodes)
        return json.dumps(result, indent=2)

    @mcp.tool(annotations=TOOL_ANNOTATIONS["fx_vdb_import"])  # type: ignore[untyped-decorator]
    async def fx_vdb_import(
        path: str,
        name: str = "emberGenVDB",
        sequence: bool = True,
        frame_offset: int = 0,
        create_shader: bool = True,
        velocity_grid: str | None = None,
        velocity_scale: float | None = None,
        session_key: str | None = None,
    ) -> str:
        """Import an OpenVDB file or numbered sequence (EmberGen exports) as a
        Redshift volume (RedshiftVolumeShape), with a RedshiftVolume shader
        whose scattering/absorption/emission channels are mapped to the grids
        found (density, flames/temperature). For a sequence pass any one
        frame; the shape follows the scene frame. One undo step."""
        result = await _call(
            session_key,
            "vdb_import",
            path,
            name=name,
            sequence=sequence,
            frame_offset=frame_offset,
            create_shader=create_shader,
            velocity_grid=velocity_grid,
            velocity_scale=velocity_scale,
            undo=True,
        )
        return json.dumps(result, indent=2)

    @mcp.tool(annotations=TOOL_ANNOTATIONS["fx_mash_network"])  # type: ignore[untyped-decorator]
    async def fx_mash_network(
        geometry: list[str],
        name: str = "MASH_net",
        geometry_type: str = "Instancer",
        count: int = 10,
        distribution: str | None = None,
        distribute_mesh: str | None = None,
        nodes: list[str] | None = None,
        session_key: str | None = None,
    ) -> str:
        """Create a MASH network from source geometry (one undo step).

        geometry_type: Instancer | Repro. distribution: linear, radial,
        spherical, mesh (needs distribute_mesh), grid, initial_state, paint,
        volume. nodes: extra MASH nodes in order - random, signal, offset,
        transform, color, visibility, time, curve, placer, orient, falloff,
        replicator, id, spring, dynamics."""
        if count < 0:
            raise InputValidationError("count must be >= 0")
        result = await _call(
            session_key,
            "mash_network",
            geometry,
            name=name,
            geometry_type=geometry_type,
            count=count,
            distribution=distribution,
            distribute_mesh=distribute_mesh,
            nodes=nodes,
            undo=True,
        )
        return json.dumps(result, indent=2)

    @mcp.tool(annotations=TOOL_ANNOTATIONS["fx_alembic_import"])  # type: ignore[untyped-decorator]
    async def fx_alembic_import(
        path: str,
        mode: str = "import",
        parent: str | None = None,
        connect: str | None = None,
        fit_time_range: bool = False,
        set_to_start_frame: bool = False,
        filter_objects: str | None = None,
        group: str | None = None,
        timeout: float | None = None,
        session_key: str | None = None,
    ) -> str:
        """Import an Alembic (.abc) file (AbcImport).

        mode: import (add) | replace (replace the scene contents).
        parent: reparent under this node. connect: space-separated nodes to
        drive with the cache instead of creating new ones ("/" = all).
        filter_objects: regex of objects to import. group: put the new top
        nodes into a group of this name. Returns new root nodes and the
        AlembicNode frame range."""
        result = await _call(
            session_key,
            "alembic_import",
            path,
            mode=mode,
            parent=parent,
            connect=connect,
            fit_time_range=fit_time_range,
            set_to_start_frame=set_to_start_frame,
            filter_objects=filter_objects,
            group=group,
            timeout=_timeout(timeout, 600.0),
            undo=(mode == "import"),
        )
        return json.dumps(result, indent=2)
