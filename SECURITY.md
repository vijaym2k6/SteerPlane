# Security Policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue:

- **Email:** steerplaneai@gmail.com, subject "SECURITY: <short summary>"
- **Or:** a private report through GitHub ("Security" tab, "Report a vulnerability")

Include the version, what you did, what happened, and how to reproduce it. We aim to reply
within 3 working days, agree a fix and a disclosure date with you, and credit you in the release
notes if you want.

## Supported versions

Security fixes go into the latest minor release (currently 1.2.x) of the Python and TypeScript
SDKs, the API and the dashboard. Please upgrade before reporting.

## What data goes where

**The SDKs (`@guard`, `guard()`, integrations)** send data only to the SteerPlane API you set
(`STEERPLANE_API_URL` or `api_url`; your own server, or SteerPlane Cloud if you choose it).
Nothing is sent to us otherwise. For each run they send: the agent name and limits; for each step,
the action name (a tool name, or `llm:<model>` for a model call), token counts, cost, latency,
status, the error message if a step was refused, and any `metadata` you pass yourself. They do not
send prompts, model replies or tool arguments. Tool arguments are only passed, on your machine, to
your own `approval_callback`. The SDKs also read the saved policies (`GET /sdk/policy`) and, while a
run is live, its status, so a kill reaches it. If the API can't be reached, limits keep working
on your machine.

**The gateway** forwards each request to the model provider (that is its job) and stores, per
call: the session, model, token counts, cost, latency, status and, when a tool call is refused,
the tool name and the rule. It does not store prompts or replies. The provider key you send in
`X-LLM-API-Key` is forwarded and not stored.

**Coding-agent hooks** send tool names, commands, file paths, addresses, session ids, model names
and token counts. They never send file contents, prompts or replies. Content written by a tool call
is scanned on your machine, and only the names of matched rules are sent.

## Hardening a self-hosted server

- Set `STEERPLANE_ADMIN_TOKEN` (otherwise one is generated at start-up) and keep the API behind HTTPS.
- Set `STEERPLANE_REQUIRE_RUN_AUTH=true` so only valid `sk_sp_` keys can write runs.
- Set `REDIS_URL` when you run more than one API worker.
- Use a strong `POSTGRES_PASSWORD` (Docker Compose requires one).
