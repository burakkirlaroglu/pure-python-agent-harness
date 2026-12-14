# Feature Decisions — Pure Agent Harness

> This is a **decision log** for V1–V8.1, reconstructed from the project's successive versions and their documented changes. It is not a claim of production readiness or a complete commit history. The original spelling `FEATURE_DECISSIONS.md` is intentional.

## Principles from the beginning

1. **Pure Python core:** Python standard library for the harness; no LangChain / LangGraph dependency. Providers are called through HTTP APIs.
2. **Model != executor:** An LLM proposes tool calls. The Python runtime performs tool invocation, authorization, validation and logging.
3. **Default-deny for risky operations:** Authorization is enforced by the runtime, not a system prompt.
4. **Explicit boundaries:** The agent works in a configured workspace, with external file access requiring separate approval.
5. **Optional UI:** Colored CLI is a detachable layer; core can run from plain `main.py`.
6. **Maintain observability:** Conversations, permissions, operations and model usage are recorded separately.

## V1 — Minimal proof of concept

**Decision:** Ship a small, understandable Python agent loop rather than start with a large framework.

- Five tools: `read_file`, `write_file`, `list_files`, `run_command`, `calculator`.
- File paths guarded by workspace checks; original `run_command` intentionally used an exact allowlist.
- OpenAI API and Ollama support; tool execution approval; JSON history and audit logs.
- **Tradeoff:** Small codebase, but tools, schemas and dispatch were tightly coupled; only one history destination.

## V2 — Modularization

**Decision:** Separate model adapters, `AgentRunner`/Harness logic, `ToolRegistry`, permission policy and storage.

- Tool registration moved to a registry abstraction.
- Distinct session identifiers and history filenames.
- **Tradeoff:** Code became easier to extend, but shell capability was still small and state isolation was not yet sufficient.

## V3 — Workspace scope

**Decision:** Default scope is the folder where the agent starts and its children.

- Read/list within workspace; ask for external paths.
- Write requires authorization; external write requires additional scope authorization.
- Symlink resolution protects against straightforward path escape.
- **Tradeoff:** Application-level path checks are **not** an OS sandbox; commands need their own isolation.

## V4 — Structured permissions

**Decision:** Use `allow`, `ask`, `deny` with the precedence `deny → ask → allow`.

- Approvals can be `once`, `session`, or `project`.
- Modes: `default`, `acceptEdits`, `plan`, `dontAsk`.
- `.agent_state/permissions.json` for project grants and `permissions.jsonl` for permission audit.
- Explicit protection for `.agent_state` from ordinary file tools.
- **Tradeoff:** Permission rules controlled tool invocations but did not independently sandbox OS command execution.

## V5 — Independent sessions + coordination

**Decision:** Keep agents' private contexts separate, but share narrow task status.

- Separate `.agent_state/sessions/<session>.json` histories.
- SQLite shared board stores task labels, statuses, update times, not complete prompts.
- `--isolate-workspace` optionally gives different session work directories.
- **Tradeoff:** Session isolation is logical; two sessions sharing a workspace can still edit the same files. No delegation or distributed locks yet.

## V6 — Optional colored CLI

**Decision:** Add an independently removable `ui/` package plus `pretty.py`.

- Colored status, approval, team, history and help views.
- Plain `main.py` remains a fully functional entry point.
- **Tradeoff:** Some input and display parsing is duplicated in the entry points; core should remain free of UI dependencies.

## V6.1 — Unicode safety

**Decision:** Sanitize malformed Unicode at model, persistence and display boundaries.

- Protect API JSON, command stdout/stderr, file names, logs and CLI from invalid surrogate strings.
- Preserve correct Turkish UTF-8 and show invalid bytes as escaped text instead of crashing.
- **Tradeoff:** Sanitation is for interchange/display; it does not repair corrupt source files.

## V7 — Session usage tracking

**Decision:** Record model-reported token usage per request in `.agent_state/usage.sqlite3`.

- `/usage`, `/usage all`, `/usage month`.
- Input/output/cached token counts and estimated cost where pricing is configured.
- Optional local monthly budget **reporting**.
- **Tradeoff:** Estimated spend is not account billing, actual credit balance, or an enforced budget cap.

## V8 — Generic commands in a sandbox + editable permission rules

**Decision:** Replace the static command allowlist with generic shell execution **only inside a restricted Docker container**.

- `run_command` may request arbitrary shell commands, but the host never executes them directly.
- Docker sandbox: network disabled, read-only root filesystem, only the selected workspace bind-mounted, no extra privileges, memory/pid/CPU caps, tool timeout, limited output. Agent state under the mounted workspace is covered by tmpfs.
- If Docker or the sandbox image is unavailable, execution **fails closed**.
- Manual rules stored separately in `.agent_state/manual_rules.json`, project/workspace scoped.
- CLI: `/permission add`, `/permission list`, `/permission remove`, `/permission reload`.
- Shell `allow` rules must be **exact command strings**; wildcard `deny` and `ask` patterns are allowed. Existing `once/session/project` user approvals still apply.
- All authorization checks and manual rule changes are logged in `.agent_state/permissions.jsonl`. Tool results/errors remain in `audit.jsonl`.
- **Tradeoffs:** Docker is an additional *runtime* dependency, not a Python library dependency. Network-disabled containers cannot fetch new npm/pip packages; local cache/offline installs work. Running untrusted code in Docker still has residual risks, especially if Docker daemon or the mounted workspace contains sensitive material. OS sandbox parity with commercial coding agents is **not claimed**.

## Current architecture (V8)

```text
main.py (plain CLI) ─┐
                    ├── Harness / runner ── Model adapter (OpenAI/Ollama)
pretty.py → ui/* ───┘         │
                             ├── ToolRegistry → file tools / calculator
                             │                → run_command → Docker executor
                             ├── PermissionEngine ← manual rules + saved grants
                             ├── Session history + shared status board
                             └── Audit / permission logs / token usage
```

## Deliberately deferred

- Network-enabled sandbox with separate scoped authorization.
- True per-session filesystem sandboxing beyond workspace mounts and manual config.
- Cross-agent delegation, task queues and concurrent file mutation protection.
- Context compression, RAG / vector search, MCP client.
- Usage budget hard stops, provider billing integration and broad production hardening.

## Source of truth

Tests document expected code behavior. This file tracks **why** choices were made, not an immutable guarantee of implementation security. Before relying on a new feature, run `python3 -m unittest discover -s tests -v`.


## V8.1 — Coding-agent fundamentals (V8 branch, not V9)

**Decision:** Improve project awareness and editing reliability without changing the CLI/core separation or introducing an agent framework.

- `get_workspace_info`: the model can answer the real host workspace path directly. `pwd` inside Docker remains `/workspace`; the host path is additionally provided as ephemeral context each request, not persisted in conversation history.
- `search_files`: literal, bounded text search over the workspace with line numbers; skips runtime state, large/binary files and symlinks. It is registered through the existing Tool Registry and checked by PermissionEngine.
- `edit_file`: one unique exact text replacement, atomic replacement via same-directory temporary file, file-content verification before replace; permission rules match `write_file`. For concurrent cross-process edits this is **not** an OS-level lock.
- `SandboxInfrastructureError`: classify Docker unavailability and startup failures separately from ordinary nonzero exit codes. On infrastructure failure, audit, stop the current run, and show actionable troubleshooting instead of letting the agent retry blindly.
- `ui/` stays optional; `main.py` remains independent, and V8's existing permission, session, usage and audit data remain compatible.

**Tradeoffs:** The search tool is not a full ripgrep replacement (no regex/index); native path checks are not an OS sandbox; persistent sandbox, controlled network access and full concurrency protection remain deferred.  The Docker/macOS and real model integration flows still need an actual machine test.


## V8.2 — Skills Registry + Manual Activation

**Decision:** Introduce a small stdlib-only Markdown skill catalog, validating a restricted YAML subset instead of adding a full YAML dependency. Keep optional UI and existing tool permission/sandbox architecture intact.

- Discover `skills/<name>/SKILL.md` and validate name/description/optional disable-model-invocation. Malformed or oversized skills are skipped and reported. Files outside the skill root via symlink are rejected.
- Load instructions lazily on each question; `/skills`, `/<name>` and `/skill off` work in both CLIs.
- Place selected skill text into ephemeral, lower-priority context; never into system instructions or saved conversation history. Selecting a skill does not grant tool permissions.
- Initial examples: debugging, tdd, code-review. No third-party copied instructions.
- **Tradeoff:** Frontmatter parsing supports simple one-line scalar fields only; no full YAML, automatic selection, composition or related resource execution yet.
- **Security:** Skill text remains untrusted. Prompt-injection resistance cannot rely on model instructions alone; all consequential actions remain guarded by permission/sandbox code.

## V8.3 — Automatic skill selection + read-only listing usability

**Decision:** Add an opt-in metadata-only classifier in `harness/skill_selector.py`; do not inject every SKILL.md into context or let skill prose modify authorization. The classifier calls the configured model without any tools; strictly validate its response against discovered skills and `disable-model-invocation` before loading instructions. Invalid results or selector failures gracefully fall back to running the main agent without a skill. Manual activation continues to take precedence until auto mode is explicitly re-enabled.

- `/skill auto`, `/skill status`, `/skill off` and existing `/<skill>` commands in both CLI entrypoints.
- One extra classification request per user turn while auto mode is enabled, with usage recorded whenever the provider supplies usage metadata. Skill selection events are audited without logging full user prompts.
- A deterministic `/files` command, routed through the existing permission engine, lists the configured workspace without Docker. In-workspace `list_files` is already auto-approved by default; the LLM choosing the generic `run_command ls` was a likely source of unnecessary prompts. Updated tool-routing instructions and refresh existing sessions' runtime system message to explain this distinction.
- No change to the default `deny → ask → allow` rule priority, no blanket read permission for external paths, no permission bypass from skills.
- **Tradeoffs:** Classifier is not infallible, increases cost when enabled; model selection of an optimal tool is not guaranteed. Explicit deny/ask rules may still restrict `/files`. The CLI remains optional and separately removable.
