"""Unified security pipeline: every tool call goes through validate,
rate-limit, pattern scan, safe_mode code allowlist, dispatch and call record.

One FastMCP middleware funnels every tool call through:
    input validation -> rate limit -> pattern scan -> safe_mode code allowlist ->
    dispatch -> disclosure -> call record.

TOOL_ANNOTATIONS is the single source for each tool's four MCP hints;
the same map drives the read/write rate-limit bucket classification.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import mcp.types as mt
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext


try:
    from fastmcp.tools.base import Tool, ToolResult  # fastmcp 4.x
except ImportError:  # pragma: no cover - exercised by the other resolution arm
    from fastmcp.tools import Tool, ToolResult  # fastmcp 2.x

from maya_mcp_server.security import (
    SAFE_MODE_BOUNDARY_LINE,
    SAFE_MODE_ENV_FLAG,
    SAFE_MODE_RESULT_FIELD,
    SAFE_MODE_RESULT_VALUE,
    SAFE_MODE_TOOLS,
    AuditLogger,
    PatternBlockedError,
    PipelineError,
    PolicyDisabledError,
    RateLimiter,
    RateLimitExceededError,
    SafeModeRejectedError,
    SecurityConfig,
    build_audit_event,
    scan_safe_mode_code,
    scan_tool_params,
    validate_code_size,
    validate_session_key,
)


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tool annotations \u2014 the single matrix. All 25 tools, all four hints.
# read_only_hint also drives the read/write rate-limit bucket.
# ---------------------------------------------------------------------------

_READ = mt.ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_WRITE_SAFE = mt.ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=False,
)
# scene_plan with its opt-in recommend_assets path: same write class as
# _WRITE_SAFE, but the recommendation pass may reach the Poly Haven search
# index on the host (search only — no download, no import), so open-world
# must be honest (Q4 of #31).
_WRITE_SAFE_NET = mt.ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
_WRITE_DESTRUCTIVE = mt.ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=False,
)

_READ_NET = mt.ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)
_WRITE_NET_IDEMPOTENT = mt.ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

TOOL_ANNOTATIONS: dict[str, mt.ToolAnnotations] = {
    # read-only tools (13)
    "list_sessions": _READ,
    "scene_snapshot": _READ,
    "scene_inspect": _READ,
    "scene_measure": _READ,
    "scene_assert": _READ,
    "scene_validate": _READ,
    "scene_checkpoint_list": _READ,
    "scene_aesthetics": _READ,
    "scene_review": _READ,
    # scene-graph introspection: read-only DG queries
    "scene_describe": _READ,
    "scene_nodes": _READ,
    # check by looking: putting everything back makes readOnly honest
    "scene_viewport_snapshot": _READ,
    "scene_render_preview": _READ,
    # mutation-class tools: scene/filesystem effects, not destructive (7)
    "scene_checkpoint": _WRITE_SAFE,
    "scene_rollback": _WRITE_SAFE,
    # scene_plan mutates with auto_fix and, only when recommend_assets=True,
    # queries the Poly Haven index host-side: write class + openWorld
    "scene_plan": _WRITE_SAFE_NET,
    "camera_create": _WRITE_SAFE,
    "camera_orbit": _WRITE_SAFE,
    "add_session": _WRITE_SAFE,
    # writes a host-local file via Maya; overwrite=False default, the
    # docstring discloses overwrite irreversibility
    "scene_export": _WRITE_SAFE,
    # Poly Haven asset pipeline: openWorld - first tools reaching the
    # network; https + host whitelist + md5 + size caps host-side
    "asset_search": _READ_NET,
    # idempotent via same-name GRP_asset_<id> dedup (force=True opts out)
    "asset_import": _WRITE_NET_IDEMPOTENT,
    # fork: render jobs, Deadline, FX
    "render_job_status": _READ,
    "deadline_workers": _READ_NET,
    "deadline_job_status": _READ_NET,
    "fx_ncache_list": _READ,
    "scene_render_start": _WRITE_SAFE,
    "render_job_cancel": _WRITE_SAFE,
    "fx_nparticle_emitter": _WRITE_SAFE,
    "fx_ncache_create": _WRITE_SAFE,
    "fx_vdb_import": _WRITE_SAFE,
    "fx_mash_network": _WRITE_SAFE,
    "fx_alembic_import": _WRITE_SAFE,
    # leaves the machine: queues a job on the render farm
    "deadline_submit": _WRITE_SAFE_NET,
    # detaches caches only; files on disk are never deleted
    "fx_ncache_delete": _WRITE_SAFE,
    # dangerous tools: arbitrary code execution / startup-file writes (3)
    "execute_code": _WRITE_DESTRUCTIVE,
    "write_module": _WRITE_DESTRUCTIVE,
    "maya_setup_guide": _WRITE_DESTRUCTIVE,
}


def tool_annotations(name: str) -> mt.ToolAnnotations:
    """Annotations for a tool; unknown tools default to write-class."""
    return TOOL_ANNOTATIONS.get(name, _WRITE_SAFE)


# ---------------------------------------------------------------------------
# Strict policy mode — operator-side guards against misuse.
#
# This is NOT a boundary against a hostile agent: an agent that can still
# call execute_code is already trusted, and no env flag changes that. What
# these flags buy is the opposite direction — an operator (or a host that
# embeds this server) who wants one mistake to break less in a demo or a CI
# sandbox can remove the dangerous tools from the surface entirely instead of
# trusting everyone to pass the right arguments.
# docs/threat-model.md says so in the same words.
#
# Enforcement lives here and nowhere else: on_call_tool denies the call and
# on_list_tools hides the tool, so every call passes through one place rather
# than a per-tool check that a future tool could forget.
# ---------------------------------------------------------------------------

POLICY_ENV_FLAGS: dict[str, frozenset[str]] = {
    "MAYA_MCP_DISABLE_EXECUTE": frozenset({"execute_code"}),
    "MAYA_MCP_DISABLE_WRITE_MODULE": frozenset({"write_module"}),
    # the umbrella: every tool that writes a startup file or runs arbitrary code
    "MAYA_MCP_DISABLE_ARBITRARY": frozenset({"execute_code", "write_module", "maya_setup_guide"}),
}

POLICY_TRUTHY = frozenset({"1", "true", "yes", "on"})


def policy_disabled_tools(env: dict[str, str] | None = None) -> frozenset[str]:
    """Tools disabled by the current environment.

    Read per call rather than at import: the flags are process configuration
    and a test (or an embedding host that sets them late) must not be frozen
    out by module import order.
    """
    source = os.environ if env is None else env
    disabled: set[str] = set()
    for flag, tools in POLICY_ENV_FLAGS.items():
        if source.get(flag, "").strip().lower() in POLICY_TRUTHY:
            disabled |= tools
    return frozenset(disabled)


def safe_mode_enabled(env: dict[str, str] | None = None) -> bool:
    """Whether the opt-in safe_mode code allowlist is active.

    Deliberately not a POLICY_ENV_FLAGS member: those flags remove a tool from
    tools/list, while safe_mode narrows the payloads of tools that remain.
    Read per call for the same reason as policy_disabled_tools.
    """
    source = os.environ if env is None else env
    return source.get(SAFE_MODE_ENV_FLAG, "").strip().lower() in POLICY_TRUTHY


# ---------------------------------------------------------------------------
# Pipeline middleware
# ---------------------------------------------------------------------------


class SecurityPipeline(Middleware):
    """The one place every MCP tool call passes through.

    Rejections (validation/rate-limit/pattern block/safe_mode) raise
    PipelineError -> MCP isError with a [code] prefix (host layer). Every call \u2014
    success, error, or rejected \u2014 is recorded to the call-record JSONL.
    """

    def __init__(
        self,
        config: SecurityConfig | None = None,
        audit: AuditLogger | None = None,
    ) -> None:
        self.config = config or SecurityConfig()
        if audit is not None:
            self.audit: AuditLogger | None = audit
        elif self.config.audit_enabled:
            path = Path(self.config.audit_log_path) if self.config.audit_log_path else None
            self.audit = AuditLogger(path)
        else:
            self.audit = None
        self._read_limiter = RateLimiter(
            window=self.config.rate_limit_window,
            max_calls=self.config.rate_limit_read_max_calls,
        )
        self._write_limiter = RateLimiter(
            window=self.config.rate_limit_window,
            max_calls=self.config.rate_limit_write_max_calls,
        )

    async def on_list_tools(
        self,
        context: MiddlewareContext[mt.ListToolsRequest],
        call_next: CallNext[mt.ListToolsRequest, Sequence[Tool]],
    ) -> Sequence[Tool]:
        """Hide policy-disabled tools and disclose safe_mode on tools/list.

        A tool the agent cannot see is one it will not plan around; on_call_tool
        still denies it, because hiding is an affordance and not a boundary.
        Under safe_mode the two gated tools stay listed; their descriptions
        gain a `Boundary:` line (ADR-0028 convention) instead.
        """
        disabled = policy_disabled_tools()
        disclose = safe_mode_enabled()
        if not disabled and not disclose:
            return await call_next(context)
        listed = await call_next(context)
        out: list[Tool] = []
        for tool in listed:
            if tool.name in disabled:
                continue
            if disclose and tool.name in SAFE_MODE_TOOLS:
                tool = _with_boundary_line(tool)
            out.append(tool)
        return out

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, Any],
    ) -> Any:
        tool_name = getattr(context.message, "name", "<unknown>")
        args = getattr(context.message, "arguments", None) or {}
        if not isinstance(args, dict):
            args = {}
        started = time.monotonic()
        outcome = "success"
        session_id = "_default"
        warnings: list[dict[str, str]] = []
        try:
            session_id = _resolve_session_id(context, args)
            # 0. strict policy mode — before validation and rate
            # limiting, so a denied call costs nothing and never consumes a token.
            if tool_name in policy_disabled_tools():
                raise PolicyDisabledError(
                    f"{tool_name} is disabled by policy on this server "
                    f"(see POLICY_ENV_FLAGS for the governing flag)",
                    suggestion=(
                        "unset the governing MAYA_MCP_DISABLE_* flag, or use a "
                        "read-class tool instead"
                    ),
                )
            # 1. host-side validation (tool-semantic checks stay in tool bodies)
            if "session_key" in args:
                validate_session_key(args.get("session_key"))
            code_val = args.get("code")
            if isinstance(code_val, str):
                validate_code_size(code_val, self.config.max_code_size)

            # 2. rate limit \u2014 split read/write token buckets, per session
            if self.config.rate_limit_enabled:
                kind = "read" if tool_annotations(tool_name).read_only_hint else "write"
                limiter = self._read_limiter if kind == "read" else self._write_limiter
                if not limiter.try_consume(session_id):
                    wait = limiter.retry_after(session_id)
                    raise RateLimitExceededError(
                        f"{kind}-class rate limit exceeded for session "
                        f"{session_id}; retry in {wait:.1f}s",
                        suggestion="slow down and retry after the bucket refills",
                    )

            # 3. pattern scan \u2014 warn by default; only precise rules block
            if self.config.enable_dangerous_pattern_warning or self.config.block_dangerous_patterns:
                warnings, blocked = scan_tool_params(
                    tool_name, args, set(self.config.pattern_exclusions)
                )
                if blocked and not self.config.block_dangerous_patterns:
                    warnings = warnings + blocked
                    blocked = []
                if blocked:
                    hit = blocked[0]
                    raise PatternBlockedError(
                        f"{tool_name}.{hit['param']} blocked by {hit['rule_id']}: {hit['message']}",
                        suggestion=(
                            "rephrase the input without the blocked pattern, "
                            "or tune via a rule_id x tool x param exclusion"
                        ),
                    )

            # 4. safe_mode — opt-in code allowlist for the two code-bearing tools.
            # DISABLE ran at stage 0 (a removed tool never reaches this stage);
            # the always-on pattern scan stays the broad first layer, and this
            # is the stricter second layer over what remains.
            if safe_mode_enabled() and tool_name in SAFE_MODE_TOOLS:
                violation = scan_safe_mode_code(args.get("code"))
                if violation is not None:
                    warnings.append(
                        {
                            "rule_id": violation.rule_id,
                            "param": "code",
                            "message": violation.message,
                        }
                    )
                    raise SafeModeRejectedError(
                        f"{tool_name}.code rejected by {violation.rule_id}: {violation.message}",
                        suggestion=(
                            "use a typed tool instead, or ask the operator to "
                            "unset MAYA_MCP_SAFE_MODE"
                        ),
                    )

            # 5. dispatch — errors raised inside the tool count as "error",
            # not "rejected" (rejected = the pipeline itself denied the call)
            try:
                result = await call_next(context)
            except Exception:
                outcome = "error"
                raise
            if _result_is_error(result):
                outcome = "error"
                return result
            # 6. disclosure — a successful gated call under safe_mode carries
            # mode: "safe" on its structured payload; error results (domain
            # failures) and rejections (the raised PipelineError) never do.
            if safe_mode_enabled() and tool_name in SAFE_MODE_TOOLS:
                result = _with_safe_mode_field(result)
            return result
        except PipelineError:
            if outcome != "error":
                outcome = "rejected"
            raise
        except Exception:
            outcome = "error"
            raise
        finally:
            if self.audit is not None:
                duration_ms = (time.monotonic() - started) * 1000.0
                self.audit.record(
                    build_audit_event(
                        session_id=session_id,
                        tool_name=tool_name,
                        params=args,
                        outcome=outcome,
                        duration_ms=duration_ms,
                        warnings=warnings,
                    )
                )


def _with_safe_mode_field(result: Any) -> Any:
    """Add mode: "safe" to a successful gated tool result (T3 disclosure).

    A dict structured payload gains the field as a sibling; a result without
    one gets the field alone (its content blocks carry the payload verbatim).
    Rejections never reach this helper — they leave the pipeline as raised
    PipelineErrors — and an error result keeps its payload untouched.
    """
    if type(result) is not ToolResult or result.is_error:
        # subclasses (e.g. InputRequiredToolResult) carry control flow, not
        # tool-output data; an error result is not a success response
        return result
    structured = result.structured_content
    if isinstance(structured, dict):
        merged = {**structured, SAFE_MODE_RESULT_FIELD: SAFE_MODE_RESULT_VALUE}
        # Regenerate only a content block that was the JSON mirror of the
        # pre-merge payload; a plain-text confirmation (write_module's
        # wrapped string) stays verbatim next to the merged structured field.
        content = (
            None
            if _mirrors_payload(result.content, structured)
            else (list(result.content) if result.content else None)
        )
    else:
        # scalar/empty results carry no structured payload to merge into —
        # the content blocks stay verbatim and only the mode field is added
        merged = {SAFE_MODE_RESULT_FIELD: SAFE_MODE_RESULT_VALUE}
        content = list(result.content) if result.content else None
    return ToolResult(
        content=content,
        structured_content=merged,
        meta=result.meta,
        is_error=result.is_error,
    )


def _mirrors_payload(content: Sequence[Any], payload: dict[str, Any]) -> bool:
    """Whether one text block is the JSON projection of the structured payload.

    fastmcp sets text = json(structured) for unwrapped dict results, but keeps
    a wrapped scalar's plain-text confirmation. Only the mirror form can be
    regenerated after the merge without altering the tool's own wording.
    """
    if len(content) != 1:
        return False
    text = getattr(content[0], "text", None)
    if not isinstance(text, str):
        return False
    try:
        return bool(json.loads(text) == payload)
    except (ValueError, TypeError):
        return False


def _with_boundary_line(tool: Tool) -> Tool:
    """Return a copy of tool with the safe_mode `Boundary:` line appended.

    tools/list re-serves the registry's Tool instances, so the line is added
    to a clone — mutating the original would leak the disclosure into the
    flag-off listing. Called once per listing, so an existing line is never
    duplicated.
    """
    description = getattr(tool, "description", None)
    if not isinstance(description, str) or SAFE_MODE_BOUNDARY_LINE in description:
        return tool
    try:
        cloned = tool.model_copy()  # pydantic Tool (fastmcp)
    except AttributeError:
        cloned = copy.copy(tool)
    cloned.description = f"{description.rstrip()}\n\n{SAFE_MODE_BOUNDARY_LINE}"
    return cloned


def _resolve_session_id(context: MiddlewareContext[Any], args: dict[str, Any]) -> str:
    """Rate-limit/call-record session key: session_key arg, else MCP session id."""
    sk = args.get("session_key")
    if isinstance(sk, str) and sk:
        return sk
    try:
        fctx = getattr(context, "fastmcp_context", None)
        # Context.session_id raises RuntimeError without a request context
        # (in-process / transport-less calls) -> fall back, never crash.
        sid = getattr(fctx, "session_id", None) if fctx is not None else None
    except Exception:
        sid = None
    if isinstance(sid, str) and sid:
        return sid
    return "_default"


def _result_is_error(result: Any) -> bool:
    """Detect domain-level errors inside a successful tool result.

    Domain failures come back inside a successful tool result, not as an
    exception: the two error paths put them in {"error": {...}} payloads, and
    for the call record they count as outcome="error".
    """
    if getattr(result, "isError", False):
        return True
    sc = getattr(result, "structured_content", None)
    if sc is None:
        sc = getattr(result, "structuredContent", None)
    if isinstance(sc, dict) and "error" in sc:
        return True
    content = getattr(result, "content", None)
    items = content if isinstance(content, list) else [content]
    for item in items or []:
        text = getattr(item, "text", None)
        if not isinstance(text, str):
            if isinstance(item, str):
                text = item
            else:
                continue
        try:
            payload = json.loads(text)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            return True
    return False
