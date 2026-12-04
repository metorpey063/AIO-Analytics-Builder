"""Claude calls for revintel (draft and research). Needs no demo config, so research can run
before an org or folder is chosen.

Credentials come from claude_credentials.py, shared with the web UI: Claude Code's
session or settings first, then keys saved in config.json.
"""

import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _model():
    """The model to use for this task (claude_model.py), shared with the web UI."""
    import sys
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from claude_model import pick
    return pick("revintel")


def credentials():
    """Same credentials as the web UI (claude_credentials.py), in this module's shape."""
    import sys
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from claude_credentials import resolve
    cred = resolve()
    if not cred:
        raise SystemExit("No Claude credentials found. Run inside Claude Code, or connect Claude in "
                         "Setup → AI Configuration.")
    if cred["mode"] == "bedrock_gateway":
        return {"mode": "gateway", "base_url": cred["base_url"], "token": cred["token"], "ca_bundle": cred["ca_bundle"],
                "headers": cred.get("headers") or {}}
    return {"mode": "sdk", "key": cred["api_key"]}


RETRIES = 5          # rate limited / overloaded: try again this many times
MAX_WAIT = 120       # seconds; a longer retry-after (a usage cap, not a per-minute limit) stops instead


class _Busy(Exception):
    """Rate limited or overloaded: worth waiting and trying again. `wait` is the server's retry-after (or None)."""
    def __init__(self, kind, wait, detail):
        super().__init__(detail)
        self.kind, self.wait, self.detail = kind, wait, detail


def _retry_after(headers):
    try:
        return float((headers or {}).get("retry-after"))
    except (TypeError, ValueError):
        return None


def _output_limit(headers):
    """The key's output tokens per minute (anthropic-ratelimit-output-tokens-limit), or None."""
    try:
        return int((headers or {}).get("anthropic-ratelimit-output-tokens-limit"))
    except (TypeError, ValueError):
        return None


class CutOff(SystemExit):
    """Claude's reply hit max_tokens. A SystemExit, so callers that don't retry stop with the message."""
    def __init__(self, max_tokens):
        super().__init__(f"Claude's reply was cut off ({max_tokens:,} max tokens) — simplify the request and try again.")
        self.max_tokens = max_tokens


def call(system, user, effort="high", max_tokens=64000, model=None):
    """One Claude call; returns the response text. `model` overrides the task default (e.g. the faster chat model).
    A rate limit or overload is waited out (the server's retry-after, else 15 s, 30 s, 60 s…) up to RETRIES
    times; a retry-after longer than MAX_WAIT is a usage cap, so it stops with the API's own reason."""
    import time
    for attempt in range(1, RETRIES + 2):
        try:
            return _call_once(system, user, effort, max_tokens, model)
        except _Busy as b:
            what = "rate limit" if b.kind == "rate" else "busy (overloaded)"
            if b.wait and b.wait > MAX_WAIT:
                raise SystemExit(f"Claude {what}: the limit resets in about {round(b.wait / 60)} min, too long to wait "
                                 f"here. Try again then. ({b.detail[:300]})")
            if attempt > RETRIES:
                raise SystemExit(f"Claude {what} after {RETRIES} retries. Wait a few minutes and try again. "
                                 f"({b.detail[:300]})")
            wait = b.wait if b.wait else min(15 * 2 ** (attempt - 1), MAX_WAIT)
            print(f"  Claude {what} — waiting {int(wait)} s, then trying again ({attempt} of {RETRIES})…", flush=True)
            time.sleep(wait)


def _call_once(system, user, effort, max_tokens, model):
    import sys
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from claude_model import gateway_id
    cred = credentials()
    model = model or _model()
    if cred["mode"] == "gateway":
        # The internal Bedrock gateway speaks Bedrock's /invoke format with an x-api-key header, which the
        # SDK's Bedrock client (SigV4) can't send — same raw call the web UI's chat uses for this gateway.
        import requests
        r = requests.post(f"{cred['base_url']}/model/{gateway_id(model)}/invoke",
                          headers={**cred["headers"], "x-api-key": cred["token"], "Content-Type": "application/json"},
                          json={"anthropic_version": "bedrock-2023-05-31", "max_tokens": max_tokens,
                                "thinking": {"type": "adaptive"}, "output_config": {"effort": effort},
                                "system": system, "messages": [{"role": "user", "content": user}]},
                          verify=cred["ca_bundle"], timeout=1800)   # not streamed: a 96K reply takes a while
        if r.status_code in (429, 503, 529):
            raise _Busy("rate" if r.status_code == 429 else "overloaded", _retry_after(r.headers), r.text[:500])
        if r.status_code != 200:
            raise SystemExit(f"Claude call failed ({r.status_code}): {r.text[:500]}")
        body = r.json()
        if body.get("stop_reason") == "refusal":
            raise SystemExit("Claude declined this request — rephrase the answers and try again.")
        if body.get("stop_reason") == "max_tokens":
            raise CutOff(max_tokens)
        return "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")

    import anthropic
    key = cred["key"]
    # max_retries=0: call() does the waiting, with progress lines and the retry-after the server asks for
    client = (anthropic.Anthropic(auth_token=key, max_retries=0) if key.startswith("sk-ant-oat")
              else anthropic.Anthropic(api_key=key, max_retries=0))
    try:
        # server-side refusal fallback: a declined request is retried on a fallback model inside the same call
        with client.beta.messages.stream(model=model, max_tokens=max_tokens, thinking={"type": "adaptive"},
                                         output_config={"effort": effort}, system=system,
                                         messages=[{"role": "user", "content": user}],
                                         betas=["server-side-fallback-2026-07-01"], fallbacks="default") as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise SystemExit("Claude rejected the credentials — check the Anthropic key in Setup.")
    except anthropic.RateLimitError as e:
        headers = getattr(e.response, "headers", None)
        from claude_credentials import is_subscription_token, SUBSCRIPTION_TOKEN_MSG
        if is_subscription_token(key) and not any(h.lower().startswith("anthropic-ratelimit") for h in (headers or {})):
            # A real rate limit carries the key's limits in headers; a refused subscription token doesn't
            raise SystemExit(f"{SUBSCRIPTION_TOKEN_MSG} (Model: {model}.)")
        limit = _output_limit(headers)
        if limit is not None and limit < max_tokens:
            # The API counts max_tokens against the per-minute output limit up front, so this request can
            # never fit and waiting won't help (seen with low-tier keys: 429 "Error" on every retry)
            raise SystemExit(
                f"This Anthropic API key allows {limit:,} output tokens per minute, less than the {max_tokens:,} "
                f"this step asks for, so Claude refuses it every time. Use the Salesforce Claude gateway "
                f"(the Claude Code rollout) in Setup → AI Configuration, or a key with higher limits.")
        raise _Busy("rate", _retry_after(headers), str(e.message))
    except anthropic.APIStatusError as e:
        if e.status_code in (503, 529):
            raise _Busy("overloaded", _retry_after(getattr(e.response, "headers", None)), str(e.message))
        raise SystemExit(f"Claude API error {e.status_code}: {e.message}")
    except anthropic.APIConnectionError:
        raise SystemExit("Couldn't reach the Claude API — check the network.")
    if msg.stop_reason == "refusal":
        raise SystemExit("Claude declined this request — rephrase the answers and try again.")
    if msg.stop_reason == "max_tokens":
        raise CutOff(max_tokens)
    return "".join(b.text for b in msg.content if b.type == "text")


def extract(text, raw_path=None):
    if raw_path:
        os.makedirs(os.path.dirname(raw_path), exist_ok=True)
        open(raw_path, "w").write(text)
    m = re.search(r"```json\s*(\{.*\})\s*```", text, re.S) or re.search(r"(\{.*\})", text, re.S)
    if not m:
        raise ValueError("no JSON object in the reply")
    return m.group(1)


def ask_json(system, user, raw_path=None, effort="high", max_tokens=64000):
    """Call Claude and parse its JSON; on a syntax error, send back the error and the broken JSON once."""
    raw = extract(call(system, user, effort, max_tokens), raw_path)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"  reply wasn't valid JSON ({e.msg} at line {e.lineno}) — asking Claude to correct it…", flush=True)
        snippet = raw[max(0, e.pos - 300): e.pos + 300]
        fix = (f"This JSON failed to parse: {e.msg} at line {e.lineno} column {e.colno}.\n"
               f"Context around the error:\n{snippet}\n\nReturn the complete corrected JSON object, same content, "
               f"inside a ```json fence and nothing else.\n\n```json\n{raw}\n```")
        raw = extract(call("You fix JSON syntax without changing content.", fix, "low", max_tokens), raw_path)
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e2:
            where = f"; raw reply in {raw_path}" if raw_path else ""
            raise SystemExit(f"Claude's reply still isn't valid JSON ({e2.msg} at line {e2.lineno}){where} — try again.")
