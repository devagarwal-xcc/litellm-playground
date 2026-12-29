"""Ping-pong test: is every Claude call going through the LiteLLM gateway, on the subscription?

For each model, Claude Code sends "ping" through LiteLLM and must answer "pong". The test passes for a model only if
the answer is pong, Claude Code reports that model, and LiteLLM's own spend log has a new successful row for it
(proof that the call went through the gateway). Two gateway checks run first: the proxy is up, and a request
without a LiteLLM key is refused.

Usage:  .venv/Scripts/python ping_pong.py [--models haiku sonnet opus]
"""
import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
PROXY = "http://127.0.0.1:4000"
MODEL_IDS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5"}
PROMPT = "ping. Reply with exactly one word: pong"


def read_env(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def spend_rows(master: str, since: str) -> list[dict]:
    r = requests.get(f"{PROXY}/spend/logs", headers={"Authorization": f"Bearer {master}"}, timeout=15)
    r.raise_for_status()
    data = r.json()
    rows = data if isinstance(data, list) else data.get("data", [])
    return [x for x in rows if (x.get("startTime") or "") >= since]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=list(MODEL_IDS), choices=list(MODEL_IDS))
    args = ap.parse_args()

    env_file = read_env(HERE / ".env")
    key, master = env_file.get("LITELLM_VIRTUAL_KEY"), env_file.get("LITELLM_MASTER_KEY")
    token = os.environ.get("CLAUDE_SETUP_TOKEN") or read_env(HERE.parent / "opencode-pdlc" / ".env").get("CLAUDE_SETUP_TOKEN")
    claude = shutil.which("claude")
    if not (key and master and token and claude):
        sys.exit("Need LITELLM_VIRTUAL_KEY and LITELLM_MASTER_KEY in .env, CLAUDE_SETUP_TOKEN, and claude on PATH.")

    results: list[tuple[str, bool, str]] = []

    # Gateway check 1: the proxy is up
    try:
        alive = requests.get(f"{PROXY}/health/liveliness", timeout=5).ok
    except requests.RequestException:
        alive = False
    results.append(("gateway is up", alive, PROXY))
    if not alive:
        return report(results)

    # Gateway check 2: no LiteLLM key -> refused, so nothing reaches Anthropic without going through the gateway's auth
    r = requests.post(f"{PROXY}/v1/messages", json={"model": "claude-haiku-5-5", "max_tokens": 5,
                      "messages": [{"role": "user", "content": "ping"}]}, timeout=15)
    results.append(("request without LiteLLM key is refused", r.status_code in (400, 401, 403), f"HTTP {r.status_code}"))

    child_env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    child_env.update(CLAUDE_CODE_OAUTH_TOKEN=token, ANTHROPIC_BASE_URL=PROXY,
                     ANTHROPIC_CUSTOM_HEADERS=f"x-litellm-api-key: Bearer {key}")

    for alias in args.models:
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=2)).strftime("%Y-%m-%dT%H:%M:%S")
        t0 = time.time()
        run = subprocess.run([claude, "-p", PROMPT, "--model", alias, "--output-format", "json"], env=child_env,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
        secs = time.time() - t0
        try:
            out = json.loads(run.stdout)
        except json.JSONDecodeError:
            results.append((f"{alias}: ping -> pong", False, f"exit {run.returncode}: {(run.stdout + run.stderr)[:200]}"))
            continue
        answer = (out.get("result") or "").strip()
        used = list(out.get("modelUsage", {}))
        pong = answer.strip(".!").lower() == "pong" and not out.get("is_error")
        results.append((f"{alias}: ping -> pong", pong, f"answer={answer!r} in {secs:.1f}s"))
        results.append((f"{alias}: model is {MODEL_IDS[alias]}", MODEL_IDS[alias] in used, f"used={used}"))

        # Proof of the gateway: LiteLLM logged it. Spend rows are written in batches, so wait for them.
        rows = []
        for _ in range(12):
            rows = [x for x in spend_rows(master, since) if x.get("model", "").endswith(MODEL_IDS[alias])]
            if rows:
                break
            time.sleep(5)
        ok_rows = [x for x in rows if x.get("status") == "success"]
        tokens = sum(int(x.get("total_tokens") or 0) for x in ok_rows)
        results.append((f"{alias}: went through LiteLLM", bool(ok_rows),
                        f"{len(ok_rows)} logged call(s), {tokens} tokens" if ok_rows else "no spend-log row"))

    return report(results)


def report(results: list[tuple[str, bool, str]]) -> int:
    print()
    for name, ok, detail in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:<42} {detail}")
    failed = sum(not ok for _, ok, _ in results)
    print(f"\n  {len(results) - failed}/{len(results)} passed" + ("" if not failed else f", {failed} failed"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
