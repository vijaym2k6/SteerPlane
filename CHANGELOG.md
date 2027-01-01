# Changelog

All notable changes to SteerPlane are documented here. The project follows
[Semantic Versioning](https://semver.org/).

## [1.6.5]

The script check got three findings from a tester who tried 1.6.4: removing a container wasn't a
delete, a missing script passed without a word, and a service named "delete" asked for nothing.
Looking into the second one showed a bigger gap: a script in a folder the check couldn't work out
was looked for in the wrong place, not found, and allowed.

Trying it with commands nobody had listed then showed the real weakness: the check only knew tools and
launchers by name, and let everything else through. It now judges a tool it doesn't know by its words.

### Added
- **Tools no list names.** "delete", "destroy", "drop", "purge" and the like count for any command line
  tool inside a script (`zfs destroy`, `stripe customers delete`, `dotnet ef database drop`), and so does
  SQL given to any database client. Words that are only a name, a search or a message don't, nor do package
  managers, `--dry-run` and `--help`.
- **Scripts started by any program:** `strace bash x.sh`, `aws-vault exec prod -- bash x.sh`,
  `streamlit run a.py`, `bash <(cat x.sh)`, `trap 'rm -rf data' EXIT`, `tmux new -d 'bash x.sh'`,
  `cat x.sh | ssh host bash`, and a project's own file run in its container.
- **Task files:** just, Task, Composer, Deno, Rake, Poe, PDM, Hatch, `uv run`, npm install scripts,
  `run-s`, `concurrently`, workspaces, and Ansible playbooks.
- **More languages and notebooks:** plain deletes in Go, Rust, Java, Kotlin, C#, Lua, R, Julia, Elixir,
  Swift and Groovy, and Jupyter notebooks that are run.
- **Libraries:** Django, SQLAlchemy, Redis, MongoDB, boto3, Google Cloud, Azure, Docker, Kubernetes, Stripe,
  Supabase, Firestore, Knex, Drizzle, Sequelize and others in Python and JavaScript.
- **Git work that can't be got back:** a forced push, a deleted remote branch, `branch -D`, `stash drop`.
- **Containers:** `docker rm`, `docker container rm` and `prune`, `docker compose rm`, `docker-compose rm`,
  swarm services, stacks, secrets and configs, and the same in Podman (pods too) and nerdctl, inside a
  script. Not reported, because they can be made or fetched again: images, networks, the build cache,
  `docker run --rm`, and `docker compose down` without `-v`.
- **The question says why** a script could not be read: it isn't there, its folder or name is worked out
  later, it is too large, or it isn't plain text.
- **PowerShell:** `$PSScriptRoot`, `Join-Path`, `%~dp0`, variables, `Start-Process python -ArgumentList ...`,
  and a script started inside an assignment (`$out=python clean.py`).

### Fixed
- **A script that isn't there to read asks first.** A command that tests for the file itself
  (`[ -f setup.sh ] && bash setup.sh`) doesn't ask.
- **A script in a folder that isn't known beforehand asks first:** `cd "$DIR" && python clean.py`,
  `cd "$DIR" && npm run wipe`, `make -C "$DIR" wipe`. Folders that can be worked out are followed:
  `cd -`, `pushd` and `popd`, `( cd sub && ... )`, functions, `$(git rev-parse --show-toplevel)`,
  `$(cd "$(dirname "$0")/.." && pwd)`, `subprocess.run(..., cwd="sub")`.
- **Names that look like a delete:** `railway logs --service delete`, `vercel logs delete` and
  `kubectl get pods -n delete` no longer ask. `railway service delete` still does.
- `python scripts/*.py`, `PY="python -u"; $PY clean.py`, `bash +x clean.sh` and `python app.pyz` are read,
  or asked about when they can't be.
- **PowerShell on Mac and Linux:** a script started by its full path (`& /home/me/clean.ps1`) is read. It was
  taken for a Windows option and skipped.
- `node --check`, `bash -n` and `php -l` run nothing, so they no longer ask.
- `terraform plan -destroy`, `helm history delete`, `kubectl auth can-i delete`, a "drop table" in an SQL
  comment, and removing what the script made with `mktemp` no longer ask.

### Not covered
- It reads text and is not a sandbox. A target put together while the script runs, a compiled program, an
  installed package, `pytest` and other test runs, and what a web server does later on a request are not seen.

## [1.6.4]

The script check knows many more ways to delete something, a rule that needs your OK holds in every
Claude Code mode, and rules read long commands to the end. The first came from a user who tried a
Railway delete: it was missed, while the same thing in Terraform was found.

### Added
- **Hosting and data command lines:** Railway, Render, Supabase, Neon, PlanetScale, Turso, Firebase,
  CDK, SST, Serverless, Terragrunt, Nomad, Vault, `bq`, `mc`, `s5cmd` and others, also when started with `npx`.
- **Deletes sent to a web API:** `curl -X DELETE`, `fetch` and `axios` with DELETE, `requests` and
  `httpx` clients, PowerShell, Ruby and PHP, and GraphQL mutations that delete, such as Railway's
  `volumeDelete`. Calls to your own machine (`localhost`) are left alone.
- **Database resets by frameworks:** Rails, Laravel, Django, Prisma, Sequelize, TypeORM, Alembic, Flyway and others.
- **Wrapped commands are followed:** `railway run`, `doppler run`, `infisical run`, `op run`, `ssh`,
  `docker exec`, `kubectl exec`, `heroku run`.

### Fixed
- **"Ask me first" was skipped for file changes in some Claude Code modes.** In bypass permissions,
  auto and plan mode, Claude Code (seen in 2.1.358) decides about `rm`, `mv`, `cp`, `sed`, `mkdir`,
  `touch`, `> file`, Write and Edit itself and passes over a hook's question. Such a call is now
  refused, with the reason. Other commands still ask, and rules that deny always held.
- **The end of a long command is checked.** For Codex, Cursor, Antigravity, Gemini CLI, Copilot CLI,
  OpenCode, OpenClaw and Hermes, and for Claude Code on your own server, rules only saw the first 500
  characters of a command and the first 8 files of a patch. Now they see all of it; still only the
  first 500 characters are saved. A command longer than 131,072 characters is refused.
- **Words that only look like a delete no longer ask:** `gh pr create --title "remove old code"` or
  `fly deploy --app delete-service`. Nor do the usual shell setup lines, such as
  `eval "$(ssh-agent -s)"`.

The script check is still a text check: a target worked out while the script runs, a request body kept in another
file, or a tool it doesn't know isn't seen. A delete typed straight into the command is decided by
your key's own rules, as before.

If you run your own server, update it too: the rules for coding agents are checked there. Then run
`steerplane install` again if you use OpenCode, OpenClaw or Hermes, whose plugin files changed.

## [1.6.3]

### Fixed
- **Claude Code hooks for your own server were added again on every install, and uninstall left them
  behind.** The leftover hook refuses tool calls once that server is gone. If you uninstalled an
  earlier version, run `steerplane claude-code uninstall` once more with this one. SteerPlane Cloud
  wasn't affected.
- **Settings files saved with a byte order mark** (some Windows editors) are read.
- **npm: `require("steerplane")` works** on Node 20.19, 22.12 and later; it failed before. `import` is unchanged.

## [1.6.2]

Claude Code: scripts are read before they run, hooks can be installed where an agent can't remove
them, and a chat older than SteerPlane is no longer charged to a new key.

### Added
- **Scripts are read before Claude Code runs them.** `python cleanup.py` says nothing about what the
  file does, so the hook now reads the scripts a shell command would start (Python, shell,
  JavaScript, PowerShell, batch, Ruby, Perl, PHP, SQL, `npm run` scripts, Makefile targets, inline
  code, and local files those import) and asks you when one deletes files, cloud resources or
  database content, or can't be read beforehand. The reading happens on your machine: the kind of
  finding, the file's name and the line are sent, never the script's text. Removing build output such
  as `dist` or `node_modules` isn't reported. It is a text check, not a sandbox: a target worked out
  while the script runs, or a compiled program, isn't seen.
- **`steerplane claude-code install --scope managed`** puts the hooks in the system folder only an
  administrator can change, so an agent running as you can't remove or switch them off. Without
  administrator rights it prints the command to finish with. The script check runs from your Python
  folder, so install SteerPlane with an administrator's Python if that folder must be out of reach too.
- **`python -m steerplane.claude_code uninstall`**, and `CLAUDE_CONFIG_DIR` is respected for
  `--scope user`.
- **More tool names are understood** by `steerplane hook --name <tool>`: Droid, Augment, Kiro,
  OpenHands and Kimi Code, and their event field names.

### Fixed
- **Opening an old chat charged its whole history to the key.** What a chat used before SteerPlane
  first saw it is no longer counted (Claude Code, Antigravity, Gemini CLI, Copilot CLI and others).
- **Hooks no longer load Python files from the project folder.** A file named `json.py` or
  `steerplane` in the project could have replaced the check. Run `install` again to get this.
- **Hooks installed from a virtual environment on Mac and Linux** use that environment's Python.
- **Folder names with non-English letters on Windows** are read correctly by the hooks.

Run `steerplane claude-code install` again after upgrading: that is what adds the script check.

## [1.6.1]

Up-to-date prices for 284 models, cost limits that hold for brand-new models and very long prompts,
and a gateway that stays responsive when many slow calls run at once.

### Added
- **Prices for 176 more models** (284 in all), read from the makers' own pricing pages on
  22 December 2026, and from OpenRouter's catalogue where a maker shows no price: GPT-6.3 Astra,
  GPT-6.2 Astra / Sol / Cyber, GPT-6.1 Terra, Claude Opus 5.6 and Sonnet 5.6, Gemini 4 and Helium,
  Grok 4.3 to 4.7, DeepSeek V4.1 and V4 Pro, Mistral 5, Qwen 3.5 to 4, Kimi K2.5 to K3.1, GLM 4.5 to
  5.4, MiniMax M2.5 to M4, Meta Muse, Llama 3.1 to 4, Amazon Nova, Cohere, Perplexity and
  embedding models.
- **Rates for very long prompts** (`long_context`) for OpenAI, Gemini Pro, Grok, Qwen and MiniMax
  models. `price_per_token(model, prompt_tokens)` and `pricePerToken(model, promptTokens)` take the
  prompt size.

### Changed
- **A model that isn't in the table yet is priced at its family's highest current rate** (GPT, Claude,
  Gemini, Grok, DeepSeek, Mistral, Kimi) instead of a flat $2 per 1M tokens, so a cost limit stops it
  early rather than late. Other unknown models keep the $2 estimate. Both are still logged once with
  the line to set the real price.
- **Updated prices:** GPT-5.6 Sol is $5 / $30, Mistral Large 4 is $0.70 / $2.10, Gemini 4 Argon is
  $4 / $20. Gemini 3.8 and 3.6 Flash use the price Google has announced from 1 January 2027, and
  DeepSeek its peak-hours price.

### Fixed
- **`set_model_price()` / `setModelPrice()` were ignored for steps logged by hand** with token counts;
  they applied only to calls `@guard` counted by itself.
- **The gateway kept a database connection for as long as a model took to answer.** About 30 slow
  calls at once could use up the pool and hold up every other call. It now gives the connection back
  while waiting, and before it replies.
- An older model id is no longer read as a newer one with a similar number (`gpt-4-1106-preview` was
  priced as GPT-4.1).

## [1.2.6]

Cursor support, with limits that work in the middle of a turn, and faster coding-agent hooks.

### Added
- **`steerplane cursor install`** (`--scope user|project`, `--save-key`, matching `uninstall`): every
  action Cursor's agent takes is checked before it runs. If the check fails or can't be made, the
  action is refused. `steerplane install` finds Cursor too.
- **Spend and token limits in the middle of a Cursor turn.** Cursor gives exact token counts only
  when a turn ends. Until then its hook sends an estimate with each action, and the server refuses
  the next action once a limit would be passed. An estimate never enters the run's totals.

### Changed
- The hook command no longer loads the whole SDK, so each check starts in under half the time.

## [1.2.5]

Prices for cloud model ids, a way to price any model, a loop threshold setting, and docs that say
exactly what each part checks.

### Added
- **`set_model_price(model, input_per_million, output_per_million)`** (Python) and
  **`setModelPrice`** (TypeScript): price a model the built-in table doesn't have, or override a
  price. Applies to calls `@guard` counts by itself. The gateway reads `STEERPLANE_MODEL_PRICES`
  (JSON, USD per 1M tokens); a malformed value stops start-up with a clear error.
- **`loop_min_repetitions`** (TypeScript `loopMinRepetitions`) in `@guard`, `SteerPlane.run()`,
  `.steerplane.yml` and the LangChain, OpenAI Agents SDK, CrewAI and AutoGen integrations. The
  CrewAI, AutoGen and OpenAI Agents integrations also take `loop_window_size`.
- **SECURITY.md:** how to report a vulnerability, supported versions, and what data the SDKs,
  gateway and hooks send.

### Fixed
- **Bedrock, Vertex and router model ids were priced at the default estimate.** Region and vendor
  prefixes (`us.anthropic.`, `meta.`), `-v1:0` and `@date` suffixes, `llama3` / `llama-3` and
  dot/dash version spellings now resolve in the Python SDK, TypeScript SDK and gateway alike.
- **Unpriced models were silent.** Each one is now logged once with the fix.

### Docs
- Exact loop rules with examples; which limits several agents share (per key and per session);
  where `@guard`, the integrations and the gateway stop, with what to use there; what the open
  source version and SteerPlane Cloud each cover; `steerplane install`, `run`, `hook` and Hermes.

## [1.2.4]

The gateway checks tool calls against your policies, streamed replies stop at the cost limit,
and a kill reaches a live run within about two seconds.

### Added
- **Gateway action rules on tool calls.** Tool names in model replies are checked against the
  active saved policies (deny, allow, rate limits, approval) on the OpenAI route (OpenAI and Claude
  models) and the Anthropic Messages route, streamed or not. A refused tool call is never
  delivered: HTTP 403 (429 for a rate limit), or an error event that ends the stream.
- **Streamed replies stop at the cost limit** inside `@guard` / `guard()`.
- **`kill_check_interval_sec`** (default 2) and **`on_kill`**: `steerplane runs kill` cuts a live
  stream and refuses the next call within about two seconds.
- **`@steerplane.tool`** (TypeScript `tool()`): a tool your code runs is checked before its body
  runs; a tool the model asked for is counted once.
- **Wider automatic coverage (Python):** Anthropic `messages.stream()`, `google-genai`, LiteLLM,
  MCP `ClientSession.call_tool`, and threads started inside the run.

### Fixed
- The gateway's repeated-prompt check looks back from the newest prompt, so a loop that starts
  partway through a session is caught.
- A run ended from a worker thread no longer stays active in the code that started it.

## [1.2.3]

Fixes found by testing 1.2.2 from PyPI against SteerPlane Cloud and a self-hosted server.

### Added
- **Coding-agent hooks check what a call writes for secrets and personal data, on your machine.** Before a write, edit or patch, the hook scans the content for keys (AWS, GitHub, OpenAI, Anthropic, Stripe, Slack, private keys and others), card numbers and other personal data, and sends only the names of what matched (for example `aws_access_key`), never the content. A server with a secret guard (SteerPlane Cloud) can then refuse the write. Works for Codex, Antigravity, Gemini CLI, Copilot CLI, OpenCode and OpenClaw.
- **Agents that can't ask a person now wait for one.** Codex, Gemini CLI and OpenCode send that they can't ask. A server that supports it (SteerPlane Cloud) holds the call for up to 60 seconds while someone answers on its Approvals page; with no answer the call is refused and can be run again. The hooks' time limits were raised to match.
- **OpenClaw sends its workspace folder**, taken from the agent-level hooks, so write-folder limits work with relative paths.

### Fixed
- **Antigravity and OpenCode hooks send the working folder** (`cwd`: Antigravity's own `cwd`, else its first workspace; OpenCode's project `directory`). Without it, a write-folder limit refused every Antigravity file write and OpenCode writes sent as full paths, and runs were not named after the project.
- **`http://localhost` on Windows.** The SDK client, the agent hooks, the Claude Code hook and the CLI now connect to the loopback address that answers (127.0.0.1, then ::1, 0.5 s each) instead of waiting about 2 s per refused address. A `@guard` run with no server went from about 4 s to under 0.1 s after the first; a run against a server on 127.0.0.1 from about 6 s to 0.04 s; a Codex hook call to a local server from about 3 s to 1 s. An unreachable API is remembered for 30 s (one warning, no wait per run). Other hosts and https URLs are unchanged.

## [1.2.2]

Six more coding agents: Codex, Antigravity, OpenCode, OpenClaw, Gemini CLI and GitHub Copilot CLI.

### Added
- **`steerplane <agent> install|uninstall`** for `codex`, `antigravity`, `opencode`, `openclaw`,
  `gemini-cli` and `copilot` (`--scope user|project`, `--url`, `--save-key`). Command-hook agents
  get entries in their own hook file (other hooks kept, `.bak` written); OpenCode gets a plugin
  file; OpenClaw gets a plugin folder that is registered with `openclaw plugins install --link`
  when `openclaw` is on the PATH (with the options each OpenClaw version accepts). `--save-key`
  writes `~/.steerplane/credentials.json`. The OpenClaw plugin reads its key from that file or
  its OpenClaw config, never from environment variables, which OpenClaw's plugin scanner blocks.
- **`python -m steerplane.agent_hooks hook <agent>`**, the hook command those agents run. It checks
  each tool call with the server before it runs (refused if the server can't be reached or answers
  something it can't read) and sends the token counts of each model call once, read from the
  agent's own event or session file: Codex PostModelRequest, Antigravity's transcript, Gemini CLI's
  session file, Copilot CLI's usage records. The OpenCode plugin counts each model step; the
  OpenClaw plugin counts each saved reply and gates new turns. Only tool names, what a tool acts on
  (commands, paths, URLs, the file names a patch touches), session ids, model names and token
  counts are sent, never file contents, prompts or replies.
- **API: `POST /hooks/{agent}`** with the same checks as `/hooks/claude-code`: policies named after
  the agent, or `coding-agents...` for every agent including Claude Code; patterns use Claude Code
  tool names (`Bash(...)`, `Write(...)`, `Edit(...)`) and also the agent's own; spend and token
  limits; one run per session named `<agent>:<key name>`. Hook policies are not sent to SDK runs.
- Codex, Gemini CLI and Copilot CLI hooks also send the session's working folder, so a server can
  name the run after the project.
- Tested against the real agents (Codex 0.174.0, Antigravity 1.0.14, OpenCode 1.19.5, OpenClaw
  2026.12.3, Copilot CLI 1.0.67; Gemini CLI 0.72.0 against a local stand-in for the Gemini API):
  allowed call, denied call, approval pattern, `.env` write, server down, and a spend limit
  crossed mid-session. Token counts matched each agent's own records exactly.

### Not supported
- Replit Agent (no hook or plugin API). Cursor, Windsurf and Kiro are not covered yet.

## [1.2.1]

Claude Code sessions: spend and token limits, and runs that end.

### Added
- **`steerplane claude-code install`** adds SteerPlane's hooks to a Claude Code settings file
  (`--scope local|project|user`; other hooks are kept and a `.bak` copy is written).
  `--save-key` also stores `STEERPLANE_API_KEY` in that file's `env` (never in the shared project
  file). `steerplane claude-code uninstall` removes them again. PreToolUse goes to the SteerPlane server as
  an http hook, so each tool call is checked before it runs and is refused if the server can't be
  reached.
- **`steerplane claude-code hook`**, run by Claude Code on UserPromptSubmit, PostToolUse, Stop,
  SubagentStop and SessionEnd. It reads the token usage of the model calls written to the session
  transcript (and a subagent's transcript) since the last event and sends it with the event, each
  call once. Only message ids, model names and token counts are sent, never prompts, replies, file
  contents or tool output. If the server can't be reached the usage is kept and sent with the next
  event; `--fail-closed` refuses new prompts until it answers. Works without the `cli` extra, and
  `python -m steerplane.claude_code` does the same. Usage is not sent when `ANTHROPIC_BASE_URL`
  already points at SteerPlane, because the gateway counts those calls itself.
- **API: `POST /hooks/claude-code`.** Checks each tool call against the active policies named
  `claude-code...` (deny, allow and approval patterns on the tool name or `Tool(argument)`; approval
  makes Claude Code ask the user), prices the usage the hook sends, shows tokens and cost on the
  run, refuses the next prompt and tool call once the session's cost limit, the key's monthly
  budget or the token limit is reached (and lets the session carry on once it is raised), and
  marks the run completed when the session ends. A missing or wrong key is refused, never let
  through. `claude-code` policies are no longer sent to SDK runs by `GET /sdk/policy`.
- **`STEERPLANE_MAX_TOKENS_PER_RUN`** (API setting, default 0 = off): most tokens, prompt-cache
  tokens included, one gateway or Claude Code run may use.

### Fixed
- **Gateway runs no longer read "running" forever.** A session with its own id (Claude Code, or
  `X-SteerPlane-Session`) never expired, so its run never ended. Runs with no activity for
  `STEERPLANE_GATEWAY_SESSION_IDLE_SEC` (default 30 minutes) are now marked completed when runs are
  listed or opened, and the same run opens again if the session carries on.

## [1.2.0]

`@guard` / `guard()` track model calls on their own, saved policies reach SDK runs, Claude Code can
run through the gateway, and the gateway is much faster.

### Changed
- **`@guard` (Python) and `guard()` (TypeScript) now track model calls on their own.** Inside a
  guarded function, every call through the `openai` client (Chat Completions and Responses) or the
  Anthropic client (Messages), including streaming, is checked against the step and cost limits
  before it is sent, then recorded as a step with tokens and cost (Claude prompt-cache tokens
  included). Tool calls the model asks for are checked against the policy before your code can run
  them; approval rules get the tool's arguments in the approval callback. Once a limit stops the
  run, later calls raise and are not sent. Repeated model calls are not treated as a loop; tool-call
  loop checks run only when loop detection is set on explicitly.
  - Python: sync and async `create` / `parse`. Not covered: threads started inside the run, the
    `.stream()` helpers and `with_streaming_response`.
  - TypeScript: `create`, and the `parse`, `stream` and `runTools` helpers built on it;
    `.withResponse()` keeps working; ESM and CommonJS copies of the clients are both patched. Not
    covered: `.tee()` / `toReadableStream()`. `instrumentModule(mod)` patches a client module the
    SDK cannot find on its own.
  - Both: other HTTP clients are not covered, and OpenAI streams need `include_usage` for cost.
- **Behaviour change:** if you already log model calls yourself inside `@guard` / `guard()`, each
  call is now counted twice. Pass `auto_instrument=False` (Python, also in `.steerplane.yml`) or
  `autoInstrument: false` (TypeScript) to keep the old behaviour. Use it with the Python framework
  integrations too.
- TypeScript `RunManager` gains `checkBeforeStep(action?, metadata?)`, `isTerminated`, and
  `checkPolicy` / `loopCheck` options on `logStep`, matching Python.
- PyPI classifier is now "Development Status :: 4 - Beta".

### Added
- **Claude Code and the Anthropic SDKs through the gateway.** New Anthropic-format routes:
  `/gateway/v1/messages` and `/gateway/v1/messages/count_tokens`, and `/gateway/v1/models` also
  answers Anthropic clients. Set `ANTHROPIC_BASE_URL=<host>/gateway`, the `sk_sp_` key as
  `ANTHROPIC_AUTH_TOKEN` or `ANTHROPIC_API_KEY`, and the Anthropic key in `X-LLM-API-Key`
  (`ANTHROPIC_CUSTOM_HEADERS`). Bodies and `anthropic-*` headers are forwarded unchanged, streams
  are relayed event by event, and upstream errors pass through. Model rules, session cost, monthly
  budget and requests per minute are checked; a stream is stopped with an Anthropic error event at
  the session cost limit. The repeated-prompt check does not run on this route.
- **`GET /sdk/policy`** returns the active saved policies. It uses the same auth as `/runs`.
- The Python and TypeScript SDKs load those policies when a run starts and check every reported
  step against them, alongside the rules set in code. A refusal names the policy.

### Fixed
- **Saved policies did not apply to anything.** Policies created in the dashboard or REST API were
  stored but never reached SDK runs. They now do (see Added). The gateway still applies no action
  rules.
- **`policy.rate_limits` in `.steerplane.yml` was ignored by `@guard`.** It is now applied.
- **An `approval_callback` passed without any code rules was dropped.** It is now kept, so it can
  answer a saved policy's `require_approval` rule.
- **Claude prompt-cache tokens were not billed.** Anthropic's `input_tokens` leaves out cache reads
  and writes, so spend limits under-counted caching agents. Cost now uses the full usage block:
  cache writes at 1.25x (5 min) or 2x (1 h), cache reads at the model's rate, fast-mode and
  long-context prices, 1.1x for US-only inference, and $0.01 per web search.
- **Claude on `/gateway/v1/chat/completions` lost tool calls, and streams came back in Anthropic's
  format.** Tools, `tool_choice`, assistant tool calls, tool results and images are now translated
  to Anthropic's format and back, and Claude streams are converted to OpenAI
  `chat.completion.chunk` lines with the mid-stream cost stop still in place.

### Changed
- **The gateway adds about 5 ms per call instead of about 950 ms** (local benchmark, 1,000 requests
  against an instant fake upstream). One pooled upstream client, in-memory counters for session
  cost, monthly cost, requests per minute and step numbers, and the database row written after the
  response. Key revocation and run kills are still checked on every call.
- PyPI classifier is now "Development Status :: 4 - Beta".

## [1.1.5]

Small cost limits are readable in messages.

### Fixed
- **Cost limits under $1 were rounded to $0.00 in messages.** A run with a $0.001 ceiling stopped
  with "Current: $0.0011, Limit: $0.00". Limits of $1 or more still print with two decimals. A
  smaller limit gets 4 decimals, or 6 below $0.0001, and a limit too small for that is shown in
  short scientific form, so a limit above zero never reads as zero. This covers the cost errors and
  messages in the Python and TypeScript SDKs and the gateway's session, monthly and mid-stream
  messages.

### Added
- `format_limit` in the Python SDK and `formatLimit` in the TypeScript SDK.

## [1.1.4]

`steerplane runs kill` now stops a live run.

### Fixed
- **Killing a run did not stop it.** The kill only changed the run's status on the server. The agent
  kept running, and the run's cost and step totals were reset to 0. Now `/runs/step` returns 409 once
  a run is terminated. The Python SDK stops at the next logged step and raises `RunTerminatedError`.
  The TypeScript SDK sends steps without waiting, so it stops one step later.
- `/runs/end` keeps the cost and step totals already recorded when the request does not send them.

### Added
- Tests for the kill, and for step, cost and deny limits holding when the API goes down mid-run or is
  down from the start.

## [1.1.3]

The framework integrations now stop runs. Before this release, with the setup the docs showed, they
recorded calls but did not stop a run.

### Fixed
- **LangChain, OpenAI Agents SDK, CrewAI and AutoGen integrations.** Each now checks the cost, step
  and runtime limits and the policy rules before every model call and tool call, through the
  framework's own callbacks, and a refusal ends the run. Tested by running each framework against a
  server that counts requests, and with a real model through OpenRouter.
- Integrations charge the token usage the model reports, at the SDK's canonical prices. Their old
  character estimates and separate price tables are gone.
- Policy rules in the integrations match the tool's name, and no longer apply to model calls.
- Routed model names such as `openai/gpt-4o-mini` are priced by their last segment in the Python and
  TypeScript SDKs, as the gateway does.
- Gateway streaming failed on every real request: the client talking to the model provider closed
  before the first chunk. Non-streaming calls were not affected.
- PostgreSQL: creating an API key returned 500, because the key prefix was too long for its column.
  This includes `docker-compose.hosted.yml`. Run migrations to pick up the fix.
- The API's request and error logs disappeared after startup.
- The gateway charged routed model names such as `openai/gpt-4o-mini` at the default rate.

### Changed
- **Loop detection is off by default in the four integrations.** It matches on action names only, so
  now that a stop really stops the run, it would end legitimate runs that call the same tool over a
  list. Pass `detect_loops=True` to turn it on. `guard` and `RunManager` are unchanged.
- **LangChain:** a refusal now stops the run by default. Pass `enforce=False` to record only.
- **OpenAI Agents SDK:** pass `hooks=hooks.run_hooks` to `Runner.run`. Calling the Runner without them
  records nothing.
- **CrewAI:** needs 1.15.35 or newer. Adds `monitor.kickoff_async(crew)`. When CrewAI retries an empty model answer inside one call, the retry counts as a step too. `step_callback` is kept for existing setups but records nothing,
  because CrewAI's call hooks do the counting. Use `monitor.kickoff(crew)`.
- **AutoGen:** targets AG2's classic API. The `autogen` extra now installs `ag2` before 1.0. The newer
  `autogen-agentchat` package is a different API and is not supported.
- Added an `openai-agents` extra.

### Known limits
- An integration only sees the calls it is passed to. See "What the integrations don't cover" in the
  README. To limit every call whatever the agent structure, use the gateway.
- Tool calls a model asks for together can pass the step limit by up to the size of the batch.

## [1.1.2]

Pricing fixes. Backward compatible with 1.1.1: every existing table entry is unchanged.

### Fixed
- **Ids priced as an older model with a similar name.** Names resolve by longest matching
  prefix, so an id with no row of its own took the price of a shorter one. `gemini-pro-latest`
  was priced as the old `gemini-pro` row ($0.25/$0.50 per 1M instead of $2/$12), `gpt-5.6-cyber` as
  `gpt-5` ($1.25/$10 instead of $12.50/$75), `gpt-5.5-cyber` as `gpt-5.5`, and current Mistral
  ids such as `mistral-large-2512` and `mistral-small-2603` as the older `mistral-large` and
  `mistral-small` rows. Each now has its own row.

### Changed
- **Pricing table updated to 106 models** (from 83), checked against the OpenAI, Anthropic,
  Google and Mistral pricing pages on 21 Oct 2026. Adds Mistral Large 4 and Large 3, Medium 3.5,
  Small 4, Codestral and Ministral 3 (14B, 8B, 3B) by their API ids; GPT-5.6 Cyber, GPT-5.5
  Cyber and GPT-Rosalind (research, discovery); Gemini Robotics-ER 2 Preview; and the `-latest`
  aliases for Gemini Pro, Flash and Flash-Lite and for the Mistral models. A `-latest` alias is
  priced as the family's current model on 21 Oct 2026 (Mistral Large: Large 4, the higher of
  the two current Large prices).
- **Not in the table:** audio, image, video, speech, realtime, transcription and embedding models,
  and ids with a cloud or router prefix (for example Bedrock's `anthropic.` ids or
  `provider/model` names). Pass your own per-step cost for those, and for exact billing on any
  model.
- A test now checks every text model id on the four providers' pricing pages against its
  published price.

## [1.1.1]

Pricing fixes. Backward compatible with 1.1.0: every existing price is unchanged.

### Fixed
- **Dated model names are now priced correctly in the SDK cost trackers.** The Python
  `CostTracker` and the TypeScript `CostTracker` looked model names up exactly, so a
  provider-reported id such as `gpt-4o-2024-08-06` was priced at the `default` rate. Both
  now resolve names by longest matching prefix, the same way `pricing.calculate_cost` and
  the gateway already did.

### Changed
- **Pricing table updated to 83 models** (from 23), checked against the OpenAI, Anthropic
  and Google pricing pages on 21 Oct 2026. Adds current models such as the GPT-6, GPT-5.x,
  GPT-4.1 and o3/o4 families, Claude Fable 5.1, Opus 5.5, Sonnet 5.5 and Haiku 5.5 (by
  their API ids, e.g. `claude-sonnet-5-5`), and Gemini 4 Argon, 3.8 Flash, 3.1 Pro and the
  2.5 family. This also fixes `gpt-4.1` being priced as `gpt-4` ($30/$60 per 1M) through
  prefix matching. Every existing entry and price is unchanged. Long-context tiers and
  announced future price changes are not modelled; pass your own per-step cost for exact
  billing.

## [1.1.0]

Team hosting and fixes. Backward compatible with 1.0.0: every new option defaults to the
old behaviour, so existing SDK and gateway integrations keep working without edits.

### Added
- **`detectLoops` option in the TypeScript SDK** (default `true`). Set it to `false` on
  `guard()`, `SteerPlane.run()`, `createRun()` or `RunManager` to stop loop detection from
  ending a run. Cost, step, runtime and policy limits still apply.
- **`docker-compose.hosted.yml`** for running one server for several teams. Run auth is
  always on, the admin token is required, the Postgres port is not published, and the
  API and dashboard listen on `127.0.0.1` behind your HTTPS proxy. Settings live in
  `.env.hosted` (template: `.env.hosted.example`, git-ignored). Guide:
  `docs/hosted-deployment.md`.
- **Team sign-in on the dashboard.** The navbar **Sign In** box now accepts a team API key
  (`sk_sp_...`) as well as the admin token. A team key is sent as
  `Authorization: Bearer`, so with run auth on the team sees only its own runs. Policies
  and API keys stay admin-only. The API Keys page snippets now show the dashboard's
  configured API address instead of always `http://localhost:8000`.

### Fixed
- **Dashboard image now uses the configured API address.** `NEXT_PUBLIC_API_URL` is
  compiled into the browser bundle at build time, but the Dockerfile never received it,
  so a dashboard built from it always called `http://localhost:8000`. It is now a build
  argument (default unchanged), and both compose files pass it.
- **API works again on a fresh install with SQLAlchemy 2.1.** SQLAlchemy 2.1 changed the
  driver behind a bare `postgresql://` URL from psycopg2 to psycopg 3, which is not
  installed, so the API and its migrations failed at startup with
  `ModuleNotFoundError: No module named 'psycopg'`. `DATABASE_URL` now names psycopg2
  explicitly (`postgres://` is accepted too). URLs that already name a driver are left
  alone.

- **`detect_loops` now works in the Python SDK.** The docs have listed
  `@guard(detect_loops=True)` since v0.1.0, but the parameter did not exist, so passing it
  raised `TypeError`. It is now accepted (default `True`) by `@guard`, `SteerPlane.run()`,
  `RunManager` and the LangChain, CrewAI, AutoGen and OpenAI Agents integrations, and can
  be set in `.steerplane.yml` either under `defaults:` or at the top level. Setting it to
  `False` stops loop detection from ending a run; cost, step, runtime and policy limits
  still apply.
- **Limits at the top level of `.steerplane.yml` are no longer ignored.** Several docs showed
  `max_cost_usd`, `max_steps` and similar keys at the top level, but the loader only read them
  under `defaults:`, so those runs silently used the built-in limits (for example a $50 cost
  ceiling instead of the $10 written in the file). Limits are now read from `defaults:` first,
  then from the top level, and an empty `defaults:`, `policy:` or `alerts:` section no longer
  crashes the loader. The docs now show the `defaults:` form.

### Documentation
- **Package README corrections.** The npm README's policy example called `addDeny`,
  `addRateLimit` and `addApproval`, which do not exist; it now uses the real `guard()` policy
  options. Built-in pricing covers 23 models (not 25+), and both READMEs show how to pass your
  own cost for other models. "Dual enforcement (Kill/Alert)" was removed from the package
  headlines because alert mode needs a backend the free self-hosted API does not include.
  `steerplane runs kill` is described as marking a run terminated (it does not stop a running
  agent), and the Postgres version matches the compose files (16).

### Security
- **The API no longer prints the database password at startup.** The startup banner
  echoed `DATABASE_URL` as-is, so the Postgres password ended up in console and container
  logs. It is now shown with the password masked (`postgresql://user:***@host/db`).

## [1.0.0]

First stable release. Security hardening, an open-core tier split, and a less
false-positive-prone loop detector. The public API is unchanged from 0.4.1, so
existing SDK and gateway integrations keep working without edits.

### Added
- **Optional data-plane authentication** (`STEERPLANE_REQUIRE_RUN_AUTH`, default off).
  When enabled, `/runs/*` and `/telemetry` require a SteerPlane API key
  (`Authorization: Bearer sk_sp_...`) or the admin token (superuser). Reads **and writes**
  are authorized by run ownership: a non-admin key may only read/write/step/end runs it
  owns; legacy NULL-owned runs are visible to admin only. Runs are stamped with the owning
  API key (`runs.api_key_id`, new migration). While off, unauthenticated calls are
  warn-logged so the existing keyless SDK/self-host flow is unchanged.

### Changed
- **Open-core tier split.** Alert-mode human-approval workflow (with email/webhook
  notifications), server-side provider-key vaulting, and the Redis-backed gateway state
  backend are now part of the hosted/enterprise plan and no longer ship in this public
  repo. The free self-hosted API runs kill-mode enforcement with an in-memory gateway
  state store. The SDK still exposes the `enforcement="alert"` client-side options — they
  work automatically against a hosted/enterprise deployment, and fail closed (safely
  terminate the run) against the free self-hosted API.

### Fixed
- **LangChain enforcement is no longer advisory.** LangChain's callback manager caught
  `SteerPlaneError` raised from the handler and let the agent run to completion after a
  violation. Passing `enforce=True` to `SteerPlaneCallbackHandler` now sets `raise_error`
  so the exception propagates and the run actually stops. The handler also accepts
  `loop_window_size`, which it previously ignored.
- **Ending a run no longer masks the error that caused it.** When a framework starts a run
  on one context and ends it on another (LangGraph tool nodes, CrewAI workers, asyncio
  tasks), resetting the context token raised `ValueError` and hid the real
  `SteerPlaneError`. The reset is now best-effort.
- **Loop detector** is less false-positive prone: single-action loops now require **≥3**
  consecutive repetitions (a benign double-call no longer terminates a run); multi-step
  patterns are unchanged. The TypeScript detector was also brought to parity with the
  end-anchored Python algorithm (it was still start-anchored, missing phase-shifted loops).
- Gateway now accumulates usage and enforces the mid-stream cost kill for **Anthropic**
  streams (previously dead code: Claude streams logged $0 and never tripped the ceiling).
- `@guard` now supports **async** agent functions instead of silently no-op'ing them.
- Client degrades once on an API **timeout** instead of stalling every step.
- Baseline **Alembic** migration added; `entrypoint.sh` fails loudly on migration errors.

### Changed
- Dashboard `middleware.ts` migrated to the Next.js 16 `proxy.ts` convention.
- Docs: corrected the gateway key-isolation and cost-ceiling descriptions to match behavior.
- **Single source of truth for model pricing.** `model_pricing.json` (USD per 1M tokens) is now
  canonical; the Python SDK, API gateway, and TypeScript SDK all derive their pricing from it, and
  a cross-language consistency test fails if the copies drift or resolve different costs. The
  Python SDK now prices all 24 models instead of falling back to a default for 16 of them.

## [0.4.1]

Patch release: stability, deployment correctness, and a hosted live demo. No
public API changes since 0.4.0 — existing SDK and gateway integrations keep working.

### Added
- **Env-gated demo mode** for the hosted live demo (`NEXT_PUBLIC_STEERPLANE_DEMO`).
  When enabled, the dashboard serves mock data and opens straight into the console;
  self-hosted installs (flag off) are unchanged and talk to the real API.
- API prints the dashboard URL on startup to remove localhost ambiguity.
- Patent-pending notice (IN 202641071111 A1) and `steerplane.com` across the project.

### Changed
- Synced every version reference to `0.4.1` (SDKs, API, dashboard, User-Agent strings).
- Dashboard hides alert-only fields in Kill mode instead of disabling them.

### Fixed
- **FastAPI lifespan**: migrated startup off the deprecated `@app.on_event("startup")`
  handler to the `lifespan` context manager.
- **Loop detector**: the sliding-window check is now anchored at the end of the window,
  so phase-shifted loops (e.g. `[X, A, B, A, B, A, B]`) are detected.
- **CI gating**: API tests now resolve and run from inside `api/` via `api/conftest.py`
  (the suite no longer silently collects nothing).
- Windows console Unicode safety for run logging output.

## [0.4.0]

Initial public feature set. See the "What's New in v0.4.0" sections in the package
READMEs and `docs/` for the full breakdown.

### Added
- SSE streaming in the gateway with mid-stream cost enforcement.
- Docker Compose (API + Dashboard + PostgreSQL + Redis) and Alembic migration scaffolding.
- GitHub Actions CI/CD pipeline (lint, test, Docker build).
- CLI tool (`steerplane runs`, `steerplane keys`, `steerplane status`).
- Config file support (`.steerplane.yml`) with auto-discovery.
- Framework integrations: LangChain, OpenAI Agents SDK, CrewAI, AutoGen.

[1.2.1]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.2.1
[1.2.0]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.2.0
[1.1.5]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.1.5
[1.1.4]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.1.4
[1.1.3]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.1.3
[1.1.2]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.1.2
[1.1.1]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.1.1
[1.1.0]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.1.0
[1.0.0]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v1.0.0
[0.4.1]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v0.4.1
[0.4.0]: https://github.com/vijaym2k6/SteerPlane/releases/tag/v0.4.0
