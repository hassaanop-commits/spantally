"""Run a real Strands agent against a scripted model (no network) and export its spans as OTLP/JSON.

Usage: python strands_trace.py OUT.json [TURNS]   (writes OUT.json.truth with the agent's own usage)
"""
import json, sys, os
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

exp = InMemorySpanExporter()
tp = TracerProvider(); tp.add_span_processor(SimpleSpanProcessor(exp)); trace.set_tracer_provider(tp)

from strands import Agent, tool
from strands.models.model import Model

class Scripted(Model):
    def __init__(self): self.calls = 0
    def update_config(self, **kw): pass
    def get_config(self): return {"model_id": "scripted-1"}
    def structured_output(self, *a, **k): raise NotImplementedError
    async def stream(self, messages, tool_specs=None, system_prompt=None, **kw):
        self.calls += 1
        n = self.calls
        last = messages[-1]["content"][0]
        use_tool = "text" in last and "weather" in last["text"]
        yield {"messageStart": {"role": "assistant"}}
        if use_tool:
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": f"t{n}", "name": "lookup"}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps({"city": "Lahore"})}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockDelta": {"delta": {"text": f"answer {n}"}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
        inp = 400 + 150 * n; out = 40 + 5 * n; cr = 300 if n > 1 else 0
        u = {"inputTokens": inp, "outputTokens": out, "totalTokens": inp + out + cr}
        if cr: u["cacheReadInputTokens"] = cr
        yield {"metadata": {"usage": u, "metrics": {"latencyMs": 100}}}

@tool
def lookup(city: str) -> str:
    """Look up weather."""
    return f"{city}: sunny"

agent = Agent(model=Scripted(), tools=[lookup], callback_handler=None)
turns = int(sys.argv[2]) if len(sys.argv) > 2 else 3
qs = ["What is the weather in Lahore?", "And tomorrow? weather please", "Thanks, summarise."]
for i in range(turns):
    agent(qs[i % 3])

def val(v):
    if isinstance(v, bool): return {"boolValue": v}
    if isinstance(v, int): return {"intValue": str(v)}
    if isinstance(v, float): return {"doubleValue": v}
    if isinstance(v, (list, tuple)): return {"arrayValue": {"values": [val(x) for x in v]}}
    return {"stringValue": str(v)}
spans = []
for s in exp.get_finished_spans():
    spans.append({"traceId": format(s.context.trace_id, "032x"), "spanId": format(s.context.span_id, "016x"),
                  "parentSpanId": format(s.parent.span_id, "016x") if s.parent else "",
                  "name": s.name, "startTimeUnixNano": str(s.start_time), "endTimeUnixNano": str(s.end_time),
                  "attributes": [{"key": k, "value": val(v)} for k, v in s.attributes.items()
                                 if not k.startswith("gen_ai.input") and not k.startswith("gen_ai.output") and k != "gen_ai.system_instructions"]})
doc = {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "strands-demo"}}]},
       "scopeSpans": [{"scope": {"name": "strands.telemetry.tracer"}, "spans": spans}]}]}
json.dump(doc, open(sys.argv[1], "w"), separators=(",", ":"))
print(len(spans), "spans; model calls", agent.model.calls)
json.dump(dict(agent.event_loop_metrics.accumulated_usage), open(sys.argv[1] + ".truth", "w"))
print("true usage:", agent.event_loop_metrics.accumulated_usage)
