"""Run a real PydanticAI agent (TestModel, no network) and export its OTel spans as OTLP JSON."""
import json, sys
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel
from pydantic_ai.models.instrumented import InstrumentationSettings

exp = InMemorySpanExporter()
tp = TracerProvider(); tp.add_span_processor(SimpleSpanProcessor(exp))
Agent.instrument_all(InstrumentationSettings(tracer_provider=tp))
agent = Agent(TestModel())

@agent.tool_plain
def lookup(city: str) -> str:
    """Look up weather."""
    return f"{city}: sunny"

history = []
total_in = total_out = 0
for q in ["What is the weather in Lahore?", "And tomorrow?", "Thanks."]:
    r = agent.run_sync(q, message_history=history)
    history = r.all_messages()
    total_in += r.usage.input_tokens; total_out += r.usage.output_tokens

def val(v):
    if isinstance(v, bool): return {"boolValue": v}
    if isinstance(v, int): return {"intValue": str(v)}
    if isinstance(v, float): return {"doubleValue": v}
    if isinstance(v, (list, tuple)): return {"arrayValue": {"values": [val(x) for x in v]}}
    return {"stringValue": str(v)}
spans = [{"traceId": format(s.context.trace_id, "032x"), "spanId": format(s.context.span_id, "016x"),
          "parentSpanId": format(s.parent.span_id, "016x") if s.parent else "", "name": s.name,
          "startTimeUnixNano": str(s.start_time), "endTimeUnixNano": str(s.end_time),
          "attributes": [{"key": k, "value": val(v)} for k, v in s.attributes.items()
                         if "messages" not in k and "instructions" not in k and k not in ("final_result", "logfire.json_schema", "tool_arguments", "tool_response", "gen_ai.tool.call.arguments", "gen_ai.tool.call.result", "model_request_parameters")]}
         for s in exp.get_finished_spans()]
json.dump({"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "pydantic-ai-demo"}}]},
           "scopeSpans": [{"scope": {"name": "pydantic-ai"}, "spans": spans}]}]}, open(sys.argv[1], "w"), separators=(",", ":"))
json.dump({"input": total_in, "output": total_out}, open(sys.argv[1] + ".truth", "w"))
print(len(spans), "spans", total_in, total_out)
