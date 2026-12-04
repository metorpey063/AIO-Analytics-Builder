"""revintel/llm.py's reader for the Salesforce gateway's Bedrock event stream (no AWS library needed)."""
import base64
import json
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from revintel import llm  # noqa: E402


def frame(headers, payload):
    raw = b""
    for k, v in headers.items():
        raw += bytes([len(k)]) + k.encode() + b"\x07" + struct.pack(">H", len(v)) + v.encode()
    total = 12 + len(raw) + len(payload) + 4
    return struct.pack(">II", total, len(raw)) + b"\0" * 4 + raw + payload + b"\0" * 4


def event(e):
    return frame({":event-type": "chunk", ":message-type": "event"},
                 json.dumps({"bytes": base64.b64encode(json.dumps(e).encode()).decode()}).encode())


class Resp:
    def __init__(self, data, size=7):   # odd chunk size: frames arrive split across chunks
        self.data, self.size = data, size

    def iter_content(self, _):
        for i in range(0, len(self.data), self.size):
            yield self.data[i:i + self.size]


class GatewayStream(unittest.TestCase):
    def test_text_and_stop_reason(self):
        data = b"".join(event(e) for e in (
            {"type": "message_start", "message": {}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": ""}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hello, "}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "world"}},
            {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}},
            {"type": "message_stop"}))
        self.assertEqual(llm._read_gateway_stream(Resp(data)), ("Hello, world", "max_tokens"))

    def test_throttling_exception_is_waited_out(self):
        data = frame({":message-type": "exception", ":exception-type": "throttlingException"}, b'{"message":"slow"}')
        with self.assertRaises(llm._Busy):
            llm._read_gateway_stream(Resp(data))

    def test_other_exception_stops(self):
        data = frame({":message-type": "exception", ":exception-type": "validationException"}, b'{"message":"bad"}')
        with self.assertRaises(SystemExit):
            llm._read_gateway_stream(Resp(data))


if __name__ == "__main__":
    unittest.main()
