# Single-reviewer check of draft labels, 2 December 2026

- Review record R1 (pseudonymous), saved on the live demo's Evaluation page in the gold-free browser review; copied here as `R1-review.json`.
- Sample: the page's review pack, 6 whole intent families (24 statements: 6 per language) from bundle `0.2.0-draft`, guide v2; expected answers hidden during review.
- Comparison: `python evaluation/compare_human_review.py evaluation/label-audit/human-2026-12-02/R1-review.json --out evaluation/label-audit/human-2026-12-02` → `comparison.json`.
- Result: 24/24 decisions and 24/24 exact outputs (decision, proposals ignoring titles, codes with the v2.1 synonyms merged); Cohen's kappa on decisions 1.0; exact agreement 95% Wilson interval 0.86–1.00.

## Limits (must be reported with the result)
- One reviewer, the project owner; not independent, no second reviewer, no adjudication.
- The sample was easy: 20 `ready`, 4 `clarify` (unknown instructor); no conflict, unsupported, missing-day or ambiguous-name items.
- Before reviewing, the reviewer was shown invented worked examples by the AI assistant; two resembled sampled families (a Lab 1 closure, an unknown instructor), and at least one rationale follows the example's wording. The check is therefore not blind to example framing.
- 24 of 144 labels; the other 120 remain unreviewed by a person.
