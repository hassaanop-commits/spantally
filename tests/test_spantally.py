import json
import os

import pytest

from spantally import audit, parse_spans, read_usage
from spantally.cli import main
from spantally.fix import fix_text
from spantally.otlp import any_value, load

EX = os.path.join(os.path.dirname(__file__), "..", "examples")


def ex(name):
    return os.path.join(EX, name)


def span(sid, parent="", name="chat", start=0, trace="t1", **attrs):
    return {"traceId": trace, "spanId": sid, "parentSpanId": parent, "name": name,
            "startTimeUnixNano": str(start), "endTimeUnixNano": str(start + 1),
            "attributes": [{"key": k.replace("__", "."), "value": _v(v)} for k, v in attrs.items()]}


def _v(v):
    if isinstance(v, int):
        return {"intValue": str(v)}
    return {"stringValue": str(v)}


def doc(*spans, service="svc"):
    return json.dumps({"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
        "scopeSpans": [{"scope": {"name": "x"}, "spans": list(spans)}]}]})


def usage(i, o, **extra):
    d = {"gen_ai.usage.input_tokens": i, "gen_ai.usage.output_tokens": o}
    d.update({k: v for k, v in extra.items()})
    return {k.replace(".", "__"): v for k, v in d.items()}


def kinds(a):
    return {f.kind: f for f in a.findings}


# --- parsing ---------------------------------------------------------------

def test_any_value_variants():
    assert any_value({"intValue": "42"}) == 42
    assert any_value({"doubleValue": 1.5}) == 1.5
    assert any_value({"arrayValue": {"values": [{"stringValue": "a"}]}}) == ["a"]
    assert any_value({"kvlistValue": {"values": [{"key": "k", "value": {"boolValue": True}}]}}) == {"k": True}


def test_parse_jsonl_and_list():
    one = doc(span("a", **usage(10, 1)))
    assert len(parse_spans(one + "\n" + one)) == 2
    assert len(parse_spans("[" + one + "," + one + "]")) == 2


def test_load_gzip(tmp_path):
    import gzip
    p = tmp_path / "t.json.gz"
    p.write_bytes(gzip.compress(doc(span("a", **usage(10, 1))).encode()))
    assert len(load([str(p)])) == 1


# --- usage conventions -------------------------------------------------------

def test_read_usage_prefers_current_names_and_flags_duplicates():
    u = read_usage({"gen_ai.usage.prompt_tokens": 50, "gen_ai.usage.input_tokens": 50,
                    "gen_ai.usage.output_tokens": 5})
    assert u.pair() == (50, 5) and u.keys["input"] == "gen_ai.usage.input_tokens"
    assert u.duplicates == {"input": ["gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens"]}


def test_read_usage_conflict_and_openinference():
    u = read_usage({"gen_ai.usage.prompt_tokens": 40, "gen_ai.usage.input_tokens": 50})
    assert u.conflicts["input"] == {"gen_ai.usage.input_tokens": 50, "gen_ai.usage.prompt_tokens": 40}
    oi = read_usage({"llm.token_count.prompt": "6120", "llm.token_count.completion": "80",
                     "llm.token_count.prompt_details.cache_read": "6000"})
    assert oi.pair() == (6120, 80) and oi.cache_read == 6000 and oi.convention == "cached"


def test_cache_convention_exclusive():
    u = read_usage({"gen_ai.usage.input_tokens": 120, "gen_ai.usage.output_tokens": 80,
                    "gen_ai.usage.cache_read.input_tokens": 6000})
    assert u.convention == "exclusive"


# --- audit -------------------------------------------------------------------

def test_leaf_calls_counted_and_rollup_detected():
    text = doc(span("root", name="invoke_agent", **usage(30, 3)),
               span("c1", "root", start=1, **usage(10, 1)),
               span("c2", "root", start=2, **usage(20, 2)))
    a = audit(parse_spans(text))
    assert (a.naive.input, a.counted.input) == (60, 30)
    assert a.inflation() == (2.0, 2.0)
    assert kinds(a)["rollup"].severity == "error"


def test_wrapper_span_with_same_usage_is_rollup():
    text = doc(span("w", name="chat", **usage(100, 9)),
               span("inner", "w", name="chat", start=1, **usage(100, 9)))
    a = audit(parse_spans(text))
    assert a.counted_calls == 1 and a.counted.input == 100


def test_cumulative_running_total_across_traces():
    spans = []
    total = (0, 0)
    for turn, (i, o) in enumerate([(100, 10), (150, 12), (200, 15)]):
        t = f"trace{turn}"
        total = (total[0] + i, total[1] + o)
        spans.append(span(f"a{turn}", name="invoke_agent", start=turn * 10, trace=t,
                          **usage(*total)))
        spans.append(span(f"c{turn}", f"a{turn}", start=turn * 10 + 1, trace=t, **usage(i, o)))
    a = audit(parse_spans(doc(*spans)))
    assert a.counted.input == 450
    assert a.naive.input == 450 + 100 + 250 + 450
    assert kinds(a)["cumulative_rollup"].count == 2 and kinds(a)["rollup"].count == 1


def test_unexplained_container_not_counted_but_reported():
    text = doc(span("root", name="invoke_agent", **usage(500, 50)),
               span("c1", "root", start=1, **usage(100, 10)))
    a = audit(parse_spans(text))
    assert a.counted.input == 100 and a.unexplained_excess == (400, 40)
    assert kinds(a)["unexplained"].severity == "warning"


def test_missing_usage_and_exclusive_cache_findings():
    text = doc(span("a", **{"gen_ai__operation__name": "chat"}),
               span("b", start=1, **usage(120, 80, **{"gen_ai.usage.cache_read.input_tokens": 6000})))
    a = audit(parse_spans(text))
    k = kinds(a)
    assert "missing_usage" in k and "exclusive_cache" in k
    assert a.cache_exclusive_tokens == 6000


def test_labelled_aggregate_mismatch():
    text = doc(span("root", name="invoke_agent", **{"gen_ai__aggregated_usage__input_tokens": 99,
                                                    "gen_ai__aggregated_usage__output_tokens": 1}),
               span("c", "root", start=1, **usage(10, 1)))
    assert "aggregate_mismatch" in kinds(audit(parse_spans(text)))


def test_orphan_parent_treated_as_root():
    text = doc(span("c", "missing-parent", **usage(10, 1)))
    a = audit(parse_spans(text))
    assert a.counted_calls == 1


# --- real framework traces (examples/) --------------------------------------

def test_strands_default_matches_agent_metrics():
    # Strands reported accumulated_usage inputTokens=4250, cacheRead=1200, outputTokens=275;
    # its span input_tokens include cache reads, so one count of each call is 5,450 / 275.
    a = audit(load([ex("strands_default.json")]))
    assert (a.counted.input, a.counted.output) == (5450, 275)
    assert (a.naive.input, a.naive.output) == (16450, 855)
    assert a.counted_calls == 5
    k = kinds(a)
    assert k["cumulative_rollup"].count == 2 and k["rollup"].count == 1 and "dual_emit" in k


def test_pydantic_ai_labelled_aggregate():
    a = audit(load([ex("pydantic_ai.json")]))
    assert a.inflation() == (1.0, 1.0) and (a.counted.input, a.counted.output) == (236, 50)
    assert kinds(a)["labelled_aggregate"].severity == "info"


@pytest.mark.parametrize("name,inp,out,inside", [
    ("openinference_openai.json", 5700, 180, 2048),
    ("openinference_anthropic.json", 18360, 240, 18000),
])
def test_openinference_cache_inside_input(name, inp, out, inside):
    a = audit(load([ex(name)]))
    assert (a.counted.input, a.counted.output) == (inp, out)
    assert a.cache_inclusive_tokens == inside and a.findings == []


# --- fix -----------------------------------------------------------------------

def test_fix_makes_sum_of_spans_correct():
    text = open(ex("strands_default.json")).read()
    out, summary = fix_text(text, drop_duplicates=True)
    assert summary["spans_excluded"] == 3 and summary["attributes_dropped"] > 0
    a = audit(parse_spans(out))
    assert a.inflation() == (1.0, 1.0) and (a.counted.input, a.counted.output) == (5450, 275)
    assert not any(f.kind == "dual_emit" for f in a.findings)
    statuses = [x["value"]["stringValue"] for line in out.splitlines()
                for rs in json.loads(line)["resourceSpans"] for ss in rs["scopeSpans"]
                for s in ss["spans"] for x in s["attributes"] if x["key"] == "spantally.status"]
    assert sorted(statuses) == ["cumulative_rollup", "cumulative_rollup", "rollup"]


def test_fix_keeps_conflicting_names():
    text = doc(span("a", **{"gen_ai__usage__input_tokens": 50, "gen_ai__usage__prompt_tokens": 40,
                            "gen_ai__usage__output_tokens": 1}))
    out, summary = fix_text(text, drop_duplicates=True)
    assert summary["attributes_dropped"] == 0 and "prompt_tokens" in out


# --- cli -------------------------------------------------------------------------

def test_cli_audit_text_json_strict(capsys):
    assert main(["audit", ex("strands_default.json")]) == 0
    text = capsys.readouterr().out
    assert "3.02x" in text and "running total" in text
    assert main(["audit", ex("strands_default.json"), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["deduplicated"]["input"] == 5450 and data["inflation"]["input"] == 3.0183
    assert main(["audit", ex("strands_default.json"), "--strict"]) == 1
    assert main(["audit", ex("pydantic_ai.json"), "--strict"]) == 0


def test_cli_fix(tmp_path, capsys):
    out = tmp_path / "fixed.json"
    assert main(["fix", ex("strands_default.json"), "-o", str(out), "--drop-duplicates"]) == 0
    assert "3 spans excluded" in capsys.readouterr().out
    assert main(["audit", str(out), "--strict"]) == 0
