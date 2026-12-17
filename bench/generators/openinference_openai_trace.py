"""Call the real OpenAI client through a mocked HTTP transport, traced by OpenInference."""
import json, sys
import httpx
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

which = "openinference"
exp = InMemorySpanExporter()
tp = TracerProvider(); tp.add_span_processor(SimpleSpanProcessor(exp)); trace.set_tracer_provider(tp)
from openinference.instrumentation.openai import OpenAIInstrumentor
OpenAIInstrumentor().instrument(tracer_provider=tp)
import openai

calls = {"n": 0}
def handler(request):
    calls["n"] += 1
    n = calls["n"]
    cached = 1024 if n > 1 else 0
    body = {"id": f"chatcmpl-{n}", "object": "chat.completion", "created": 1765000000, "model": "gpt-5-mini",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": f"answer {n}"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1500 + 200 * n, "completion_tokens": 60, "total_tokens": 1560 + 200 * n,
                      "prompt_tokens_details": {"cached_tokens": cached}}}
    return httpx.Response(200, json=body)

client = openai.OpenAI(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
tracer = tp.get_tracer("app")
with tracer.start_as_current_span("handle_request") as root:
    for q in ["a", "b", "c"]:
        client.chat.completions.create(model="gpt-5-mini", messages=[{"role": "user", "content": q}])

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
json.dump({"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": which}}]},
           "scopeSpans": [{"scope": {"name": which}, "spans": spans}]}]}, open(sys.argv[1], "w"), separators=(",", ":"))
for s in spans:
    print(s["name"], {a["key"]: list(a["value"].values())[0] for a in s["attributes"] if "token" in a["key"]})
