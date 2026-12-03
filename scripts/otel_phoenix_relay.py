#!/usr/bin/env python3
"""OTLP/HTTP protobuf relay on :4318 that enriches both agents' spans with
OpenInference attributes and routes them to Arize Phoenix (:6006/v1/traces).
"""
from __future__ import annotations

import gzip
import os
import re
import secrets
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
from dotenv import load_dotenv
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.trace.v1.trace_pb2 import Span

_HANDOFF_RE = re.compile(r"\[handoff:([A-Za-z0-9_.:-]+)\]")
_SLACK_MENTION_RE = re.compile(r"<@[A-Z0-9]+>")
_DROP_SPAN_PREFIXES = tuple(
    p.strip()
    for p in os.getenv(
        "OTEL_RELAY_DROP_PREFIXES",
        "openclaw.diagnostic.phase,openclaw.gateway.rpc.",
    ).split(",")
    if p.strip()
)
_THREAD_LOCAL = threading.local()


def _http_client() -> httpx.Client:
    client = getattr(_THREAD_LOCAL, "client", None)
    if client is None:
        client = httpx.Client(timeout=10.0, trust_env=False)
        _THREAD_LOCAL.client = client
    return client


def _kv_str(key: str, value: str) -> KeyValue:
    return KeyValue(key=key, value=AnyValue(string_value=value))


def _kv_int(key: str, value: int) -> KeyValue:
    return KeyValue(key=key, value=AnyValue(int_value=value))


def _attr_map(attrs) -> dict[str, KeyValue]:
    return {kv.key: kv for kv in attrs}


def _str_val(kv: KeyValue | None) -> str:
    if kv is None:
        return ""
    which = kv.value.WhichOneof("value")
    if which == "string_value":
        return kv.value.string_value
    if which == "int_value":
        return str(kv.value.int_value)
    return ""


def _int_val(kv: KeyValue | None) -> int | None:
    if kv is None:
        return None
    which = kv.value.WhichOneof("value")
    if which == "int_value":
        return kv.value.int_value
    if which == "double_value":
        return int(kv.value.double_value)
    return None


def _upsert_str(attrs, existing: dict[str, KeyValue], key: str, value: str) -> None:
    if not value:
        return
    if key in existing:
        if not _str_val(existing[key]):
            existing[key].value.string_value = value
        return
    kv = _kv_str(key, value)
    attrs.append(kv)
    existing[key] = kv


def _upsert_int(attrs, existing: dict[str, KeyValue], key: str, value: int | None) -> None:
    if value is None:
        return
    if key in existing:
        return
    kv = _kv_int(key, value)
    attrs.append(kv)
    existing[key] = kv


def _make_handoff_send(parent: Span, handoff_id: str, message: str) -> Span:
    """Add a visible OpenClaw delegation event under the span that emitted it."""
    attrs = [
        _kv_str("openinference.span.kind", "CHAIN"),
        _kv_str("handoff.id", handoff_id),
        _kv_str("handoff.source", "openclaw"),
        _kv_str("handoff.target", "hermes"),
        _kv_str("input.value", message),
        _kv_str("input.mime_type", "text/plain"),
    ]
    return Span(
        trace_id=parent.trace_id,
        span_id=secrets.token_bytes(8),
        parent_span_id=parent.span_id,
        name="handoff.send",
        kind=Span.SPAN_KIND_INTERNAL,
        start_time_unix_nano=parent.start_time_unix_nano,
        end_time_unix_nano=parent.end_time_unix_nano,
        attributes=attrs,
    )


def _enrich_request(raw_body: bytes, project_name: str) -> tuple[bytes, int, list[str]]:
    req = ExportTraceServiceRequest()
    req.ParseFromString(raw_body)
    span_count = 0
    span_names: list[str] = []
    emitted_handoffs: set[str] = set()

    for rs in req.resource_spans:
        r_map = _attr_map(rs.resource.attributes)
        _upsert_str(rs.resource.attributes, r_map, "openinference.project.name", project_name)
        _upsert_str(rs.resource.attributes, r_map, "agent.framework", "openclaw")

        kept_ss = []
        for ss in rs.scope_spans:
            kept_spans = [
                span
                for span in ss.spans
                if not _DROP_SPAN_PREFIXES or not (span.name or "").startswith(_DROP_SPAN_PREFIXES)
            ]
            if not kept_spans:
                continue
            if len(kept_spans) != len(ss.spans):
                del ss.spans[:]
                ss.spans.extend(kept_spans)
            handoff_spans: list[Span] = []
            for span in ss.spans:
                span_count += 1
                amap = _attr_map(span.attributes)
                op_name = _str_val(amap.get("gen_ai.operation.name"))
                sname = span.name or ""
                if len(span_names) < 8:
                    span_names.append(sname)

                # Assign OpenInference span kind
                if "openinference.span.kind" not in amap:
                    if op_name == "execute_tool" or "tool" in sname.lower():
                        kind = "TOOL"
                    elif op_name in {"chat", "text_completion", "generate_content"} or "llm" in sname.lower() or "model" in sname.lower():
                        kind = "LLM"
                    elif "session" in sname.lower() or "harness" in sname.lower() or "agent" in sname.lower() or "run" in sname.lower():
                        kind = "AGENT"
                    else:
                        kind = "CHAIN"
                    _upsert_str(span.attributes, amap, "openinference.span.kind", kind)

                # Normalize model & token usage
                model = _str_val(amap.get("gen_ai.request.model")) or _str_val(amap.get("openclaw.model"))
                if model:
                    _upsert_str(span.attributes, amap, "llm.model_name", model)
                provider = (
                    _str_val(amap.get("gen_ai.provider.name"))
                    or _str_val(amap.get("gen_ai.system"))
                    or _str_val(amap.get("openclaw.provider"))
                )
                if provider:
                    _upsert_str(span.attributes, amap, "llm.provider", provider)

                in_tok = _int_val(amap.get("gen_ai.usage.input_tokens"))
                out_tok = _int_val(amap.get("gen_ai.usage.output_tokens"))
                _upsert_int(span.attributes, amap, "llm.token_count.prompt", in_tok)
                _upsert_int(span.attributes, amap, "llm.token_count.completion", out_tok)
                if in_tok is not None and out_tok is not None:
                    _upsert_int(span.attributes, amap, "llm.token_count.total", in_tok + out_tok)

                # Normalize tool input/output
                tool_name = _str_val(amap.get("gen_ai.tool.name")) or _str_val(amap.get("openclaw.toolName"))
                if tool_name:
                    _upsert_str(span.attributes, amap, "tool.name", tool_name)

                t_in = _str_val(amap.get("gen_ai.tool.call.arguments")) or _str_val(amap.get("openclaw.content.tool_input"))
                if t_in:
                    _upsert_str(span.attributes, amap, "tool.parameters", t_in)
                    _upsert_str(span.attributes, amap, "input.value", t_in)
                t_out = _str_val(amap.get("gen_ai.tool.call.result")) or _str_val(amap.get("openclaw.content.tool_output"))
                if t_out:
                    _upsert_str(span.attributes, amap, "output.value", t_out)

                # Fallback input/output from OpenClaw model content fields
                if "input.value" not in amap:
                    in_msg = _str_val(amap.get("gen_ai.input.messages")) or _str_val(amap.get("openclaw.content.input_messages"))
                    if in_msg:
                        _upsert_str(span.attributes, amap, "input.value", in_msg)
                if "output.value" not in amap:
                    out_msg = _str_val(amap.get("gen_ai.output.messages")) or _str_val(amap.get("openclaw.content.output_messages"))
                    if out_msg:
                        _upsert_str(span.attributes, amap, "output.value", out_msg)

                # Session & handoff correlation
                sess = (
                    _str_val(amap.get("openclaw.session.id"))
                    or _str_val(amap.get("gen_ai.conversation.id"))
                    or _str_val(amap.get("openclaw.sessionId"))
                    or _str_val(amap.get("openclaw.sessionKey"))
                )
                if sess:
                    _upsert_str(span.attributes, amap, "session.id", sess)

                input_text = _str_val(amap.get("input.value"))
                output_text = _str_val(amap.get("output.value"))
                for text_src in (input_text, output_text):
                    if text_src:
                        m = _HANDOFF_RE.search(text_src)
                        if m:
                            _upsert_str(span.attributes, amap, "handoff.id", m.group(1))
                            break
                framework = _str_val(r_map.get("agent.framework"))
                output_handoff = _HANDOFF_RE.search(output_text)
                if framework == "openclaw" and output_handoff and _SLACK_MENTION_RE.search(output_text):
                    handoff_id = output_handoff.group(1)
                    if handoff_id not in emitted_handoffs:
                        handoff_spans.append(_make_handoff_send(span, handoff_id, output_text))
                        emitted_handoffs.add(handoff_id)
            if handoff_spans:
                ss.spans.extend(handoff_spans)
                span_count += len(handoff_spans)
                for handoff_span in handoff_spans:
                    if len(span_names) < 8:
                        span_names.append(handoff_span.name)
            kept_ss.append(ss)

        if len(kept_ss) != len(rs.scope_spans):
            del rs.scope_spans[:]
            rs.scope_spans.extend(kept_ss)

    return req.SerializeToString(), span_count, span_names


def make_handler(phoenix_traces_url: str, project_name: str):
    class OtlpRelayHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

        def _reply(self, code: int, body: bytes = b"", ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._reply(200, b'{"status":"ok"}')
                return
            self._reply(404, b'{"error":"not found"}')

        def _read_body(self) -> bytes:
            te = (self.headers.get("Transfer-Encoding") or "").lower()
            if "chunked" in te:
                chunks: list[bytes] = []
                while True:
                    line = self.rfile.readline(65536)
                    if not line:
                        break
                    size_hex = line.split(b";", 1)[0].strip()
                    if not size_hex:
                        continue
                    chunk_len = int(size_hex, 16)
                    if chunk_len == 0:
                        while True:
                            trailer = self.rfile.readline(65536)
                            if not trailer or trailer in (b"\r\n", b"\n"):
                                break
                        break
                    chunks.append(self.rfile.read(chunk_len))
                    crlf = self.rfile.read(1)
                    if crlf == b"\r":
                        self.rfile.read(1)
                return b"".join(chunks)
            length = int(self.headers.get("Content-Length", "0"))
            return self.rfile.read(length) if length > 0 else b""

        def do_POST(self) -> None:  # noqa: N802
            raw = self._read_body()
            enc = (self.headers.get("Content-Encoding") or "").lower()
            if "gzip" in enc and raw:
                try:
                    raw = gzip.decompress(raw)
                except Exception as exc:
                    print(f"[relay] gzip decompress failed on {self.path}: {exc}", flush=True)

            if self.path.rstrip("/") == "/v1/traces":
                span_count = -1
                span_names: list[str] = []
                try:
                    enriched, span_count, span_names = _enrich_request(raw, project_name)
                except Exception as exc:
                    print(f"[relay] enrich failed ({len(raw)}B): {exc}", flush=True)
                    enriched = raw
                if span_count == 0:
                    ack = ExportTraceServiceResponse().SerializeToString()
                    self._reply(200, ack, "application/x-protobuf")
                    return
                try:
                    resp = _http_client().post(
                        phoenix_traces_url,
                        content=enriched,
                        headers={"Content-Type": "application/x-protobuf"},
                    )
                    print(
                        f"[relay] POST {self.path} in={len(raw)}B spans={span_count} names={span_names} -> phoenix={resp.status_code}",
                        flush=True,
                    )
                    self._reply(
                        resp.status_code,
                        resp.content,
                        resp.headers.get("Content-Type", "application/x-protobuf"),
                    )
                except Exception as exc:
                    print(f"[relay] forward error: {exc}", flush=True)
                    err = f'{{"error":"{exc}"}}'.encode()
                    self._reply(502, err)
                return

            if self.path.rstrip("/") in {"/v1/metrics", "/v1/logs"}:
                print(f"[relay] ack {self.path} ({len(raw)}B)", flush=True)
                ack = ExportTraceServiceResponse().SerializeToString()
                self._reply(200, ack, "application/x-protobuf")
                return

            print(f"[relay] 404 {self.path}", flush=True)
            self._reply(404, b'{"error":"not found"}')

    return OtlpRelayHandler


def main() -> int:
    load_dotenv()
    listen_port = int(os.getenv("OTEL_RELAY_PORT", "4318"))
    phoenix_port = int(os.getenv("PHOENIX_PORT", "6006"))
    project_name = os.getenv("PHOENIX_PROJECT_NAME", "claw-hermes-relay").strip() or "claw-hermes-relay"
    phoenix_traces_url = f"http://127.0.0.1:{phoenix_port}/v1/traces"

    server = ThreadingHTTPServer(("127.0.0.1", listen_port), make_handler(phoenix_traces_url, project_name))

    def _stop(_sig, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print(f"OTLP Phoenix relay listening on http://127.0.0.1:{listen_port} -> {phoenix_traces_url} (project={project_name})", flush=True)
    try:
        server.serve_forever()
    except SystemExit:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
