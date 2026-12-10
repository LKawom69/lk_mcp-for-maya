# Fork notes (LKawom69/lk_mcp-for-maya)

What this fork changes against upstream `Xxx91n/mcp-for-maya`, what was
verified against a live session, and the traps met on the way. Read this
before changing the fork; it replaces the chat history the work came from.

Verified environment: Windows, Maya 2023, Redshift 3.5.14, Deadline 10,
server started by Claude Desktop as a `uv tool` (stdio).

## Install and update

```
uv tool install --force --reinstall "git+https://github.com/LKawom69/lk_mcp-for-maya"
uv tool list --show-version-specifiers   # shows [required: git+https://...]
```

- Quit Claude Desktop completely first (tray icon). A running server holds
  `%APPDATA%\uv\tools\mcp-for-maya\Scripts`, and the install fails with
  `Access is denied (os error 5)`. Leftover processes:
  `Get-Process | Where-Object { $_.Path -like "*uv\tools\mcp-for-maya*" } | Stop-Process -Force`
- `--reinstall` is needed as long as the version number (0.8.1) does not change.
- The package installs two identical entry points, `mcp-for-maya` and
  `maya-mcp-server` (both `maya_mcp_server.__main__:main`).
- Maya needs nothing: the helper is re-bootstrapped when its source SHA changes.

## Fixes against upstream

| Problem | Fix | Where |
|---|---|---|
| After a timeout or cancelled request, every later call read the previous call's late answer (native port) or failed on an id mismatch forever (Qt channel) | Drop the connection on timeout, cancellation, short read or foreign id; reconnect lazily on the next call | `client.py` `_reset_stream` / `_ensure_connected` |
| `ModuleNotFoundError: _mcp_scene` after a Maya restart: injected-module sets (key `_default`) outlived the Maya process | Sets registered and cleared when a session is pruned or (re)found; a missing `_mcp_*` module is re-injected once and the call retried | `client.py` `register_injection_set`, `forget_injections`, `exec_module_code` |
| Rule `code-eval` blocked `mel.eval(...)` | Pattern only matches bare `eval(` and `builtins.eval(` | `security.py` |
| Server never answered the MCP handshake while Maya was busy or hung (startup scan awaited, up to the timeout per port) -> "Request timed out" in Claude Desktop | First scan runs in the background; tool calls and `list_sessions` wait for it | `session_manager.py` `wait_for_initial_scan` |
| Fallback working commandPort (headless, no Qt loop) opened as `":{port}"`, i.e. on all interfaces, against the threat model | Open and close it as `"127.0.0.1:{port}"`; setup guide snippets use the same name (PR #4) | `maya_mcp_helper.py` `start_command_port`, `client.py` `disconnect`, `connection_guide.py` |

## execute_code

- One undo chunk per call (`undo`, default from `MAYA_MCP_UNDO_DEFAULT`, on).
  Verified: cube + sphere + move gone with one `cmds.undo()`.
- `print()` output comes back: `{"result", "stdout", "stderr", "truncated"}`
  when something was printed, the plain result otherwise. On error the
  printed output is appended to the error text.
- `timeout` per call, capped by `MAYA_MCP_MAX_TIMEOUT`. On timeout the
  connection is reset; Maya keeps working and the next call waits behind it.
- Non-JSON values (`MVector`, `MMatrix`, ...) become lists or `repr`.

## Limits via environment (`settings.py`)

Set in the `env` block of the server entry in `claude_desktop_config.json`.

| Variable | Default |
|---|---|
| `MAYA_MCP_TIMEOUT` | 60 s per Maya answer |
| `MAYA_MCP_MAX_TIMEOUT` | 3600 s cap for per-call timeouts |
| `MAYA_MCP_MAX_CODE_SIZE` | 1 MiB |
| `MAYA_MCP_RATE_LIMIT` | on |
| `MAYA_MCP_RATE_LIMIT_WINDOW` / `_READ` / `_WRITE` | 60 s / 100 / 20 |
| `MAYA_MCP_BLOCK_PATTERNS` | on (off: block rules only warn) |
| `MAYA_MCP_ALLOW_RULES` | comma list of block rule ids to switch off for `execute_code`/`write_module` |
| `MAYA_MCP_UNDO_DEFAULT` | on |
| `MAYA_MCP_RENDER_EXE` | path to Render.exe if not next to `MAYA_LOCATION` |
| `MAYA_MCP_RENDER_DIR` | job folder (default: user cache dir) |
| `MAYA_MCP_RENDER_PARALLEL` | 1 local render job at a time |
| `MAYA_MCP_DEADLINE_COMMAND` | path to `deadlinecommand.exe` |
| `MAYA_MCP_DEADLINE_TEMPLATE` | JSON `{"job_info": {...}, "plugin_info": {...}}` with studio defaults |
| `MAYA_MCP_LOG_FILE` | also write the server log to this file (rotated at 2 MiB, 3 old files); same as `--log-file` |
| `MAYA_MCP_LOG_LEVEL` | level of that file, default INFO (DEBUG shows every skipped probe) |

## New tools (13)

Maya side: `fork_module.py`, injected as `_mcp_fork`. Host side:
`render_jobs.py` (processes, Deadline), registration in `fork_tools.py`.

- `scene_render_start`, `render_job_status`, `render_job_cancel` - preview
  render of a scene copy (exportAll) with Render.exe in its own process,
  below-normal priority. Settings are applied to the live scene, exported and
  restored in a `finally`; the unsaved-changes flag is restored. Images are
  named after the scene; PNG by default.
- `deadline_workers`, `deadline_submit`, `deadline_job_status` - opt-in
  only. Worker check before submitting (Idle/Rendering/StartingJob,
  enabled, pool/group match; a Worker without pools/groups does not match
  a named one). `deadline_workers` takes `name=` and `raw=True` (every key
  Deadline printed); `deadline_job_status` reads `-GetJob <id>` (status,
  task counts, progress, `raw=True` for all keys).
  Job/plugin info follow the stock Deadline Maya submitter plus common studio
  extras (Department, SecondaryPool, pre/post job+task scripts, GPU options,
  RenderLayer, Camera, SkipExistingFrames). `dry_run=True` shows both files.
  Warns when the scene or output folder is on a local drive (Windows
  `GetDriveTypeW`). Unsaved changes: the real submit refuses, `dry_run`
  warns. A real submit was run (Redshift, two render layers, 3 frames):
  one MayaBatch job, all images written by the farm.
- `fx_nparticle_emitter`, `fx_ncache_create`, `fx_ncache_list`,
  `fx_ncache_delete` (detaches only, files always kept), `fx_vdb_import`,
  `fx_mash_network`, `fx_alembic_import`.

## Facts read from the live session (do not guess these again)

- `redshiftOptions.imageFormat` is a **long**, not an enum. Every value
  verified by render: `0` iff, `1` exr, `2` png, `3` tga (32-bit,
  uncompressed), `4` jpg, `5` tif.
- `RedshiftVolumeShape`: `fileName`, `useFrameExtension`, `frameExtension`,
  `frameOffset`, `velocityGridX/Y/Z`, `velocityScale`, `gridNames`,
  `computedFileNamePattern` (e.g. `name_####.vdb`).
- `RedshiftVolume` shader (3.5): grids are chosen by **`density_name`**
  (drives scatter and absorption) and **`emission_name`**; also
  `scatter_color_name`, `absorption_color_name`, `emission_color_name`,
  `emission_mode` (0 multiply with ramp, 1 multiply with temperature,
  2 replace), `blackbody_temperature`. There are no `*Channel` attributes.
  The shader connects to `shadingEngine.volumeShader` via `outColor`.
- EmberGen VDB exports carry the grids `density` and `flames` (all float
  grids; none of the exports at hand has a velocity grid).
  `RedshiftVolumeShape.velocityGridX/Y/Z` are empty by default.
- MASH `Distribute.arrangement`: Linear=1, Radial=2, Spherical=3, Mesh=4,
  inPositionPP=5, Grid=6, Initial State=7, Paint Effects=8, Volume=9. Grid
  ignores `pointCount`; it uses `gridx/gridy/gridz`.
- `doCreateNclothCache 5 {...}` with the 16-argument list in
  `fork_module.ncache_create` works in Maya 2023 (24 frames, one mcx per
  frame + xml). Without an undo chunk Maya records it as two steps (the
  first Ctrl+Z only resets the selection, the second removes the cache
  node); `fx_ncache_create` now runs as one chunk. Files stay on disk.
- `fx_nparticle_emitter` with `emitter_type="surface"`: the emitter is
  parented under the mesh and emits across the whole surface.
- `fx_alembic_import` with `connect="<node>"`: the AlembicNode drives the
  existing node's transform; no new nodes are created.
- Deadline `-GetSlave` prints its keys alphabetically (`AWSInfo` first,
  then `CurrentJobId`, `CurrentJobName`, ...); Deadline's documented example
  shows a blank line inside a Worker's block, so blocks are no longer split
  at blank lines. Verified live: rendering Workers report `current_job` and
  `current_job_id` (a Worker that has just picked a job up can still show
  them empty for a moment).
- Deadline `-GetJob` (10.3) keys read live: `ID`, `Name`, `Status`
  (Active/Completed/...), `FramesList` (compact) and `Frames` (expanded),
  `TaskCount`, `CompletedChunks`/`RenderingChunks`/`QueuedChunks`/
  `PendingChunks`/`FailedChunks`/`SuspendedChunks`, `ErrorReports`,
  `OutputDirectories` (comma list), `TotalRenderTime`, `*DateTimeString`.
  A date that has not happened yet is printed as `01/01/0001 00:00:00`.
- `deadlinecommand -GetSlaveNames` then `-GetSlave name1,name2,...` gives
  key=value blocks; some Workers repeat inner keys and some names appear
  twice - parse blocks by their first key and de-duplicate by name.

- Connection channels (verified in Maya 2023 GUI): the command port
  (default 7001) is used only to find the session and bootstrap the helper.
  The working channel is the Qt server (localhost, port 50000-60000 chosen
  per bootstrap). Closing 7001 after the session is found does not affect
  the session. Maya treats `":7001"` and `"127.0.0.1:7001"` as two different
  ports, so close a port under the name it was opened with.
- `maya_mcp.stop_qt_server()` called inside Maya cuts the session: the
  next call fails with `Connection closed by Qt server`, the session is
  pruned, and the scanner finds Maya again once 7001 is open. A new Qt port
  is chosen then. A user-side on/off switch can use exactly this (close 7001
  plus `stop_qt_server()` = off; open 7001 = on).

## Traps

- Claude Desktop starts MCP servers **without** most of the user's
  environment: `DEADLINE_PATH` is missing. The code falls back to
  `C:\Program Files\Thinkbox\Deadline10\bin`.
- With a Deadline Remote Connection Server there is no `NetworkRoot`; the
  repository is not a folder on the client, but `deadlinecommand` works.
- A scene can count as modified right after opening (plug-ins set
  attributes on load). `deadline_submit` then refuses until it is saved;
  `save_scene=True` saves it in place.
- Local render jobs live in the server's memory. Claude Desktop restarted
  the server once during a session: the running job finished and wrote its
  images, but `render_job_status` no longer knew its id.
- The render job folder (`%LOCALAPPDATA%\mcp-for-maya\...\render_jobs`)
  was not visible from inside Maya at the path the server reported; read
  logs through `render_job_status`.
- `execute_code` cannot run `subprocess` (rule `code-subprocess`): for
  Deadline use the deadline_* tools.
- The pattern scanner is not a sandbox; do not route around it from a
  session (e.g. `getattr(mel, "eval")`) - fix the rule instead.
- Studio-specific details (server names, share paths, submitter names,
  addresses) do not belong in this public repository. Forks share one object
  store on GitHub: a pushed commit stays reachable by SHA even after the fork
  is deleted; only GitHub Support can purge it.

- The server logs to stderr, WARNING and above unless it is started with
  `-v`/`-vv`, and Claude Desktop keeps no stderr log. For a record set
  `MAYA_MCP_LOG_FILE`: the file gets INFO by default - discovery, pruned
  sessions and every failed probe with its reason (`Probe of host:port
  failed: ...`) and the cooldown before the next one. Claude Desktop installed from the website is an MSIX
  package on Windows; its data lives under
  `%LOCALAPPDATA%\Packages\Claude_<id>\LocalCache\Roaming\Claude`, and no
  `logs` folder with an MCP server log was found there.

## Tests and gates

```
uv run python -m pytest tests/ -q          # 1677 pass; one test fails only as root
uv run mypy src                            # strict, must be clean
uvx ruff@0.17.6 check . --output-format=json --exit-zero > ruff-report.json
python .github/scripts/check_ruff_budget.py ruff-report.json .github/ruff-baseline.json
python .github/scripts/check_llms_txt.py --write   # after any tool docstring change
python .github/scripts/check_tdqs_disclosure.py
```

New tests: `tests/test_fork_logging.py` (file log, probe failure lines),
`tests/test_fork_stability.py` (desync peer for both channels,
re-injection, helper undo/print), `tests/test_fork_render.py` (render jobs
with a fake renderer, Deadline parsing and `dry_run`, env limits,
render snapshot against `maya_stub`, Deadline parsing, job status,
nCache undo). Tool-count tests expect 38 tools.

## Open points

- TDQS disclosure elements for the 13 new tools (exempted until 0.9.0 in
  `.github/tdqs-elements.yaml`).
- `fx_vdb_import` with a velocity grid: needs a VDB with one (EmberGen:
  enable the velocity export). Then read which form Redshift wants in
  `velocityGridX/Y/Z` (the code puts the one vector grid name in all three).
- Keep local render job state on disk so a server restart does not lose it.
- Slow rediscovery: after the Qt server is stopped and 7001 is opened again,
  the scanner (interval 10 s) found the session only after about 1.5-2
  minutes; after a Claude Desktop restart it also did not find an
  already-open 7001 within ~40 s. `add_session(port=7001)` connects at once
  every time. Suspected: the first probe after the port reappears fails and
  `failed_port_retry_after` (60 s) holds the next try back; unconfirmed,
  because there was no log (see Traps). Next step: set `MAYA_MCP_LOG_FILE`
  (and `MAYA_MCP_LOG_LEVEL=DEBUG`), reproduce, read the probe failure
  reason, then fix the cause.
