"""Host-side render jobs (fork): local Render.exe background jobs and Deadline.

Local preview renders run Maya's command-line renderer (Render.exe on
Windows, Render elsewhere) on a scene copy, in its own process. The Maya
window stays usable, a job can be polled and cancelled, and a timeout on the
MCP channel never touches it.

Deadline is opt-in: nothing here runs unless a deadline_* tool is called,
and submission checks first that at least one Worker can take the job.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shutil
import sys
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import platformdirs


logger = logging.getLogger(__name__)

IMAGE_EXTS = frozenset({".exr", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".iff", ".tga", ".bmp"})
_SAFE_ARG = re.compile(r"^[-A-Za-z0-9_.:,=/\\ ]{1,200}$")
_TERMINAL = frozenset({"finished", "failed", "cancelled"})


def jobs_root() -> Path:
    override = os.environ.get("MAYA_MCP_RENDER_DIR", "").strip()
    root = (
        Path(override)
        if override
        else Path(platformdirs.user_cache_dir("mcp-for-maya")) / "render_jobs"
    )
    root.mkdir(parents=True, exist_ok=True)
    return root


def find_render_executable(maya_location: str | None) -> str | None:
    """Maya's command-line renderer next to the running Maya."""
    override = os.environ.get("MAYA_MCP_RENDER_EXE", "").strip()
    if override:
        return override if Path(override).is_file() else None
    names = ["Render.exe", "Render"] if sys.platform == "win32" else ["Render", "Render.exe"]
    if maya_location:
        for name in names:
            cand = Path(maya_location) / "bin" / name
            if cand.is_file():
                return str(cand)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def validate_extra_args(extra: Sequence[str] | None) -> list[str]:
    out: list[str] = []
    for arg in extra or ():
        if not isinstance(arg, str) or not _SAFE_ARG.match(arg):
            raise ValueError(f"extra render argument not allowed: {arg!r}")
        out.append(arg)
    return out


@dataclass
class RenderJob:
    job_id: str
    command: list[str]
    output_dir: Path
    log_path: Path
    frames: list[float]
    started_at: float = field(default_factory=time.time)
    status: str = "starting"
    returncode: int | None = None
    finished_at: float | None = None
    process: asyncio.subprocess.Process | None = None
    known_images: set[str] = field(default_factory=set)
    note: str = ""

    def images(self) -> list[Path]:
        if not self.output_dir.is_dir():
            return []
        found = [
            p
            for p in self.output_dir.rglob("*")
            if p.is_file()
            and p.suffix.lower() in IMAGE_EXTS
            and str(p) not in self.known_images
            and p.stat().st_mtime >= self.started_at - 1
        ]
        return sorted(found, key=lambda p: p.stat().st_mtime)

    def log_tail(self, lines: int = 25) -> list[str]:
        # lines=0 means no log: a bare [-0:] slice would return all of it
        if lines <= 0:
            return []
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        return text.splitlines()[-lines:]

    def summary(self, log_lines: int = 25) -> dict[str, Any]:
        images = self.images()
        total = len(self.frames) or None
        end = self.finished_at or time.time()
        progress = None
        if total:
            progress = (
                round(min(1.0, len(images) / total), 3)
                if self.status not in _TERMINAL
                else (1.0 if self.status == "finished" else round(min(1.0, len(images) / total), 3))
            )
        return {
            "job_id": self.job_id,
            "status": self.status,
            "returncode": self.returncode,
            "elapsed_s": round(end - self.started_at, 1),
            "frames": total,
            "images_written": len(images),
            "progress": progress,
            "images": [str(p).replace("\\", "/") for p in images[-10:]],
            "output_dir": str(self.output_dir).replace("\\", "/"),
            "log": str(self.log_path).replace("\\", "/"),
            "log_tail": self.log_tail(log_lines),
            "note": self.note,
        }


class RenderJobManager:
    """Keeps local render processes and their state for this server process."""

    def __init__(self, max_parallel: int = 1) -> None:
        self.jobs: dict[str, RenderJob] = {}
        self.max_parallel = max_parallel
        self._watchers: set[asyncio.Task[None]] = set()

    def running(self) -> list[RenderJob]:
        return [j for j in self.jobs.values() if j.status in ("starting", "running")]

    async def start(
        self,
        command: list[str],
        output_dir: Path,
        frames: list[float],
        job_dir: Path,
        job_id: str | None = None,
        low_priority: bool = True,
    ) -> RenderJob:
        if len(self.running()) >= self.max_parallel:
            raise RuntimeError(
                f"{len(self.running())} render job(s) still running "
                f"(limit {self.max_parallel}, MAYA_MCP_RENDER_PARALLEL)"
            )
        job_id = job_id or uuid.uuid4().hex[:8]
        output_dir.mkdir(parents=True, exist_ok=True)
        log_path = job_dir / "render.log"
        job = RenderJob(
            job_id=job_id,
            command=command,
            output_dir=output_dir,
            log_path=log_path,
            frames=frames,
        )
        job.known_images = {
            str(p) for p in output_dir.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS
        }
        kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            flags = 0x00004000 if low_priority else 0  # BELOW_NORMAL_PRIORITY_CLASS
            flags |= 0x00000200  # CREATE_NEW_PROCESS_GROUP: cancel does not hit us
            kwargs["creationflags"] = flags
        else:
            kwargs["start_new_session"] = True
        log_file = log_path.open("wb")
        try:
            job.process = await asyncio.create_subprocess_exec(
                *command,
                stdout=log_file,
                stderr=asyncio.subprocess.STDOUT,
                stdin=asyncio.subprocess.DEVNULL,
                cwd=str(job_dir),
                **kwargs,
            )
        except OSError as exc:
            log_file.close()
            raise RuntimeError(f"could not start renderer: {exc}") from exc
        job.status = "running"
        self.jobs[job_id] = job
        task = asyncio.create_task(self._watch(job, log_file))
        self._watchers.add(task)
        task.add_done_callback(self._watchers.discard)
        return job

    async def _watch(self, job: RenderJob, log_file: Any) -> None:
        assert job.process is not None
        try:
            rc = await job.process.wait()
        finally:
            log_file.close()
        job.returncode = rc
        job.finished_at = time.time()
        if job.status == "cancelled":
            return
        job.status = "finished" if rc == 0 else "failed"
        if rc == 0 and job.frames and not job.images():
            job.status = "failed"
            job.note = "renderer exited 0 but wrote no images; see log_tail"

    def get(self, job_id: str) -> RenderJob:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    async def cancel(self, job_id: str) -> RenderJob:
        job = self.get(job_id)
        proc = job.process
        if job.status not in ("starting", "running") or proc is None:
            return job
        job.status = "cancelled"
        if sys.platform == "win32":
            # Render.exe starts mayabatch children: end the whole tree.
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(proc.pid),
                "/T",
                "/F",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, 15)
        try:
            await asyncio.wait_for(proc.wait(), timeout=10)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        return job

    async def shutdown(self) -> None:
        for job in self.running():
            with contextlib.suppress(Exception):
                await self.cancel(job.job_id)


def frame_list(start: float, end: float, step: float) -> list[float]:
    if step <= 0:
        raise ValueError("step must be > 0")
    if end < start:
        raise ValueError("end frame before start frame")
    frames: list[float] = []
    f = start
    while f <= end + 1e-6 and len(frames) < 100_000:
        frames.append(round(f, 4))
        f += step
    return frames


def build_render_command(
    exe: str,
    scene_copy: str,
    output_dir: Path,
    renderer: str,
    camera: str | None,
    start: float,
    end: float,
    step: float,
    project: str | None,
    extra: Sequence[str] = (),
) -> list[str]:
    cmd = [exe, "-r", renderer, "-s", f"{start:g}", "-e", f"{end:g}", "-b", f"{step:g}"]
    cmd += ["-rd", str(output_dir)]
    if project:
        cmd += ["-proj", project]
    if camera:
        cmd += ["-cam", camera]
    cmd += list(extra)
    cmd.append(scene_copy)
    return cmd


# ---------------------------------------------------------------------------
# Deadline
# ---------------------------------------------------------------------------

_DRIVE_REMOTE = 4


def is_local_path(path: str) -> bool | None:
    """True when Render Workers cannot read this path (a local drive).

    UNC paths (//server/share) are shared. A drive letter is asked of
    Windows (GetDriveTypeW: 4 = network drive); elsewhere the answer is
    None (unknown) - the server runs on the artist's Windows machine, the
    same one Maya runs on.
    """
    norm = path.replace("\\", "/")
    if norm.startswith("//"):
        return False
    match = re.match(r"^([A-Za-z]):/", norm)
    if not match:
        return None
    if sys.platform != "win32":
        return None
    import ctypes

    kernel32 = getattr(ctypes, "windll").kernel32
    drive_type = int(kernel32.GetDriveTypeW(f"{match.group(1)}:\\"))
    return drive_type != _DRIVE_REMOTE


AVAILABLE_STATES = frozenset({"idle", "rendering", "startingjob"})


def find_deadlinecommand(deadline_path: str | None = None) -> str | None:
    override = os.environ.get("MAYA_MCP_DEADLINE_COMMAND", "").strip()
    if override:
        return override if Path(override).is_file() else None
    names = ["deadlinecommand.exe", "deadlinecommand"]
    # Claude Desktop starts MCP servers without most of the user's
    # environment, so DEADLINE_PATH is often missing: fall back to the
    # default install locations.
    defaults = [
        r"C:\Program Files\Thinkbox\Deadline10\bin",
        "/opt/Thinkbox/Deadline10/bin",
        "/Applications/Thinkbox/Deadline10/Resources",
    ]
    for base in (deadline_path, os.environ.get("DEADLINE_PATH"), *defaults):
        if base:
            for name in names:
                cand = Path(base) / name
                if cand.is_file():
                    return str(cand)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


async def run_deadlinecommand(exe: str, args: Sequence[str], timeout: float = 60.0) -> str:
    proc = await asyncio.create_subprocess_exec(
        exe,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        stdin=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        raise RuntimeError(f"deadlinecommand {args[0] if args else ''} timed out after {timeout}s")
    text = out.decode("utf-8", errors="replace")
    if proc.returncode not in (0, None):
        raise RuntimeError(f"deadlinecommand failed ({proc.returncode}): {text.strip()[-500:]}")
    return text


def parse_key_values(text: str) -> list[dict[str, str]]:
    """Parse -GetSlave / -GetJob output (key=value lines, one block per item).

    A new block starts only when the block's FIRST key comes round again.
    Blank lines are ignored: Deadline's own -GetSlave example shows one
    inside a Worker's block (between the CurrentTask* and Slave* keys);
    splitting there would tear one Worker into two halves and lose its
    CurrentJob* keys. Other repeated keys stay in their block (first
    value wins).
    """
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}
    first_key: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if current and key == first_key:
            blocks.append(current)
            current, first_key = {}, None
        if first_key is None:
            first_key = key
        current.setdefault(key, value.strip())
    if current:
        blocks.append(current)
    return blocks


def _split_list(value: str) -> list[str]:
    return [v.strip().lower() for v in re.split(r"[,;]", value or "") if v.strip()]


def _first(info: dict[str, str], *keys: str) -> str:
    """First non-empty value among keys, compared case-insensitively."""
    lower = {k.lower(): v for k, v in info.items()}
    for key in keys:
        value = lower.get(key.lower(), "").strip()
        if value:
            return value
    return ""


def summarize_worker(info: dict[str, str]) -> dict[str, Any]:
    state = _first(info, "SlaveState", "SlaveStatus") or "Unknown"
    enabled = (_first(info, "SlaveEnabled", "Enabled") or "True").lower() != "false"
    return {
        "name": _first(info, "SlaveName", "Name", "HostName") or "?",
        "state": state,
        "enabled": enabled,
        "available": enabled and state.replace(" ", "").lower() in AVAILABLE_STATES,
        "pools": _split_list(info.get("Pools", "")),
        "groups": _split_list(info.get("Groups", "")),
        "current_job": _first(info, "CurrentJobName", "SlaveCurrentJobName", "JobName"),
        "current_job_id": _first(info, "CurrentJobId", "SlaveCurrentJobId", "JobId"),
        "message": _first(info, "SlaveMessage", "Message"),
    }


def _wanted(value: str | None) -> str | None:
    """A pool/group to filter on; None, '' and 'none' mean no filter."""
    if value is None or value.strip().lower() in ("", "none"):
        return None
    return value.strip().lower()


def filter_workers(
    workers: list[dict[str, Any]], pool: str | None, group: str | None
) -> list[dict[str, Any]]:
    """Workers that can take a job in this pool and group.

    A Worker renders a pool's or group's jobs only when it is assigned to
    that pool or group, so a Worker with no pools or no groups at all does
    not match a named one (it still matches 'none').
    """
    want_pool, want_group = _wanted(pool), _wanted(group)
    out = []
    for w in workers:
        if want_pool and want_pool not in w["pools"]:
            continue
        if want_group and want_group not in w["groups"]:
            continue
        out.append(w)
    return out


async def deadline_workers(exe: str, raw: bool = False) -> list[dict[str, Any]]:
    """All Workers, summarized; raw=True adds every key Deadline printed."""
    names_text = await run_deadlinecommand(exe, ["-GetSlaveNames"])
    names = [n.strip() for n in names_text.splitlines() if n.strip() and "=" not in n]
    if not names:
        return []
    detail = await run_deadlinecommand(exe, ["-GetSlave", ",".join(names)])
    seen: set[str] = set()
    workers = []
    for block in parse_key_values(detail):
        worker = summarize_worker(block)
        if worker["name"] in seen:
            continue
        seen.add(worker["name"])
        if raw:
            worker["raw"] = dict(block)
        workers.append(worker)
    return workers


_JOB_ID_ARG = re.compile(r"^[0-9a-fA-F]{24}$")

# -GetJob prints the job's settings as key=value. Task counts are read from
# whichever of these keys the installed Deadline prints.
_JOB_COUNT_KEYS = {
    "tasks": ("TaskCount",),
    "completed": ("CompletedChunks", "CompletedTasks"),
    "rendering": ("RenderingChunks", "RenderingTasks"),
    "queued": ("QueuedChunks", "QueuedTasks"),
    "pending": ("PendingChunks", "PendingTasks"),
    "failed": ("FailedChunks", "FailedTasks"),
    "suspended": ("SuspendedChunks", "SuspendedTasks"),
}


def _int_or_none(text: str) -> int | None:
    try:
        return int(float(text))
    except ValueError:
        return None


def summarize_job(info: dict[str, str]) -> dict[str, Any]:
    """The fields of a -GetJob block that answer 'how far is my job?'."""
    counts = {label: _int_or_none(_first(info, *keys)) for label, keys in _JOB_COUNT_KEYS.items()}
    total, done = counts["tasks"], counts["completed"]
    progress = round(done / total, 3) if total and done is not None else None
    return {
        "job_id": _first(info, "JobId", "ID", "Id"),
        "name": _first(info, "Name", "JobName"),
        "status": _first(info, "Status", "JobStatus", "Stat") or "Unknown",
        # Deadline 10.3: FramesList is the compact form ("0-2"), Frames the
        # expanded one ("0,1,2")
        "frames": _first(info, "FramesList", "JobFrames", "Frames"),
        "tasks": counts,
        "progress": progress,
        "errors": _int_or_none(_first(info, "ErrorReports", "Errors")),
        "pool": _first(info, "Pool"),
        "group": _first(info, "Group"),
        "submitted": _date(_first(info, "SubmitDateTimeString", "SubmitDateTime")),
        "started": _date(_first(info, "StartedDateTimeString", "StartedDateTime")),
        "completed": _date(_first(info, "CompletedDateTimeString")),
        "render_time": _first(info, "TotalRenderTime"),
        "output_dirs": _output_dirs(info),
    }


def _date(text: str) -> str:
    # Deadline prints DateTime.MinValue ("01/01/0001 00:00:00") for a date
    # that has not happened yet, e.g. the completion of a running job
    return "" if "0001" in text or "Jan 01/01" in text else text


def _output_dirs(info: dict[str, str]) -> list[str]:
    # -GetJob prints them comma-separated as OutputDirectories (read from a
    # live Deadline 10.3); OutputDirectoryN is the job-info file's spelling
    joined = _first(info, "OutputDirectories", "JobOutputDirectories")
    if joined:
        return [d.strip() for d in joined.split(",") if d.strip()]
    return [v for k, v in sorted(info.items()) if k.startswith("OutputDirectory") and v]


async def deadline_job(exe: str, job_id: str, raw: bool = False) -> dict[str, Any]:
    """Status of one Deadline job (deadlinecommand -GetJob)."""
    if not _JOB_ID_ARG.match(job_id):
        raise ValueError("job_id must be the 24-character hex id deadline_submit returned")
    text = await run_deadlinecommand(exe, ["-GetJob", job_id])
    blocks = parse_key_values(text)
    if not blocks:
        raise RuntimeError(f"Deadline knows no job {job_id}: {text.strip()[-300:]}")
    summary = summarize_job(blocks[0])
    summary["job_id"] = summary["job_id"] or job_id
    if raw:
        summary["raw"] = dict(blocks[0])
    return summary


def write_info_file(path: Path, entries: dict[str, Any]) -> None:
    lines = []
    for key, value in entries.items():
        if value is None or value == "":
            continue
        text = str(value)
        if "\n" in text or "\r" in text:
            raise ValueError(f"newline in Deadline field {key}")
        lines.append(f"{key}={text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_deadline_template(path: str | None = None) -> dict[str, dict[str, Any]]:
    """Studio submission defaults (e.g. from a customized studio submitter).

    JSON file named by MAYA_MCP_DEADLINE_TEMPLATE:
        {"job_info": {"Plugin": "...", ...}, "plugin_info": {...}}
    Template values replace the built-in MayaBatch defaults; values the
    caller passes explicitly to deadline_submit (frames, pool, group,
    priority, camera, name, scene) still win over the template.
    """
    src = path or os.environ.get("MAYA_MCP_DEADLINE_TEMPLATE", "").strip()
    if not src:
        return {"job_info": {}, "plugin_info": {}}
    import json

    try:
        data = json.loads(Path(src).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Deadline template {src!r} unreadable: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Deadline template {src!r} must be a JSON object")
    out: dict[str, dict[str, Any]] = {}
    for section in ("job_info", "plugin_info"):
        part = data.get(section, {})
        if not isinstance(part, dict):
            raise ValueError(f"Deadline template: {section} must be an object")
        out[section] = {str(k): v for k, v in part.items()}
    return out


def merge_info(
    base: dict[str, Any], template: dict[str, Any], explicit: dict[str, Any]
) -> dict[str, Any]:
    """base <- template <- explicit (None in explicit means 'not given')."""
    merged = dict(base)
    merged.update(template)
    merged.update({k: v for k, v in explicit.items() if v is not None})
    return merged


_JOB_ID_RE = re.compile(r"JobID=([0-9a-fA-F]+)")


def parse_job_id(text: str) -> str | None:
    match = _JOB_ID_RE.search(text)
    return match.group(1) if match else None
