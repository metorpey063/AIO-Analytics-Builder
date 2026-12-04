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


STREAM_IDLE = 600   # seconds a gateway stream may stay silent (long thinking) before it counts as dropped


def _eventstream_frames(chunks):
    """Bedrock's binary event stream (application/vnd.amazon.eventstream) as (headers, payload) pairs.
    Frame: total length, headers length, prelude CRC (4 bytes each), headers, payload, message CRC (4)."""
    import struct
    buf = b""
    for chunk in chunks:
        buf += chunk
        while len(buf) >= 12:
            total, hlen = struct.unpack(">II", buf[:8])
            if len(buf) < total:
                break
            frame, buf = buf[:total], buf[total:]
            raw, headers, i = frame[12:12 + hlen], {}, 0
            while i < len(raw):
                name = raw[i + 1:i + 1 + raw[i]].decode()
                i += 1 + raw[i]
                kind = raw[i]
                i += 1
                if kind in (6, 7):   # bytes / string: 2-byte length
                    n = struct.unpack(">H", raw[i:i + 2])[0]
                    value = raw[i + 2:i + 2 + n]
                    headers[name] = value.decode() if kind == 7 else value
                    i += 2 + n
                else:                # fixed-size values: bool, byte, short, int, long, timestamp, uuid
                    i += {0: 0, 1: 0, 2: 1, 3: 2, 4: 4, 5: 8, 8: 8, 9: 16}[kind]
            yield headers, frame[12 + hlen:total - 4]


def _read_gateway_stream(resp):
    """The reply text and stop reason from a gateway stream: each chunk carries one Messages API stream event."""
    import base64
    text, stop = [], None
    for headers, payload in _eventstream_frames(resp.iter_content(65536)):
        if headers.get(":message-type") == "exception":
            kind = headers.get(":exception-type", "error")
            detail = payload.decode(errors="replace")[:500]
            if "throttl" in kind.lower():
                raise _Busy("rate", None, detail)
            if "unavailable" in kind.lower() or "overload" in detail.lower():
                raise _Busy("overloaded", None, detail)
            raise SystemExit(f"Claude call failed mid-reply ({kind}): {detail}")
        event = json.loads(base64.b64decode(json.loads(payload)["bytes"]))
        if event.get("type") == "content_block_delta" and event["delta"].get("type") == "text_delta":
            text.append(event["delta"]["text"])
        elif event.get("type") == "message_delta":
            stop = event["delta"].get("stop_reason") or stop
        elif event.get("type") == "error":
            err = event.get("error") or {}
            if err.get("type") == "overloaded_error":
                raise _Busy("overloaded", None, str(err.get("message", ""))[:500])
            raise SystemExit(f"Claude call failed mid-reply: {str(err)[:500]}")
    return "".join(text), stop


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
        # Streamed (invoke-with-response-stream): a big app revision takes 30+ minutes to write, longer than any
        # timeout on one waiting request, while a stream only has to keep sending.
        import requests
        r = requests.post(f"{cred['base_url']}/model/{gateway_id(model)}/invoke-with-response-stream",
                          headers={**cred["headers"], "x-api-key": cred["token"], "Content-Type": "application/json"},
                          json={"anthropic_version": "bedrock-2023-05-31", "max_tokens": max_tokens,
                                # summarized: thinking streams as it goes (omitted sends nothing until it ends,
                                # which a long think can stretch past STREAM_IDLE); only the text is kept
                                "thinking": {"type": "adaptive", "display": "summarized"},
                                "output_config": {"effort": effort},
                                "system": system, "messages": [{"role": "user", "content": user}]},
                          verify=cred["ca_bundle"], timeout=(30, STREAM_IDLE), stream=True)
        if r.status_code in (429, 503, 529):
            raise _Busy("rate" if r.status_code == 429 else "overloaded", _retry_after(r.headers), r.text[:500])
        if r.status_code != 200:
            raise SystemExit(f"Claude call failed ({r.status_code}): {r.text[:500]}")
        text, stop = _read_gateway_stream(r)
        if stop == "refusal":
            raise SystemExit("Claude declined this request — rephrase the answers and try again.")
        if stop == "max_tokens":
            raise CutOff(max_tokens)
        return text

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
