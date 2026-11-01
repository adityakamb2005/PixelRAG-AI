# Grounding review records

Valid JSON, allowed citation IDs, EOS termination and a model's `grounded` status
are structural checks. They do not establish that a handwritten diagram was read
correctly. The genuine v2 run demonstrates this distinction.

Keep immutable generation output and separate reviewer annotations privately under
`.local/evaluation/colab/vlm/`. Bind each review to SHA-256 of the exact generation
report, original PDF and original source PNG. A crop also requires checking the report's
normalized/pixel bounds, derived input hash and original-page mapping. Review the actual
supplied region, not an imagined full-page view. Do not silently correct model output.

Inspect these criteria separately:

| Criterion | What the reviewer must inspect |
| --- | --- |
| `figure_selection` | The answer uses the requested figure and keeps neighboring figures separate. |
| `node_relationships` | Readable identifiers, root, left/right edges and before/after subtree links agree with the image. |
| `operation_direction` | The named direction and sequence agree with the observed transformation. |
| `claim_support` | Every asserted observation is visible; missing labels, extra subtrees and uncertain arrows are not invented. |
| `evidence_sufficiency` | The supplied image supports the requested explanation; unreadability or absent evidence produces an explicit limitation. |

The record shape is:

```json
{
  "schema_version": 1,
  "generation_report_sha256": "<actual report SHA-256>",
  "pdf_sha256": "<actual original PDF SHA-256>",
  "source_image_sha256": "<actual original PNG SHA-256>",
  "reviewer": {"kind": "assistant"},
  "criteria": {
    "figure_selection": {"verdict": "not_assessed", "observation": "Review pending."},
    "node_relationships": {"verdict": "not_assessed", "observation": "Review pending."},
    "operation_direction": {"verdict": "not_assessed", "observation": "Review pending."},
    "claim_support": {"verdict": "not_assessed", "observation": "Review pending."},
    "evidence_sufficiency": {"verdict": "not_assessed", "observation": "Review pending."}
  }
}
```

This example is a template, not evidence. Replace hashes with actual values and
record image-specific observations privately. Verdicts are `supported`, `contradicted`,
`unreadable`, `not_assessed` or `not_applicable`. An independent human may declare
`reviewer.kind="independent_human"`; software cannot authenticate that identity or
establish independence from this field alone.

`grounding_review.summarize_review(review, generation, report_sha256)` checks the
record's provenance and complete criteria, then combines the explicit reviewer verdicts.
A contradiction means `failed`; missing/unreadable evidence means `incomplete`.
Assistant approval is only `provisional_pass`; human approval is a recorded reviewer
assertion. `semantic_correctness_automatically_verified` always remains false. This
utility does not run a vision model, grade keywords or infer diagram facts from prose.
Its synthetic tests exercise wrong-node, wrong-direction, unsupported-claim,
figure-conflation and missing-evidence reviewer cases; they are not GPU quality results.

Retrospective assistant relevance labels are separate from answer-grounding reviews.
This sprint inspected verified original PNGs and saved provisional labels privately,
with known-rankings/non-blind provenance and human review pending. They must not replace
the original single-labelled-query evaluation or be called independent holdout accuracy.
