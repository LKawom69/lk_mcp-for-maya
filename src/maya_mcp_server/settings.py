"""Environment-driven limits (fork).

Every limit the server enforces can be set per installation through an
environment variable, for example in the "env" block of the MCP client
config. Values are read when they are used, so a changed variable takes
effect on the next server start without a code change.

| Variable                       | Default | Meaning                                       |
|--------------------------------|---------|-----------------------------------------------|
| MAYA_MCP_TIMEOUT               | 60      | seconds to wait for one Maya answer           |
| MAYA_MCP_MAX_TIMEOUT           | 3600    | upper bound for execute_code(timeout=...)     |
| MAYA_MCP_MAX_CODE_SIZE         | 1048576 | bytes per code payload                        |
| MAYA_MCP_RATE_LIMIT            | on      | off/0 disables both token buckets             |
| MAYA_MCP_RATE_LIMIT_WINDOW     | 60      | bucket window in seconds                      |
| MAYA_MCP_RATE_LIMIT_READ       | 100     | read-class calls per window and session       |
| MAYA_MCP_RATE_LIMIT_WRITE      | 20      | write-class calls per window and session      |
| MAYA_MCP_BLOCK_PATTERNS        | on      | off/0: block rules only warn                  |
| MAYA_MCP_ALLOW_RULES           | (none)  | comma list of block rule ids to switch off    |
|                                |         | for execute_code/write_module, e.g. code-eval |
| MAYA_MCP_UNDO_DEFAULT          | on      | execute_code wraps calls in one undo chunk    |
| MAYA_MCP_LOG_FILE              | (none)  | also write the server log to this file        |
|                                |         | (rotated at 2 MiB, 3 old files kept)          |
| MAYA_MCP_LOG_LEVEL             | INFO    | level of that file: DEBUG, INFO, WARNING, ... |
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping


logger = logging.getLogger(__name__)

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


def _raw(name: str, env: Mapping[str, str] | None) -> str | None:
    source = os.environ if env is None else env
    value = source.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def env_bool(name: str, default: bool, env: Mapping[str, str] | None = None) -> bool:
    raw = _raw(name, env)
    if raw is None:
        return default
    low = raw.lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    logger.warning("Ignoring %s=%r: expected on/off", name, raw)
    return default


def env_float(
    name: str,
    default: float,
    env: Mapping[str, str] | None = None,
    *,
    minimum: float = 0.0,
) -> float:
    raw = _raw(name, env)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Ignoring %s=%r: not a number", name, raw)
        return default
    if value <= minimum:
        logger.warning("Ignoring %s=%r: must be > %s", name, raw, minimum)
        return default
    return value


def env_int(name: str, default: int, env: Mapping[str, str] | None = None) -> int:
    return int(env_float(name, float(default), env))


def env_list(name: str, env: Mapping[str, str] | None = None) -> list[str]:
    raw = _raw(name, env)
    if raw is None:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def response_timeout(env: Mapping[str, str] | None = None) -> float:
    """Default seconds to wait for one Maya answer."""
    return env_float("MAYA_MCP_TIMEOUT", 60.0, env)


def max_call_timeout(env: Mapping[str, str] | None = None) -> float:
    """Upper bound for a per-call timeout an agent may request."""
    return env_float("MAYA_MCP_MAX_TIMEOUT", 3600.0, env)


def undo_default(env: Mapping[str, str] | None = None) -> bool:
    return env_bool("MAYA_MCP_UNDO_DEFAULT", True, env)


_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def log_file(env: Mapping[str, str] | None = None) -> str | None:
    """Path of the optional server log file (None: stderr only)."""
    raw = _raw("MAYA_MCP_LOG_FILE", env)
    return os.path.expandvars(os.path.expanduser(raw)) if raw else None


def log_level(env: Mapping[str, str] | None = None) -> int:
    """Level of the log file; INFO unless MAYA_MCP_LOG_LEVEL says otherwise."""
    raw = _raw("MAYA_MCP_LOG_LEVEL", env)
    if raw is None:
        return logging.INFO
    if raw.upper() not in _LOG_LEVELS:
        logger.warning("Ignoring MAYA_MCP_LOG_LEVEL=%r: expected one of %s", raw, _LOG_LEVELS)
        return logging.INFO
    level: int = getattr(logging, raw.upper())
    return level
