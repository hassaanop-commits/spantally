"""Call the real Anthropic client through a mocked HTTP transport, traced by OpenInference."""
import json, sys
import httpx2 as httpx  # the installed anthropic SDK requires httpx2 clients
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
exp = InMemorySpanExporter()
tp = TracerProvider(); tp.add_span_processor(SimpleSpanProcessor(exp)); trace.set_tracer_provider(tp)
from openinference.instrumentation.anthropic import AnthropicInstrumentor
AnthropicInstrumentor().instrument(tracer_provider=tp)
import anthropic
calls = {"n": 0}
def handler(request):
    calls["n"] += 1; n = calls["n"]
    body = {"id": f"msg_{n}", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": [{"type": "text", "text": f"answer {n}"}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 120, "output_tokens": 80,
                      "cache_read_input_tokens": 0 if n == 1 else 6000,
                      "cache_creation_input_tokens": 6000 if n == 1 else 0}}
    return httpx.Response(200, json=body)
client = anthropic.Anthropic(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
tracer = tp.get_tracer("app")
with tracer.start_as_current_span("handle_request"):
    for q in "abc":
        client.messages.create(model="claude-sonnet-5-5", max_tokens=200, messages=[{"role": "user", "content": q}])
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
                         if not any(t in k for t in ("input.value", "output.value", "messages", "content"))]}
         for s in exp.get_finished_spans()]
json.dump({"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "openinference-anthropic"}}]},
           "scopeSpans": [{"scope": {"name": "openinference.instrumentation.anthropic"}, "spans": spans}]}]}, open(sys.argv[1], "w"), separators=(",", ":"))
for s in spans:
    print(s["name"], {a["key"]: list(a["value"].values())[0] for a in s["attributes"] if "token" in a["key"]})
