"""Rewrite an OTLP/JSON export so that summing every span counts each call once."""
from __future__ import annotations

import json

from .audit import COUNTED, audit
from .otlp import _docs, parse_spans
from .usage import BUCKETS

PREFIX = "spantally.excluded."


def _number(encoded: str):
    v = json.loads(encoded) or {}
    raw = v.get("intValue", v.get("doubleValue", v.get("stringValue")))
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return raw


def fix_text(text: str, *, drop_duplicates: bool = False) -> tuple[str, dict]:
    """Return the rewritten export and a summary of what changed.

    On spans whose usage repeats other spans, every usage attribute is renamed
    to ``spantally.excluded.<name>`` and ``spantally.status`` records why. The
    values stay in the trace for anyone who wants the subtotal, but they no
    longer match ``gen_ai.usage.*`` queries. With ``drop_duplicates``, extra
    names that repeat the same value (``gen_ai.usage.prompt_tokens`` next to
    ``gen_ai.usage.input_tokens``) are removed from every span.
    """
    spans = parse_spans(text)
    result = audit(spans)
    excluded = {k: v for k, v in result.status.items() if v != COUNTED}
    usage_names = {n for names in BUCKETS.values() for n, _ in names}
    renamed = dropped = 0
    docs = list(_docs(text))
    for doc in docs:
        for rs in doc.get("resourceSpans", []):
            for ss in rs.get("scopeSpans", []):
                for s in ss.get("spans", []):
                    key = (s.get("traceId", ""), s.get("spanId", ""))
                    attrs = s.get("attributes", [])
                    if key in excluded:
                        for a in attrs:
                            if a["key"] in usage_names:
                                a["key"] = PREFIX + a["key"]
                                renamed += 1
                        attrs.append({"key": "spantally.status",
                                      "value": {"stringValue": excluded[key]}})
                    elif drop_duplicates:
                        values = {a["key"]: json.dumps(a.get("value")) for a in attrs}
                        drop = set()
                        for names in BUCKETS.values():
                            here = [n for n, _ in names if n in values]
                            if len(here) > 1 and len({_number(values[n]) for n in here}) == 1:
                                drop.update(here[1:])        # same value under a second name
                        before = len(attrs)
                        attrs[:] = [a for a in attrs if a["key"] not in drop]
                        dropped += before - len(attrs)
                    s["attributes"] = attrs
    out = "\n".join(json.dumps(d, separators=(",", ":")) for d in docs) + "\n"
    return out, {"spans_excluded": len(excluded), "attributes_renamed": renamed,
                 "attributes_dropped": dropped}
