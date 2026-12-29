# LiteLLM playground

A local test bed for seeing how an API call goes through LiteLLM, on the Claude subscription.

```
Claude Code ──► LiteLLM proxy (Docker, 127.0.0.1:4000) ──► api.anthropic.com/v1/messages
  Authorization: Bearer sk-ant-oat01-…   (subscription token, forwarded as-is)
  x-litellm-api-key: Bearer sk-…         (LiteLLM virtual key, checked and dropped by LiteLLM)
```

## What's here
- `docker-compose.yml`: stock LiteLLM image + Postgres. `LITELLM_LOG=DEBUG` by default, so LiteLLM logs each
  request it forwards to Anthropic as a curl command (the token is masked).
- `config.yaml`: one keyless `anthropic/*` deployment. LiteLLM's built-in Anthropic provider forwards the
  client's subscription token and adds the `oauth-2025-04-20` beta header. No LiteLLM code is changed.
- `trace_call.py`: sends one prompt through the proxy with Claude Code and prints each hop: what Claude Code
  sends, what LiteLLM receives, what it forwards to Anthropic, the response, and the spend-log row.
- `ping_pong.py`: sends "ping" to haiku, sonnet and opus through the gateway and expects "pong". Each model
  passes only if LiteLLM's spend log has its call; it also checks that a request without a LiteLLM key is refused.
- `claude-litellm.ps1`: interactive Claude Code through the proxy.
- `.venv/` (gitignored): the LiteLLM Python package (1.115.1), to read its source, e.g.
  `.venv/Lib/site-packages/litellm/llms/anthropic/common_utils.py` (OAuth token handling).
- `.env` (gitignored): your subscription token (`CLAUDE_SETUP_TOKEN`), master key, salt key, Postgres password,
  `LITELLM_VIRTUAL_KEY`. Start from `.env.example`. A `CLAUDE_SETUP_TOKEN` environment variable overrides it.

## Run
```powershell
docker compose up -d
uv venv .venv; uv pip install --python .venv litellm requests   # once, after a fresh clone
.venv\Scripts\python ping_pong.py                                  # ping-pong test, all three models
.venv\Scripts\python trace_call.py --model haiku                   # or sonnet / opus, --prompt "..."
docker compose logs -f litellm                                     # the raw debug log
```
UI: http://127.0.0.1:4000/ui (user `admin`, password = `LITELLM_MASTER_KEY`). Set `LITELLM_LOG=INFO` in `.env` for
quieter logs.

After a fresh clone, `cp .env.example .env` and fill in `CLAUDE_SETUP_TOKEN` (from `claude setup-token`),
`LITELLM_MASTER_KEY`, `LITELLM_SALT_KEY` and `POSTGRES_PASSWORD`, start
the stack, then make a virtual key and add it as `LITELLM_VIRTUAL_KEY`:
`curl -X POST http://127.0.0.1:4000/key/generate -H "Authorization: Bearer <master key>" -H "Content-Type: application/json" -d '{"models":["anthropic/*"]}'`

## Limit
On the subscription only Claude Code (or the Agent SDK) can be the client, for your own use. Other apps calling
LiteLLM with the subscription token are refused by Anthropic and are outside Anthropic's terms; to test those,
add a deployment with an Anthropic API key.
