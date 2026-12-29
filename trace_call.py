"""Send one prompt through LiteLLM and show each hop of the API call.

Claude Code (on the subscription) -> LiteLLM proxy -> api.anthropic.com

Usage:  .venv/Scripts/python trace_call.py [--model haiku|sonnet|opus] [--prompt "..."]
Needs:  the Docker stack running (docker compose up -d) with LITELLM_LOG=DEBUG (the default here).
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
PROXY = "http://127.0.0.1:4000"


def read_env(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def section(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 70 - len(title)))


def short(text: str, n: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n] + " ..."


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--prompt", default="Reply with exactly: OK")
    args = ap.parse_args()

    env_file = read_env(HERE / ".env")
    key = env_file.get("LITELLM_VIRTUAL_KEY")
    master = env_file.get("LITELLM_MASTER_KEY")
    token = os.environ.get("CLAUDE_SETUP_TOKEN") or read_env(HERE.parent / "opencode-pdlc" / ".env").get("CLAUDE_SETUP_TOKEN")
    if not key or not token:
        sys.exit("Missing LITELLM_VIRTUAL_KEY in .env or CLAUDE_SETUP_TOKEN (env or ../opencode-pdlc/.env).")
    claude = shutil.which("claude")
    if not claude:
        sys.exit("Claude Code (claude) is not on PATH.")

    # Step 1: Claude Code is the client. It carries the subscription token; LiteLLM's own key goes in a header.
    child_env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    child_env.update(
        CLAUDE_CODE_OAUTH_TOKEN=token,
        ANTHROPIC_BASE_URL=PROXY,
        ANTHROPIC_CUSTOM_HEADERS=f"x-litellm-api-key: Bearer {key}",
    )
    section("1. Client: Claude Code")
    print(f"ANTHROPIC_BASE_URL = {PROXY}   (Claude Code calls LiteLLM instead of api.anthropic.com)")
    print(f"Authorization      = Bearer sk-ant-oat01-...   (subscription token, sent by Claude Code)")
    print(f"x-litellm-api-key  = Bearer {key[:6]}...   (LiteLLM virtual key)")
    print(f"model = {args.model}, prompt = {args.prompt!r}")

    started = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=2)
    t0 = time.time()
    run = subprocess.run(
        [claude, "-p", args.prompt, "--model", args.model, "--output-format", "json"],
        env=child_env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300,
    )
    elapsed = time.time() - t0
    time.sleep(3)  # let LiteLLM flush its logs and spend rows

    logs = subprocess.run(
        ["docker", "compose", "logs", "litellm", "--no-log-prefix", "--since", started.strftime("%Y-%m-%dT%H:%M:%SZ")],
        cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout.splitlines()

    # Step 2: what LiteLLM received
    section("2. LiteLLM receives the request")
    incoming = [l for l in logs if "Request Headers:" in l]
    for l in incoming:
        ua = re.search(r"'user-agent': '([^']*)'", l)
        auth = re.search(r"'authorization': '([^']*)'", l)
        print(f"- from {ua.group(1) if ua else '?'}; authorization logged as {auth.group(1) if auth else '?'}")
    if not incoming:
        print("(no request headers in the log: is LITELLM_LOG=DEBUG?)")

    # Step 3: what LiteLLM sent on to Anthropic (its debug log prints it as a curl command)
    section("3. LiteLLM forwards to Anthropic")
    for i, l in enumerate(logs):
        if "POST Request Sent from LiteLLM" not in l:
            continue
        block = " ".join(logs[i + 1 : i + 6])
        url = re.search(r"https://\S+", block)
        headers = re.findall(r"-H '([^:']+): ([^']*)'", block)
        model = re.search(r"'model': '([^']+)'", block)
        print(f"- POST {url.group(0) if url else '?'}   model={model.group(1) if model else '?'}")
        for name, value in headers:
            if name.lower() == "anthropic-beta":
                value = short(value, 120)
            print(f"    {name}: {value}")

    # Step 4: what came back to the client
    section("4. Response")
    for l in logs:
        m = re.search(r'"POST (/v1/messages\S*) HTTP/1.1" (\d+)', l)
        if m:
            print(f"- LiteLLM -> Claude Code: POST {m.group(1)} -> HTTP {m.group(2)}")
    try:
        out = json.loads(run.stdout)
        print(f"- answer: {out.get('result')!r}   error: {out.get('is_error')}   models: {list(out.get('modelUsage', {}))}")
    except json.JSONDecodeError:
        print(f"- Claude Code exit {run.returncode}: {short(run.stdout + run.stderr)}")
    print(f"- took {elapsed:.1f}s")

    # Step 5: what LiteLLM recorded (Postgres)
    section("5. LiteLLM spend log (Postgres)")
    if master:
        try:
            r = requests.get(f"{PROXY}/spend/logs", headers={"Authorization": f"Bearer {master}"}, timeout=10)
            rows = r.json() if isinstance(r.json(), list) else r.json().get("data", [])
            rows = [x for x in rows if (x.get("startTime") or "") >= started.strftime("%Y-%m-%dT%H:%M:%S")]
            for x in rows:
                print(f"- {x.get('model')}  status={x.get('status')}  prompt={x.get('prompt_tokens')}  "
                      f"completion={x.get('completion_tokens')}  total={x.get('total_tokens')}")
            if not rows:
                print("(no rows yet: spend logs are written in batches, check the UI in a minute)")
        except Exception as e:  # noqa: BLE001
            print(f"(could not read spend logs: {e})")
    return 0 if run.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
