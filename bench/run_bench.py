"""Benchmark: audit real framework traces against each framework's own usage counter.

Generates traces with the scripts in bench/generators/ (needs strands-agents,
pydantic-ai-slim, openinference-instrumentation-openai/-anthropic, openai,
anthropic, opentelemetry-sdk) using scripted models or mocked HTTP transports,
so no API calls are made. Writes bench/results.md.

Usage: python bench/run_bench.py PYTHON_WITH_FRAMEWORKS
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from spantally import audit, load  # noqa: E402
from spantally.fix import fix_text  # noqa: E402
from spantally.otlp import parse_spans  # noqa: E402


def gen(py: str, script: str, out: str, *args: str, env: dict | None = None) -> None:
    subprocess.run([py, os.path.join(HERE, "generators", script), out, *args], check=True,
                   capture_output=True, env={**os.environ, **(env or {})}, timeout=300)


def main(py: str) -> None:
    work = tempfile.mkdtemp(prefix="spantally-bench-")
    rows = ["| turns | spans | model calls | Strands' own count (in / out) | sum of every span | "
            "spantally (each call once) | overcount (input) | after `spantally fix` |",
            "|---:|---:|---:|---|---|---|---:|---:|"]
    for turns in (1, 2, 3, 5, 10, 20):
        path = os.path.join(work, f"strands_{turns}.json")
        gen(py, "strands_trace.py", path, str(turns))
        truth = json.load(open(path + ".truth"))
        t_in = truth["inputTokens"] + truth.get("cacheReadInputTokens", 0) + truth.get("cacheWriteInputTokens", 0)
        a = audit(load([path]))
        fixed = audit(parse_spans(fix_text(open(path).read())[0]))
        ok = "✓" if (a.counted.input, a.counted.output) == (t_in, truth["outputTokens"]) else "✗"
        rows.append(f"| {turns} | {a.spans} | {a.counted_calls} | {t_in:,} / {truth['outputTokens']:,} | "
                    f"{a.naive.input:,} / {a.naive.output:,} | {a.counted.input:,} / {a.counted.output:,} {ok} | "
                    f"{a.inflation()[0]:.2f}x | {fixed.inflation()[0]:.2f}x |")
    table2 = ["| source | setting | spans | sum of every span (in / out) | each call once | overcount | "
              "findings |", "|---|---|---:|---|---|---:|---|"]
    cases = [("Strands Agents", "default", "strands_trace.py", ["3"], None),
             ("Strands Agents", "`gen_ai_usage_on_model_spans_only`", "strands_trace.py", ["3"],
              {"OTEL_SEMCONV_STABILITY_OPT_IN": "gen_ai_usage_on_model_spans_only"}),
             ("PydanticAI", "default", "pydantic_trace.py", [], None),
             ("OpenInference + OpenAI SDK", "default", "openinference_openai_trace.py", [], None),
             ("OpenInference + Anthropic SDK", "default", "openinference_anthropic_trace.py", [], None)]
    for i, (src, setting, script, args, env) in enumerate(cases):
        path = os.path.join(work, f"case{i}.json")
        gen(py, script, path, *args, env=env)
        a = audit(load([path]))
        fi = a.inflation()[0]
        kinds = ", ".join(sorted({f.kind for f in a.findings})) or "none"
        table2.append(f"| {src} | {setting} | {a.spans} | {a.naive.input:,} / {a.naive.output:,} | "
                      f"{a.counted.input:,} / {a.counted.output:,} | {fi:.2f}x | {kinds} |")
    text = "\n".join(rows) + "\n\n" + "\n".join(table2) + "\n"
    print(text)
    open(os.path.join(HERE, "results.md"), "w").write(text)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else sys.executable)
