# AGENTS.md — Maya MCP Server

MCP server for LLM agents to inspect, plan, and edit Autodesk Maya scenes through structured tools.

**Fork:** read `docs/FORK_NOTES.md` first - what this fork changes against upstream, facts verified in a live Maya/Redshift/Deadline session, traps, open points. Keep studio-specific details (server names, share paths, submitter names) out of this public repository.

## Install / run / test
uv sync --frozen
python -m maya_mcp_server -vv
uv run python -m pytest tests/ -q          # fake Maya test layer
uvx ruff@0.17.6 check . --output-format=json --exit-zero > ruff-report.json          # lint report: red findings must not fail the shell
python .github/scripts/check_ruff_budget.py ruff-report.json .github/ruff-baseline.json   # lint gate: per-rule budget that only goes down
uv run python .github/scripts/run_mypy_gate.py   # type-check gate: runs unfiltered strict mypy and fails closed on a crash, an empty/garbage report, a module dropping out of src/, a weakened strict config, or any type error
uv run pre-commit run --all-files          # hook sweep (the why is in CONTRIBUTING's dev setup)

## Gates
A "governance gate" is any check a job runs in `.github/workflows/ci.yml`; `.github/gate-registry.yaml` indexes every enforced one with its pins, and `check_gate_registry.py` fails an unregistered or unwired entry, so neither list can rot quietly. To see what CI actually runs, read the `run:` lines: `grep -E 'run: python .github/scripts' .github/workflows/ci.yml`. Each budget file has its own rule — see the "Don't touch" list below. The ruff error budget and the big single-file module's line cap are `lint` steps; the strict mypy gate is its own job.

## Don't touch
- `src/maya_mcp_server/maya_scene_module.py` is line-capped by `.github/monolith-budget.json`; new Maya-side capability goes in a separate file that is injected together with it.
- `llms.txt` and the version list (pyproject/`__init__`/server.json/CHANGELOG/llms.txt) are derived; never hand-edit.
- Two budget files are read by CI and never written by it. `.github/ruff-baseline.json` (per-rule lint budget) is maintained by hand and only ever goes down, with the reason stated in the commit message; `.github/monolith-budget.json` (line cap) is maintained by hand, a lower count may be recorded in the pull request that earns it, and a raise needs a reasoned edit in that same pull request. The mypy baseline was retired in #258: strict mypy now must exit 0 with no filter, and `run_mypy_gate.py` fails on any type error.

## Known quirks
- Shared working tree: another window can change the tree mid-run, and the tree stops being the thing you are testing. Before running a ticket's checks, confirm HEAD equals the baseline SHA recorded at ticket start; when it does not, verify the branch tip in a throwaway worktree and remove it after.
- Large module writes (>10K chars) stale the Maya command port; Qt sessions use the framed channel, and writing the source to a temp file first is for the native port (normally the headless case).
- `execute_code` with `result_type="JSON"` may return `dict`; handle both. `import X; X.func()` can fail under result capture — pre-import, then call expressions only.
- Git Bash on Windows: never `2> nul`; use `2>/dev/null`. `D-xxx` refs cite the retired decision ledger — read it with `git show '1c5befe^:docs/decision-ledger.md'`; `docs/agents/domain.md` keys its row format and the sub-id notation.

## Agent skills

### Issue tracker

GitHub Issues via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Canonical roles `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout: `GLOSSARY.md` at the root. See `docs/agents/domain.md`.
