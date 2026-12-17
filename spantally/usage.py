"""Read token usage from span attributes written in several conventions."""
from __future__ import annotations

from dataclasses import dataclass, field

# For each bucket, the attribute names that carry it, in order of preference.
# The first name is the current OpenTelemetry GenAI name.
BUCKETS: dict[str, list[tuple[str, str]]] = {
    "input": [("gen_ai.usage.input_tokens", "otel"),
              ("gen_ai.usage.prompt_tokens", "otel-deprecated"),
              ("llm.token_count.prompt", "openinference")],
    "output": [("gen_ai.usage.output_tokens", "otel"),
               ("gen_ai.usage.completion_tokens", "otel-deprecated"),
               ("llm.token_count.completion", "openinference")],
    "total": [("gen_ai.usage.total_tokens", "non-standard"),
              ("llm.token_count.total", "openinference"),
              ("llm.usage.total_tokens", "openllmetry")],
    "cache_read": [("gen_ai.usage.cache_read.input_tokens", "otel"),
                   ("gen_ai.usage.cache_read_input_tokens", "pre-semconv"),
                   ("llm.token_count.prompt_details.cache_read", "openinference")],
    "cache_write": [("gen_ai.usage.cache_creation.input_tokens", "otel"),
                    ("gen_ai.usage.cache_write_input_tokens", "pre-semconv"),
                    ("gen_ai.usage.cache_creation_input_tokens", "pre-semconv"),
                    ("llm.token_count.prompt_details.cache_write", "openinference")],
}

# Attributes that say, by their name, that they hold a total of other spans.
LABELLED_AGGREGATE = ("gen_ai.aggregated_usage.input_tokens", "gen_ai.aggregated_usage.output_tokens")

MODEL_OPERATIONS = {"chat", "text_completion", "generate_content", "completion", "embeddings"}


def _num(v) -> int | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    try:
        return int(float(str(v)))
    except ValueError:
        return None


@dataclass
class Usage:
    input: int = 0
    output: int = 0
    total: int | None = None
    cache_read: int = 0
    cache_write: int = 0
    keys: dict[str, str] = field(default_factory=dict)        # bucket -> attribute used
    duplicates: dict[str, list[str]] = field(default_factory=dict)   # equal values under 2+ names
    conflicts: dict[str, dict[str, int]] = field(default_factory=dict)

    @property
    def present(self) -> bool:
        return "input" in self.keys or "output" in self.keys

    def pair(self) -> tuple[int, int]:
        return (self.input, self.output)

    @property
    def cache(self) -> int:
        return self.cache_read + self.cache_write

    @property
    def convention(self) -> str:
        """How cache tokens relate to input on this span.

        'exclusive': cache tokens exceed input, so input cannot contain them.
        'cached': cache tokens are present and fit inside input, as the spec asks.
        'none': no cache tokens reported.
        """
        if self.cache == 0:
            return "none"
        return "exclusive" if self.cache > self.input else "cached"


def read_usage(attrs: dict) -> Usage:
    u = Usage()
    for bucket, names in BUCKETS.items():
        found = [(n, _num(attrs[n])) for n, _ in names if n in attrs and _num(attrs[n]) is not None]
        if not found:
            continue
        name, value = found[0]
        u.keys[bucket] = name
        setattr(u, bucket, value)
        if len(found) > 1:
            values = {n: v for n, v in found}
            if len(set(values.values())) == 1:
                u.duplicates[bucket] = [n for n, _ in found]
            else:
                u.conflicts[bucket] = values
    return u


def labelled_aggregate(attrs: dict) -> tuple[int, int] | None:
    if not any(k in attrs for k in LABELLED_AGGREGATE):
        return None
    return (_num(attrs.get(LABELLED_AGGREGATE[0])) or 0, _num(attrs.get(LABELLED_AGGREGATE[1])) or 0)


def is_model_call(name: str, attrs: dict) -> bool:
    op = str(attrs.get("gen_ai.operation.name", "")).lower()
    if op in MODEL_OPERATIONS:
        return True
    kind = str(attrs.get("openinference.span.kind", "")).upper()
    return kind == "LLM"
