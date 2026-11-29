# 4V.2 placeholder datasets (historical)

Retired in 4V.D. These files are preserved for reproducibility only and are not active benchmarks.

| File | SHA-256 | Defect |
|---|---|---|
| `extraction_dataset.json` | `385de51c371338721d8693c638ce4ad2ed96422c840151b1dc98c8d7d866ad66` | 55/60 cases were templated meta-descriptions (`Synthetic ... memory number N`); labels were not source-grounded psychological disclosures. |
| `consolidation_dataset.json` | `f8c02c470f0011f751a945acae201064c78916d36735a4f032f9cac1d92866e9` | 70 templated claim pairs; rationales were placeholders. |
| `retrieval_dataset.json` | `bea9dee5c83b9a5d518c65f4a2d8482754e49da90d6ea1bd6b8eb7256ae40fd5` | Templated `Synthetic memory N about topic N` records and queries. |
| `longitudinal_verification_dataset.json` | `ba8e832f223ed41626d04574757fe1e4b845846afe541be7bba72e4208f68c3f` | Templated session turns (`Synthetic session N ...`). |
| `onboarding_autobiography.txt` | `2919b0da30ae68bbe96e7ac82e3cde5d89f3d49db071c752c9bea2703a67ecd2` | Filler text (`word0` ... `word2999`), not an autobiography. Retired as the active onboarding benchmark; 4V.D uses `essay.md` under explicit authorization. |

Replacements are the canonical files in `evals/` with dataset version `2`, listed in `evals/datasets_4vd_manifest.json`. All replacement content is synthetic; no personal data.
