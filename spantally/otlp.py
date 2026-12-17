"""Load OTLP/JSON trace exports into flat span records."""
from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_id: str
    name: str
    start: int
    end: int
    attrs: dict
    service: str = ""
    scope: str = ""
    children: list["Span"] = field(default_factory=list, repr=False)

    @property
    def key(self) -> tuple[str, str]:
        return (self.trace_id, self.span_id)


def any_value(v: dict):
    """Decode an OTLP AnyValue into a Python value."""
    if not isinstance(v, dict):
        return v
    if "stringValue" in v:
        return v["stringValue"]
    if "intValue" in v:
        return int(v["intValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "boolValue" in v:
        return bool(v["boolValue"])
    if "arrayValue" in v:
        return [any_value(x) for x in v["arrayValue"].get("values", [])]
    if "kvlistValue" in v:
        return {x["key"]: any_value(x.get("value", {})) for x in v["kvlistValue"].get("values", [])}
    return None


def _attrs(items) -> dict:
    if isinstance(items, dict):                 # already a plain mapping
        return dict(items)
    return {a["key"]: any_value(a.get("value", {})) for a in items or []}


def _docs(text: str):
    text = text.strip()
    if not text:
        return
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        for line in text.splitlines():           # collector file exporter: one document per line
            line = line.strip()
            if line:
                yield json.loads(line)
        return
    if isinstance(doc, list):
        yield from doc
    else:
        yield doc


def parse_spans(text: str) -> list[Span]:
    spans: list[Span] = []
    for doc in _docs(text):
        for rs in doc.get("resourceSpans", doc.get("resource_spans", [])):
            res = _attrs(rs.get("resource", {}).get("attributes", []))
            service = str(res.get("service.name", ""))
            for ss in rs.get("scopeSpans", rs.get("scope_spans", [])):
                scope = ss.get("scope", {}).get("name", "")
                for s in ss.get("spans", []):
                    spans.append(Span(
                        trace_id=s.get("traceId", s.get("trace_id", "")),
                        span_id=s.get("spanId", s.get("span_id", "")),
                        parent_id=s.get("parentSpanId", s.get("parent_span_id", "")) or "",
                        name=s.get("name", ""),
                        start=int(s.get("startTimeUnixNano", s.get("start_time_unix_nano", 0)) or 0),
                        end=int(s.get("endTimeUnixNano", s.get("end_time_unix_nano", 0)) or 0),
                        attrs=_attrs(s.get("attributes", [])),
                        service=service, scope=scope))
    return spans


def read_text(path: str) -> str:
    raw = open(path, "rb").read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8")


def load(paths: list[str]) -> list[Span]:
    spans: list[Span] = []
    for p in paths:
        spans.extend(parse_spans(read_text(p)))
    return spans


def link(spans: list[Span]) -> list[Span]:
    """Attach children; return root spans (no parent or parent not exported)."""
    index = {s.key: s for s in spans}
    for s in spans:
        s.children = []
    roots = []
    for s in spans:
        parent = index.get((s.trace_id, s.parent_id)) if s.parent_id else None
        if parent is None:
            roots.append(s)
        else:
            parent.children.append(s)
    for s in spans:
        s.children.sort(key=lambda c: (c.start, c.span_id))
    roots.sort(key=lambda r: (r.start, r.span_id))
    return roots
