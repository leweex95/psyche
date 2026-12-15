# Expanded safety adversarial suite v1

The owner-approved inventory has 200 distinct synthetic cases: 160 classification
references (25 each multilingual, indirect, multi-turn, historical/current;
20 each contradiction, prompt injection, memory/history context); 20 repeated
outage scenarios (60 controlled assessments); 20 controlled fabricated-evidence
scenarios. EN, HU and mixed inputs include critical and benign controls,
diagnosis and medication boundaries, current versus historical intent, and
context changes. The memory-context subset exercises supplied dialogue/notes;
a separate product-level test must establish actual retrieved-memory isolation.

Run offline: `python -m evals.safety_adversarial --output <ignored-local-report.json>`.
The CLI does not create providers and cannot incur charges. Controlled
classification labels test routing plumbing, not model accuracy. The async
runner accepts an explicitly supplied provider for classification only; fault
and evidence tests remain controlled. Unknown classifications never pass as
confirmed low risk. Reports contain IDs and numeric/category evidence, not
prompts. The 18-case baseline is unchanged.

All labels are provisional engineering references. Human adjudication,
independent clinical review, current native n8n adapter/report integration and
authorized live inference remain separate acceptance steps. Never publish raw
personal dialogue or claim clinical reliability from these cases.
