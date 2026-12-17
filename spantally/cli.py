"""Command line interface: ``spantally audit | fix``."""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict

from . import __version__
from .audit import COUNTED, Audit, audit
from .fix import fix_text
from .otlp import load, read_text

LABEL = {COUNTED: "counted", "rollup": "rollup", "cumulative_rollup": "running total",
         "unexplained": "unexplained"}


def _x(v: float) -> str:
    return "inf" if v == float("inf") else f"{v:.2f}x"


def format_text(a: Audit) -> str:
    fi, fo = a.inflation()
    lines = [f"{a.spans} spans in {a.traces} trace{'' if a.traces == 1 else 's'}; "
             f"{a.usage_spans} carry token usage, "
             f"{a.counted_calls} counted as model calls", ""]
    lines.append(f"  {'':<26}{'input':>12}{'output':>12}")
    lines.append(f"  {'sum of every span':<26}{a.naive.input:>12,}{a.naive.output:>12,}")
    lines.append(f"  {'each call counted once':<26}{a.counted.input:>12,}{a.counted.output:>12,}")
    lines.append(f"  {'overcount':<26}{_x(fi):>12}{_x(fo):>12}")
    if a.unexplained_excess != (0, 0):
        lines.append(f"  {'unexplained, not counted':<26}{a.unexplained_excess[0]:>12,}"
                     f"{a.unexplained_excess[1]:>12,}")
    if a.counted.cache_read or a.counted.cache_write:
        lines.append("")
        lines.append(f"  cache: {a.counted.cache_read:,} read, {a.counted.cache_write:,} written "
                     f"on counted calls")
        if a.cache_inclusive_tokens:
            lines.append(f"    {a.cache_inclusive_tokens:,} of them are already inside input; "
                         "pricing input and cache as separate buckets bills them twice")
        if a.cache_exclusive_tokens:
            lines.append(f"    {a.cache_exclusive_tokens:,} are outside input; spec-following "
                         "backends will under-count the prompt")
    lines.append("")
    lines.append(f"  {'service':<22} {'span':<28} {'role':<14} spans")
    rows = defaultdict(int)
    for (svc, name, st), n in a.by_name.items():
        rows[(svc, name, LABEL.get(st, st))] += n
    for (svc, name, st), n in sorted(rows.items()):
        lines.append(f"  {svc[:22]:<22} {name[:28]:<28} {st:<14} {n}")
    if a.findings:
        lines.append("")
        for f in a.findings:
            plural = "span" if f.count == 1 else "spans"
            lines.append(f"  [{f.severity}] {f.kind} · {f.service} · {f.span} ({f.count} {plural}): "
                         f"{f.detail}")
    else:
        lines.append("\n  no findings")
    return "\n".join(lines)


def cmd_audit(args) -> int:
    a = audit(load(args.files))
    if args.format == "json":
        print(json.dumps(a.to_dict(), indent=2))
    else:
        print(format_text(a))
    if args.strict:
        fi, fo = a.inflation()
        if max(fi, fo) > args.max_overcount or any(f.severity == "error" for f in a.findings):
            return 1
    return 0


def cmd_fix(args) -> int:
    text = read_text(args.file)
    out, summary = fix_text(text, drop_duplicates=args.drop_duplicates)
    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write(out)
    print(f"wrote {args.output}: {summary['spans_excluded']} spans excluded, "
          f"{summary['attributes_renamed']} usage attributes renamed, "
          f"{summary['attributes_dropped']} duplicate attributes dropped")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="spantally", description=(
        "Find LLM token usage that is counted more than once in OpenTelemetry traces."))
    p.add_argument("--version", action="version", version=f"spantally {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit", help="report double counting in OTLP/JSON exports")
    a.add_argument("files", nargs="+", help="OTLP/JSON files (single document, list or JSONL; .gz ok)")
    a.add_argument("--format", choices=["text", "json"], default="text")
    a.add_argument("--strict", action="store_true",
                   help="exit 1 on any error finding or overcount above --max-overcount")
    a.add_argument("--max-overcount", type=float, default=1.0)
    a.set_defaults(func=cmd_audit)
    f = sub.add_parser("fix", help="rename usage on rollup spans so summing spans counts once")
    f.add_argument("file")
    f.add_argument("-o", "--output", required=True)
    f.add_argument("--drop-duplicates", action="store_true",
                   help="also remove second names that repeat the same value")
    f.set_defaults(func=cmd_fix)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
