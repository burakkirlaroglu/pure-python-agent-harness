# Pure Agent Harness V8.3 — Workspace Awareness, Search, Edit & Sandbox Recovery

### This projects is an experimental project

A minimal, extendable Python agent harness. **No agent framework dependency.** OpenAI/Ollama model adapters, eight tools, scoped permissions, isolated sessions, shared status board, usage statistics, optional colorful CLI.

> V8 security boundary: general shell commands run **inside Docker**, never directly on your Mac/PC. Docker is required for `run_command`; other tools still work without Docker. Docker isolation reduces risk but is not a guarantee against container escape or malicious code.

## 1. Set up the sandbox (once)

Install/start Docker Desktop (Mac/Windows) or Docker Engine (Linux), then from this repository:

```bash
docker build -f Dockerfile.sandbox -t pure-agent-sandbox:v1 .
```

The image includes Python, pytest, git, nodejs and npm. **Image build needs an internet connection once.** `run_command` won't automatically download an image at execution time.

The container runs with **no network**, a read-only root, reduced capabilities, resource limits, only the selected project mounted to `/workspace`, and a command timeout. If you issue `npm install` needing public packages, it will fail **unless they are available offline**. For now the harness deliberately has no network escalation mode. Use your ordinary terminal to install required packages after review, or add scoped network permission in a future version.

**Never mount your entire home directory, credential folder, or Docker socket as workspace.** Pick a dedicated source-code directory with no secrets. `.agent_state` inside a mounted workspace is hidden inside the container by a temporary mount.

## 2. Start the agent

```bash
# Local model — requires running Ollama and a tool-capable model
python3 pretty.py --provider ollama --model llama3.2 --session api --workspace ./workspace

# Or OpenAI (requires API key)
export OPENAI_API_KEY='your-key'
python3 pretty.py --provider openai --session api --workspace ./workspace

# Plain CLI — no ui/ dependency
python3 main.py --provider ollama --session api --workspace ./workspace
```

To keep sessions' filesystem directories separate, add `--isolate-workspace`. Session histories are independent even without it. Avoid using this repository root as your workspace; use `./workspace` or a dedicated project path.

## 3. Permission workflow

When the model requests a command like `pytest -q`, the permission engine checks `deny → ask → allow` then asks the user if necessary:

```text
Tool: run_command | Type: action | Target: pytest -q
[1] Once  [2] This session  [3] This project  [0] Deny
Decision [0]:
```

- `1` allows this exact invocation once.
- `2` allows the exact command for this process/session.
- `3` stores an exact command grant for this project (future sessions, same workspace).
- `0` or Enter refuses.

Even if permission is given, the command **still executes only in Docker**. Permission does not disable sandbox restrictions.

## 4. Add your own permission rules (no Python edits)

Run commands **inside the agent CLI**, not in your OS shell:

```text
/permission add run_command allow "pytest -q"
/permission add run_command ask "git push *"
/permission add run_command deny "rm -rf *"
/permission add run_command allow "git status --short"
/permission list
/permission remove 2
/permission reload
```

Important: A `run_command allow` rule **cannot contain wildcards**. To authorize another command, add that exact command or approve it through the prompt. Wildcard `ask`/`deny` patterns are supported, but shell is expressive and text rules are **not** a substitute for sandboxing. `/permission remove 2` removes the second displayed rule. `/permission reload` rereads the on-disk rules (already reread automatically at decision time).

Manual rules are saved at `.agent_state/manual_rules.json`, scoped to the current workspace, with changes audited in `.agent_state/permissions.jsonl`. This is separate from the existing `.agent_state/permissions.json` project grants produced by confirmation prompts. `/revoke-project` clears only prompt-granted project approvals, **not** manually configured rules.

You may also provide `--permission-rules path/to/rules.json` with the previous V7 array-of-rules format, but `run_command allow` rules still require exact command matches.

## 5. Examples to try

1. `List the files in this project, then run pytest -q.`
2. `Create hello.py containing print("hello"), then run python hello.py.`
3. `Run git status --short and summarize changes.`
4. `Run npm --version.`

Commands work only if tools/packages exist in the configured Docker image. For `git commit` ensure the repository has appropriate Git identity and that files are writable by the container's UID. Network operations (e.g. `git push`, online `npm install`) are disabled inside the sandbox even if approved.

## 6. Where data is saved

```text
.agent_state/
  sessions/<session-id>.json      # independent private histories
  coordination.sqlite3           # shared session status only
  usage.sqlite3                  # model tokens, estimated costs
  permissions.json               # saved project grants
  manual_rules.json              # human-managed allow/ask/deny rules (V8)
  permissions.jsonl              # permission checks and changes
  audit.jsonl                    # tool calls, outcomes, errors
```

Conversation history is independent per session. The shared task board exposes only status/optional task label to other sessions. **Audit paths and task labels may be sensitive**; protect `.agent_state` and exclude it from git.

## 7. Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests mock Docker execution, so they run without Docker. Live Docker and model API integration remain **untested in this environment**.

## Version-by-version design decisions

See **[FEATURE_DECISSIONS.md](FEATURE_DECISSIONS.md)** for the V1–V8 chronology, architectural choices, limitations, and deferred features.


## V8.1 — New coding-agent fundamentals

**Base:** V8 (not V9). No global `agent` installer; run `main.py` or optional `pretty.py` exactly as before.

### Added tools (no new Python packages)

| Tool | Example user request | Behavior |
| --- | --- | --- |
| `get_workspace_info` | "Şu an hangi klasördeyim?" | Returns **host** workspace absolute path and Docker `/workspace` mapping; no Docker call. |
| `search_files` | "`TODO` geçen kodları ara" | Recursive, case-insensitive **literal** substring search with file and line number. Defaults to current workspace. |
| `edit_file` | "`app.py` içindeki `x=1` ifadesini `x=2` yap" | Replaces **one unique exact match** in an existing UTF-8 file; preserves surrounding content; fails without modification if zero/multiple matches. |

`search_files` skips `.git`, `.agent_state`, `.agent_workspaces`, `.venv`, `node_modules` and `__pycache__`, won't follow symlinks, skips binary and oversized files, and caps scanned files and returned matches. It does **not** implement regex. Search in an external directory still requires its own `external` permission.

`edit_file` always requires write permission in `default` mode; `plan` mode blocks it and `acceptEdits` permits in-workspace edits. Workspace-external edits require **additional** external access approval. The engine still protects `.agent_state` and manual permission files. It refuses to edit when the file changed between reading and replacement; this is an optimistic safeguard, **not a lock** against concurrent writers. To avoid merge conflicts, don't have multiple sessions edit the same file simultaneously.

### Sandbox failure recovery

- Docker CLI missing → `docker_missing` (never falls back to host shell).
- Docker exit code 125 and mount denied → `mount_denied`, suggests Docker Desktop File Sharing and macOS privacy permissions.
- Daemon inaccessible → `daemon_unavailable`.
- Image missing / startup failure → actionable error (use sandbox build command).
- Timeout starting/running container → `docker_timeout`.
- **Normal command exit code 1** remains an ordinary tool result, so the agent can troubleshoot failed tests.

On infrastructure failures the runner writes `sandbox_infrastructure_error` to `.agent_state/audit.jsonl`, stops the current agent loop, and returns the error without making another LLM call. It won't repeatedly ask Docker to execute a command that failed to start. These checks don't repair Docker Desktop permissions automatically.

### Example prompts

```text
Şu an hangi klasördeyim? Host workspace'i söyle; Docker'daki /workspace ile karıştırma.
Bu projede "TODO" geçen satırları bul ve dosya:satır biçiminde listele.
app.py dosyasını oku, yalnızca "debug = True" ifadesini "debug = False" olarak değiştir.
Testleri çalıştır. Docker mount hatası çıkarsa nedenini ve ne yapmam gerektiğini söyle.
```

### Permission rules for new tools

```text
/permission add search_files allow "*"     # In-workspace read; external scope still asks
/permission add edit_file ask "*"        # Always ask before modifying
/permission add edit_file deny "*/.env"  # Example pattern; NOT a complete secret-file policy
```

`get_workspace_info` and in-workspace `search_files` are allowed by default. `edit_file` follows the `write_file` permission behavior. All decisions still appear in `.agent_state/permissions.jsonl`; tool outcomes and sandbox infrastructure failures go to `audit.jsonl`.

### Run tests

```bash
python3 -m unittest discover -s tests -v
```

Tests mock Docker/model calls; **real macOS Docker Desktop bind mounts and live LLM calls remain unverified**. This is a learning-oriented harness, not a production security boundary.


## V8.2 — Skills Engine (first vertical slice)

This release adds a small **stdlib-only** `SkillRegistry` + on-demand loader. Skills are Markdown files under `skills/<name>/SKILL.md` with a deliberately restricted YAML-frontmatter subset (`name`, `description`, `disable-model-invocation`). Advanced YAML constructs are not supported. Invalid skills are skipped and reported. Skills and their instructions do **not** grant extra permissions.

Inside the CLI:

```text
/skills          # list valid skills
/debugging       # activate for subsequent requests
/tdd
/code-review
/skill off       # deactivate
```

Skills are reloaded for each question, without restarting the harness. Skill instruction text is *not* written to conversation history or elevated to system instructions; it is included as lower-priority, transient model context. Tools still go through the existing permission and sandbox layers. Skill scripts and arbitrary YAML are NOT executed.

Not yet implemented: automatic skill selection, composition, external references/scripts, comprehensive context budgets, skill-scoped evals.

## V8.3 — Automatic skill selection and file-listing usability

**Still based on V8 → V8.1 → V8.2, not V9.** No framework or new third-party dependencies.

### Start

```bash
python3 pretty.py --provider ollama --session development --workspace ./workspace
# or: python3 main.py --provider openai --workspace ./workspace
```

### Skills (commands inside the agent CLI)

```text
/skills         # show valid skill catalog
/skill auto     # automatic choice for EACH user request; starts with metadata only
/skill status   # current skill mode
/debugging      # switch to manual debugging (overrides auto)
/tdd            # switch to manual tdd
/code-review    # switch to manual review
/skill off      # no skill
```

Automatic selection makes a **separate model request** for catalog classification, using ONLY skill names and descriptions and `tools=[]`; it accepts a strict JSON `{ "skill": "debugging", "reason": "..." }` or `{"skill":null,"reason":"..."}`. Unknown names, invalid JSON, disabled auto-invocation and selection failures fall back to no skill. It loads the selected skill content lazily **only on the main agent request**. The selected skill is never elevated to the system instruction and never grants permissions. Classifier requests can incur **extra model tokens and cost**; any provider-reported tokens are added to session usage. Auto mode is intentionally opt-in.

### File-listing troubleshooting

```text
/files          # list files inside the active workspace without using LLM or Docker
```

`list_files` is already read-only and allowed for in-workspace paths in all permission modes unless an **explicit deny/ask rule** overrides the default. The model sometimes selected `run_command("ls")` instead; that uses Docker and requires approval. The runtime now explicitly explains this difference to the model, including in existing sessions. `/files` is deterministic and reports the active workspace's direct entries. If `/files` still shows no project files, check the `--workspace` argument, `--isolate-workspace` and `/permissions`, and inspect any explicit `list_files` deny/ask rules.

**Limitations:** Model tool selection cannot be guaranteed by a prompt; `/files` provides a reliable direct check. Automatic classification is a best-effort model decision, not a deterministic routing guarantee. Live Ollama/OpenAI and macOS Docker Desktop calls still need to be tested on your machine.

### Verification

```bash
python3 -m unittest discover -s tests -v
```
