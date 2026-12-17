| turns | spans | model calls | Strands' own count (in / out) | sum of every span | spantally (each call once) | overcount (input) | after `spantally fix` |
|---:|---:|---:|---|---|---|---:|---:|
| 1 | 6 | 2 | 1,550 / 95 | 3,100 / 190 | 1,550 / 95 ✓ | 2.00x | 1.00x |
| 2 | 12 | 4 | 4,000 / 210 | 9,550 / 515 | 4,000 / 210 ✓ | 2.39x | 1.00x |
| 3 | 15 | 5 | 5,450 / 275 | 16,450 / 855 | 5,450 / 275 ✓ | 3.02x | 1.00x |
| 5 | 27 | 9 | 12,750 / 585 | 45,300 / 2,170 | 12,750 / 585 ✓ | 3.55x | 1.00x |
| 10 | 51 | 17 | 34,550 / 1,445 | 189,850 / 8,305 | 34,550 / 1,445 ✓ | 5.49x | 1.00x |
| 20 | 102 | 34 | 112,750 / 4,335 | 1,000,300 / 40,070 | 112,750 / 4,335 ✓ | 8.87x | 1.00x |

| source | setting | spans | sum of every span (in / out) | each call once | overcount | findings |
|---|---|---:|---|---|---:|---|
| Strands Agents | default | 15 | 16,450 / 855 | 5,450 / 275 | 3.02x | cumulative_rollup, dual_emit, rollup |
| Strands Agents | `gen_ai_usage_on_model_spans_only` | 15 | 5,450 / 275 | 5,450 / 275 | 1.00x | dual_emit |
| PydanticAI | default | 8 | 236 / 50 | 236 / 50 | 1.00x | labelled_aggregate |
| OpenInference + OpenAI SDK | default | 4 | 5,700 / 180 | 5,700 / 180 | 1.00x | none |
| OpenInference + Anthropic SDK | default | 4 | 18,360 / 240 | 18,360 / 240 | 1.00x | none |
