# spantally

[![CI](https://github.com/hassaanop-commits/spantally/actions/workflows/ci.yml/badge.svg)](https://github.com/hassaanop-commits/spantally/actions/workflows/ci.yml)

Finds LLM token usage that is counted more than once in OpenTelemetry traces, works out the correct total, and rewrites the export so that summing every span gives that total.

Agent frameworks write token usage on model-call spans, and some also write it on the agent span above them. A backend or SQL query that sums `gen_ai.usage.*` across all spans then counts the same tokens twice, and running totals make it worse with every turn. spantally reads OTLP/JSON exports and decides which spans are real model calls, which ones repeat them, and how cached tokens relate to input. It reports what a sum-every-span dashboard shows next to the deduplicated total.

No dependencies. Python 3.10+.

## The problem

- **Rollup spans.** Strands Agents writes per-call usage on each `chat` span and the agent's accumulated usage on the `invoke_agent` span above them. Backends that sum every span report twice the real cost ([strands-agents/sdk-python#1267](https://github.com/strands-agents/sdk-python/issues/1267)). Braintrust documents the same kind of discrepancy for nested PydanticAI spans ([Braintrust KB](https://braintrust.dev/docs/kb/nested-llm-call-counting-discrepancy)), and Langfuse lists "the same call is recorded twice" as a common cost pitfall ([Langfuse](https://langfuse.com/resources/engineering/llm-cost-management)).
- **Running totals.** In Strands 1.70.0 with default settings, the agent span holds usage accumulated over the agent's whole lifetime, not just the current invocation. Each turn of a conversation therefore re-counts every earlier turn, in a separate trace where no parent/child check can see it. Strands added the `gen_ai_usage_on_model_spans_only` opt-in for this, but the default is unchanged (see `strands/telemetry/tracer.py`).
- **Two names for one number.** The same span often carries `gen_ai.usage.input_tokens` and the deprecated `gen_ai.usage.prompt_tokens` with equal values. A query over both names counts the tokens twice.
- **Cache buckets.** The GenAI semantic conventions say `gen_ai.usage.input_tokens` SHOULD include cached tokens, and that `cache_read` and `cache_creation` SHOULD be included in it ([OpenTelemetry GenAI attribute registry](https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/)). Pricing input and cache as separate buckets therefore bills cached tokens twice. An instrumentation that copies a provider's cache-exclusive input count breaks the spec the other way, and the prompt is under-counted.

## How it works

1. **Parse** OTLP/JSON: a single document, a list, or the collector file exporter's JSONL, plain or gzipped. It reads usage written under the current OTel names, the deprecated names, OpenInference names (`llm.token_count.*`) and the pre-semconv cache names.
2. **Classify** each span bottom-up. A span with usage and no usage below it is a **counted** model call. A span whose usage equals the counted usage below it is a **rollup**. A span equal to the usage below it plus an earlier span of the same name and service is a **running total**. Anything else is **unexplained**: it is reported with its excess and not counted. Usage recorded under `gen_ai.aggregated_usage.*` (PydanticAI) is recognised as a labelled total and checked against the calls below it.
3. **Report** the sum of every span against each call counted once, together with these findings:
   - `rollup`, `cumulative_rollup` and `unexplained` spans
   - `dual_emit`: two names for the same value
   - `name_conflict`: two names with different values
   - `exclusive_cache`: cache tokens larger than input
   - `missing_usage`: a model-call span without usage
4. **Fix** (optional): on spans that repeat other spans, rename the usage attributes to `spantally.excluded.*` and add `spantally.status`. The subtotals stay in the trace but no longer match `gen_ai.usage.*` queries. `--drop-duplicates` also removes second names that repeat the same value.

## Results

All traces were produced by the real frameworks and instrumentations. Strands and PydanticAI ran against scripted or test models, and the OpenAI and Anthropic SDKs ran through mocked HTTP transports, so no API calls were made. The generators are in [`bench/generators/`](bench/generators/) and the runner is `python bench/run_bench.py PYTHON`. The fixtures in `examples/` are these traces, with message content and timing-only attributes removed. Versions used: strands-agents 1.70.0, pydantic-ai-slim 2.82.0, openinference-instrumentation-openai 0.1.81, openinference-instrumentation-anthropic 3.4.3, opentelemetry-sdk 1.46.2.

**Strands Agents, default settings, one conversation of N turns.** Strands' own count is `agent.event_loop_metrics.accumulated_usage`, with cache reads added to input because Strands' span `input_tokens` include them.

| turns | spans | model calls | Strands' own count (in / out) | sum of every span | spantally (each call once) | overcount (input) | after `spantally fix` |
|---:|---:|---:|---|---|---|---:|---:|
| 1 | 6 | 2 | 1,550 / 95 | 3,100 / 190 | 1,550 / 95 ✓ | 2.00x | 1.00x |
| 2 | 12 | 4 | 4,000 / 210 | 9,550 / 515 | 4,000 / 210 ✓ | 2.39x | 1.00x |
| 3 | 15 | 5 | 5,450 / 275 | 16,450 / 855 | 5,450 / 275 ✓ | 3.02x | 1.00x |
| 5 | 27 | 9 | 12,750 / 585 | 45,300 / 2,170 | 12,750 / 585 ✓ | 3.55x | 1.00x |
| 10 | 51 | 17 | 34,550 / 1,445 | 189,850 / 8,305 | 34,550 / 1,445 ✓ | 5.49x | 1.00x |
| 20 | 102 | 34 | 112,750 / 4,335 | 1,000,300 / 40,070 | 112,750 / 4,335 ✓ | 8.87x | 1.00x |

The deduplicated total matches Strands' own counter exactly at every length. The overcount grows with conversation length because every agent span re-counts all earlier turns. The token counts come from the scripted model, so the exact factors depend on that usage pattern. The structure is what Strands emits.

**Across frameworks** (3-turn conversation where applicable):

| source | setting | spans | sum of every span (in / out) | each call once | overcount | findings |
|---|---|---:|---|---|---:|---|
| Strands Agents | default | 15 | 16,450 / 855 | 5,450 / 275 | 3.02x | cumulative_rollup, dual_emit, rollup |
| Strands Agents | `gen_ai_usage_on_model_spans_only` | 15 | 5,450 / 275 | 5,450 / 275 | 1.00x | dual_emit |
| PydanticAI | default | 8 | 236 / 50 | 236 / 50 | 1.00x | labelled_aggregate |
| OpenInference + OpenAI SDK | default | 4 | 5,700 / 180 | 5,700 / 180 | 1.00x | none |
| OpenInference + Anthropic SDK | default | 4 | 18,360 / 240 | 18,360 / 240 | 1.00x | none |

PydanticAI records the agent total under `gen_ai.aggregated_usage.*`, so summing `gen_ai.usage.*` stays correct, and spantally confirms that the label matches the calls below it. Both OpenInference instrumentations report prompt tokens that already include cache reads and writes. In the Anthropic trace, 18,000 of the 18,360 input tokens are cache tokens, which would be billed twice if input and cache were priced as separate buckets.

## Install

```bash
pip install git+https://github.com/hassaanop-commits/spantally
```

## Usage

```console
$ spantally audit examples/strands_default.json
15 spans in 3 traces; 8 carry token usage, 5 counted as model calls

                                   input      output
  sum of every span               16,450         855
  each call counted once           5,450         275
  overcount                        3.02x       3.11x

  cache: 1,200 read, 0 written on counted calls
    1,200 of them are already inside input; pricing input and cache as separate buckets bills them twice

  service                span                         role           spans
  strands-demo           chat                         counted        5
  strands-demo           invoke_agent Strands Agents  rollup         1
  strands-demo           invoke_agent Strands Agents  running total  2

  [error] cumulative_rollup · strands-demo · invoke_agent Strands Agents (2 spans): usage is a running total: calls below it plus an earlier span of the same name; adds 5,550 input tokens already counted in earlier traces
  [error] rollup · strands-demo · invoke_agent Strands Agents (1 span): usage equals the sum of the calls below it; summing every span counts 1,550 input tokens twice
  [warning] dual_emit · strands-demo · chat (5 spans): also written under gen_ai.usage.cache_read_input_tokens, gen_ai.usage.completion_tokens, gen_ai.usage.prompt_tokens; a query that sums both names counts these tokens twice
  [warning] dual_emit · strands-demo · invoke_agent Strands Agents (3 spans): also written under gen_ai.usage.cache_read_input_tokens, gen_ai.usage.cache_write_input_tokens, gen_ai.usage.completion_tokens, gen_ai.usage.prompt_tokens; a query that sums both names counts these tokens twice
```

```console
$ spantally fix examples/strands_default.json -o fixed.json --drop-duplicates
wrote fixed.json: 3 spans excluded, 27 usage attributes renamed, 14 duplicate attributes dropped
```

The rewritten file audits at 1.00x and can be replayed into any backend that sums spans.

Other options:
- `audit --format json` writes the full report.
- `audit --strict` exits with 1 on any error finding or on overcount above `--max-overcount`, so it works as a CI gate on a recorded trace from your agent test suite.

As a library:

```python
from spantally import audit, load

report = audit(load(["traces.json"]))
print(report.counted.input, report.naive.input, report.inflation())
```

## Limits

- **Exact equality.** Rollups and running totals are recognised only when the numbers add up exactly. An agent span that also adds its own overhead tokens is reported as `unexplained`: it is not counted, and its excess is shown separately for you to judge.
- **Running totals are matched by span name and service.** Two different agents with the same span name in one service could in principle produce a false match. Including `gen_ai.agent.name` in span names avoids this.
- **Only exported spans are visible.** A parent that was sampled out, or a call made outside instrumentation, cannot be seen.
- **Token counts only, no prices.** Prices change and differ by contract, so spantally reports token buckets and leaves pricing to you.
- **OTLP/JSON only.** Protobuf exports need converting first, for example with the collector's file exporter in JSON mode.
- **Real-framework results, small scale.** The benchmark uses real framework instrumentation with scripted models. It has not been run against production traffic.

## Development

```bash
pip install -e ".[test]"
pytest -q
python bench/run_bench.py /path/to/python-with-frameworks
```

## References

- OpenTelemetry, [GenAI attribute registry](https://opentelemetry.io/docs/specs/semconv/registry/attributes/gen-ai/): `gen_ai.usage.input_tokens` SHOULD include cached tokens; `prompt_tokens` and `completion_tokens` are deprecated.
- strands-agents/sdk-python, [#1267: token/cost metrics double-counted due to duplicate reporting on parent and child spans](https://github.com/strands-agents/sdk-python/issues/1267).
- Braintrust, [Nested LLM call counting discrepancy](https://braintrust.dev/docs/kb/nested-llm-call-counting-discrepancy).
- Langfuse, [LLM cost management: double-counted costs and overlapping usage buckets](https://langfuse.com/resources/engineering/llm-cost-management).
- Vladimir Orekhov, [When agent trace metrics lie: the span tree double-counting problem](https://dev.to/khan5v/when-agent-trace-metrics-lie-the-span-tree-double-counting-problem-3lhp).

## License

MIT © 2026 Muhammad Hassaan
