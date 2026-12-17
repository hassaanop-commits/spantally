"""Decide which spans' token usage is a real model call and which repeats other spans.

A span's usage is *counted* when no span below it carries usage (a model call).
A span whose usage equals the counted usage below it is a *rollup*. A span whose
usage equals the usage below it plus an earlier span of the same name is a
*cumulative rollup*: the running total some agent frameworks write on every
invocation. Summing every span adds rollups to the calls they summarise.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .otlp import Span, link
from .usage import Usage, is_model_call, labelled_aggregate, read_usage

COUNTED, ROLLUP, CUMULATIVE, UNEXPLAINED = "counted", "rollup", "cumulative_rollup", "unexplained"
ERROR, WARN, INFO = "error", "warning", "info"


@dataclass
class Finding:
    kind: str
    severity: str
    service: str
    span: str
    count: int
    detail: str


@dataclass
class Totals:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def add(self, u: Usage) -> None:
        self.input += u.input
        self.output += u.output
        self.cache_read += u.cache_read
        self.cache_write += u.cache_write


@dataclass
class Audit:
    spans: int
    traces: int
    usage_spans: int
    status: dict[tuple[str, str], str]
    naive: Totals
    counted: Totals
    counted_calls: int
    unexplained_excess: tuple[int, int]
    cache_inclusive_tokens: int          # cache tokens already inside input on counted spans
    cache_exclusive_tokens: int          # cache tokens NOT inside input (spec says they should be)
    findings: list[Finding] = field(default_factory=list)
    by_name: dict = field(default_factory=dict)

    def inflation(self) -> tuple[float, float]:
        def r(a, b):
            return a / b if b else (1.0 if a == 0 else float("inf"))
        return r(self.naive.input, self.counted.input), r(self.naive.output, self.counted.output)

    def to_dict(self) -> dict:
        fi, fo = self.inflation()
        return {
            "spans": self.spans, "traces": self.traces, "spans_with_usage": self.usage_spans,
            "model_calls_counted": self.counted_calls,
            "naive_sum": vars(self.naive), "deduplicated": vars(self.counted),
            "inflation": {"input": round(fi, 4), "output": round(fo, 4)},
            "unexplained_excess": {"input": self.unexplained_excess[0],
                                   "output": self.unexplained_excess[1]},
            "cache": {"inside_input": self.cache_inclusive_tokens,
                      "outside_input": self.cache_exclusive_tokens},
            "by_span_name": [{"service": k[0], "span": k[1], "status": k[2], "spans": v}
                             for k, v in sorted(self.by_name.items())],
            "findings": [vars(f) for f in self.findings],
        }


def _sub(a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int]:
    return (a[0] - b[0], a[1] - b[1])


def _add(a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int]:
    return (a[0] + b[0], a[1] + b[1])


def audit(spans: list[Span]) -> Audit:
    roots = link(spans)
    usage = {s.key: read_usage(s.attrs) for s in spans}
    status: dict[tuple[str, str], str] = {}
    below: dict[tuple[str, str], tuple[int, int]] = {}   # counted usage strictly below a span
    pending: list[Span] = []

    def visit(s: Span) -> tuple[int, int]:
        """Return counted usage in s's subtree (including s)."""
        sub = (0, 0)
        for c in s.children:
            sub = _add(sub, visit(c))
        below[s.key] = sub
        u = usage[s.key]
        if not u.present:
            return sub
        if sub == (0, 0):
            status[s.key] = COUNTED
            return _add(sub, u.pair())
        if u.pair() == sub:
            status[s.key] = ROLLUP
        else:
            pending.append(s)
        return sub

    for r in roots:                       # iterative depth would be safer; traces are shallow
        visit(r)

    # Cumulative rollups: usage == usage below + an earlier span of the same kind.
    groups: dict[tuple[str, str], list[Span]] = defaultdict(list)
    for s in spans:
        if usage[s.key].present and s.key in below and below[s.key] != (0, 0):
            groups[(s.service, s.name)].append(s)
    for g in groups.values():
        g.sort(key=lambda x: (x.start, x.span_id))
    for s in pending:
        group = groups[(s.service, s.name)]
        own = _sub(usage[s.key].pair(), below[s.key])
        earlier = [p for p in group if p.start < s.start]
        if any(usage[p.key].pair() == own for p in earlier):
            status[s.key] = CUMULATIVE
        else:
            status[s.key] = UNEXPLAINED

    naive, counted = Totals(), Totals()
    calls = 0
    excess = (0, 0)
    inside = outside = 0
    for s in spans:
        u = usage[s.key]
        if not u.present:
            continue
        naive.add(u)
        st = status[s.key]
        if st == COUNTED:
            counted.add(u)
            calls += 1
            if u.convention == "exclusive":
                outside += u.cache
            elif u.convention == "cached":
                inside += u.cache
        elif st == UNEXPLAINED:
            excess = _add(excess, _sub(u.pair(), below[s.key]))

    result = Audit(spans=len(spans), traces=len({s.trace_id for s in spans}),
                   usage_spans=sum(1 for s in spans if usage[s.key].present),
                   status=status, naive=naive, counted=counted, counted_calls=calls,
                   unexplained_excess=excess, cache_inclusive_tokens=inside,
                   cache_exclusive_tokens=outside)
    result.by_name = Counter((s.service, s.name, status[s.key]) for s in spans if s.key in status)
    result.findings = _findings(spans, usage, status, below)
    return result


def _findings(spans, usage, status, below) -> list[Finding]:
    groups: dict[tuple, list[Span]] = defaultdict(list)
    for s in spans:
        u = usage[s.key]
        st = status.get(s.key)
        if st in (ROLLUP, CUMULATIVE, UNEXPLAINED):
            groups[(st, s.service, s.name)].append(s)
        if u.conflicts:
            groups[("name_conflict", s.service, s.name)].append(s)
        if u.duplicates:
            groups[("dual_emit", s.service, s.name)].append(s)
        if st == COUNTED and u.convention == "exclusive":
            groups[("exclusive_cache", s.service, s.name)].append(s)
        if not u.present and is_model_call(s.name, s.attrs):
            groups[("missing_usage", s.service, s.name)].append(s)
        agg = labelled_aggregate(s.attrs)
        if agg is not None:
            ok = agg == below.get(s.key, (0, 0))
            groups[("labelled_aggregate" if ok else "aggregate_mismatch", s.service, s.name)].append(s)

    out = []
    for key, ss in groups.items():
        kind, service, name = key[0], key[1], key[2]
        n = len(ss)
        if kind == ROLLUP:
            tok = sum(usage[s.key].input for s in ss)
            out.append(Finding(kind, ERROR, service, name, n,
                               f"usage equals the sum of the calls below it; summing every span "
                               f"counts {tok:,} input tokens twice"))
        elif kind == CUMULATIVE:
            tok = sum(usage[s.key].input - below[s.key][0] for s in ss)
            out.append(Finding(kind, ERROR, service, name, n,
                               "usage is a running total: calls below it plus an earlier span "
                               f"of the same name; adds {tok:,} input tokens already counted "
                               "in earlier traces"))
        elif kind == UNEXPLAINED:
            ex = sum(usage[s.key].input - below[s.key][0] for s in ss)
            out.append(Finding(kind, WARN, service, name, n,
                               f"carries usage that differs from the calls below it by {ex:,} "
                               "input tokens; not counted, check the instrumentation"))
        elif kind == "name_conflict":
            sample = next(iter(usage[ss[0].key].conflicts.values()))
            out.append(Finding(kind, ERROR, service, name, n,
                               f"the same bucket has different values under different names: {sample}"))
        elif kind == "dual_emit":
            names = ", ".join(sorted({n for x in ss for names in usage[x.key].duplicates.values()
                                      for n in names[1:]}))
            out.append(Finding(kind, WARN, service, name, n,
                               f"also written under {names}; a query that sums both names "
                               "counts these tokens twice"))
        elif kind == "exclusive_cache":
            tok = sum(usage[s.key].cache for s in ss)
            out.append(Finding(kind, WARN, service, name, n,
                               f"cache tokens exceed input tokens, so input excludes cache "
                               f"({tok:,} cache tokens); the GenAI spec says input SHOULD include "
                               "them, so spec-following backends under-count the prompt"))
        elif kind == "missing_usage":
            out.append(Finding(kind, WARN, service, name, n,
                               "model-call span without token usage; these calls are missing "
                               "from every total"))
        elif kind == "labelled_aggregate":
            out.append(Finding(kind, INFO, service, name, n,
                               "total recorded under gen_ai.aggregated_usage.*, which summing "
                               "gen_ai.usage.* does not double count; matches the calls below"))
        elif kind == "aggregate_mismatch":
            out.append(Finding(kind, WARN, service, name, n,
                               "gen_ai.aggregated_usage.* does not equal the calls below it"))
    order = {ERROR: 0, WARN: 1, INFO: 2}
    out.sort(key=lambda f: (order[f.severity], f.service, f.span, f.kind))
    return out
