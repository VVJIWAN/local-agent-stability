#!/usr/bin/env python3
"""Local proxy between OpenCode and mlx-serve that can rename wrong tool-argument names.

mode "off" forwards bytes unchanged and only records which calls would have been fixed;
mode "on" renames them. mlx-serve sends each tool call as one complete chunk, so a
line-by-line rewrite is enough. Anything that does not parse is forwarded as it came.
"""
from __future__ import annotations

import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

ALIASES = ("file_path", "filePath", "filepath", "file")
TARGET = "path"
HOP = {"connection", "transfer-encoding", "keep-alive", "host", "content-length"}


def fixable_tools(request: Dict[str, Any]) -> Dict[str, set]:
    """Tools whose schema has `path`, with the property names each one accepts."""
    out = {}
    for t in request.get("tools") or []:
        f = t.get("function") or {}
        props = set(((f.get("parameters") or {}).get("properties") or {}))
        if TARGET in props:
            out[f.get("name")] = props
    return out


def fix_arguments(tool: str, arguments: str, tools: Dict[str, set]) -> Tuple[str, Optional[str]]:
    """(arguments, alias renamed or None). Only the name changes, never the value."""
    if tool not in tools:
        return arguments, None
    try:
        args = json.loads(arguments)
    except (json.JSONDecodeError, TypeError):
        return arguments, None
    if not isinstance(args, dict) or TARGET in args:
        return arguments, None
    found = [k for k in ALIASES if k in args and k not in tools[tool]]
    if len(found) != 1 or not isinstance(args[found[0]], str):
        return arguments, None
    fixed = {TARGET if k == found[0] else k: v for k, v in args.items()}
    return json.dumps(fixed, ensure_ascii=False, separators=(",", ":")), found[0]


def fix_line(line: bytes, tools: Dict[str, set], mode: str, record) -> bytes:
    if not line.startswith(b"data: ") or b'"tool_calls"' not in line:
        return line
    try:
        chunk = json.loads(line[6:])
        calls = [c for ch in chunk["choices"] for c in (ch.get("delta") or {}).get("tool_calls") or []]
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        record({"event": "unparsed"})
        return line
    changed = False
    for call in calls:
        f = call.get("function") or {}
        new, alias = fix_arguments(f.get("name"), f.get("arguments"), tools)
        fixed = bool(alias) and mode == "on"
        record({"event": "call", "id": call.get("id"), "tool": f.get("name"), "alias": alias, "fixed": fixed,
                "before": f.get("arguments"), **({"after": new} if fixed else {})})
        if alias and mode == "on":
            f["arguments"], changed = new, True
    if not changed:
        return line
    return b"data: " + json.dumps(chunk, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


class ArgFixer:
    def __init__(self, upstream: str, mode: str, log_path: Path) -> None:
        assert mode in ("off", "on")
        self.mode, self.up = mode, urlparse(upstream)
        self.log = log_path.open("w", encoding="utf-8", buffering=1)
        self.lock, self.rows, self.t0 = threading.Lock(), [], time.monotonic()  # type: ignore[var-annotated]
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_GET(self) -> None:
                outer.forward(self, b"")

            def do_POST(self) -> None:
                outer.forward(self, self.rfile.read(int(self.headers.get("Content-Length") or 0)))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def record(self, row: Dict[str, Any]) -> None:
        with self.lock:
            row = {"at_sec": round(time.monotonic() - self.t0, 2), **row}
            self.rows.append(row)
            if not self.log.closed:
                self.log.write(json.dumps(row, ensure_ascii=False) + "\n")

    def forward(self, h: BaseHTTPRequestHandler, body: bytes) -> None:
        try:
            tools = fixable_tools(json.loads(body)) if body else {}
        except (json.JSONDecodeError, AttributeError):
            tools = {}
        conn = http.client.HTTPConnection(self.up.hostname or "127.0.0.1", self.up.port, timeout=600)
        started = False
        try:
            headers = {k: v for k, v in h.headers.items() if k.lower() not in HOP}
            conn.request(h.command, h.path, body or None, headers)
            r = conn.getresponse()
            h.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in HOP:
                    h.send_header(k, v)
            h.send_header("Connection", "close")
            h.end_headers()
            started, h.close_connection = True, True
            for line in r:
                h.wfile.write(fix_line(line, tools, self.mode, self.record))
                h.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.record({"event": "client_closed"})
        except (OSError, http.client.HTTPException) as exc:
            self.record({"event": "proxy_error", "error": type(exc).__name__})
            if not started:
                h.send_error(502)
        finally:
            conn.close()  # lets the server stop generating when the agent was killed

    def close(self) -> Dict[str, Any]:
        self.server.shutdown()
        self.server.server_close()
        with self.lock:
            self.log.close()
            n = lambda f: sum(1 for r in self.rows if f(r))  # noqa: E731
            aliases: List[str] = [r["alias"] for r in self.rows if r.get("alias")]
            return {"mode": self.mode, "calls": n(lambda r: r["event"] == "call"),
                    "fixable": len(aliases), "fixed": n(lambda r: r.get("fixed")),
                    "aliases": {a: aliases.count(a) for a in sorted(set(aliases))},
                    "unparsed": n(lambda r: r["event"] == "unparsed"),
                    "proxy_errors": n(lambda r: r["event"] == "proxy_error")}
