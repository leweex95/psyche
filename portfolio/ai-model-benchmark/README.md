# AI Model Benchmark

> **Publication pending.** This branch currently contains documentation only. The workflow JSON, verifier and execution evidence remain local pending authorization for public disclosure. The instructions below apply once those files are available.

Choose a model for support triage using the same tasks, explicit quality and reliability thresholds, and estimated cost per passing response. This portable n8n demonstration uses authored synthetic responses and metrics. It makes no provider calls and needs no credentials.

## Run in n8n

1. Use n8n 2.8.4 or a compatible version with the built-in Code, Edit Fields, If and Loop Over Items nodes.
2. Import `ai-model-benchmark.json` into a new workflow. Keep it inactive.
3. Open **Experiment Configuration**. Edit the profiles, probes, repetitions or thresholds in the JSON field. Keep `mode` set to `demo` and `liveAuthorized` false.
4. Execute the workflow manually. Open **Portfolio Decision** for the recommendation, per-profile metrics, baseline comparisons and exclusion reasons.
5. Remove the `balanced` profile and run again to see how the decision changes. The example report and execution evidence cover both configurations.

The fixture catalog contains API profiles `openai:sim-fast`, `openai:sim-accurate` and `deepseek:sim-balanced`, plus `textgenhub.chatgpt:sim-chatgpt`, `textgenhub.chatgpt:sim-chatgpt-pro`, `textgenhub.gemini:sim-gemini` and `textgenhub.gemini:sim-gemini-pro`. Add profiles with unique IDs to compare models from the same provider. ChatGPT fixtures accept `reasoning_effort` values `low`, `medium` and `high`. These settings simulate behavior and do not identify available live models.

## Canvas

The manual trigger leads to configuration and budget validation. The matrix expands each profile, task and repetition. **Loop Over Probes** processes one item at a time. **Browser Provider?** routes browser and API profiles separately. **Candidate Timed Out?** sends simulated timeouts through an error handler. Scoring normalizes outcomes, and the completed loop validates outcome identity before producing the decision.

The three tasks in `support-triage-v1` are defined in **Simulate Candidate & Baseline** with versioned task IDs, prompts and expected answers. Candidate and baseline share the same task and repetition. The exact-match rubric checks instruction following and format. The password task covers one narrow safety instruction. It does not measure general safety.

The decision reports quality among completed responses, reliability across planned probes, simulated latency percentiles, estimated sequential throughput, token counts per outcome and estimated cost per pass. It excludes profiles that miss thresholds, lack cost evidence or regress against the bundled baseline. Among eligible profiles it selects the lowest estimated cost per pass, breaking ties by p95 latency and profile ID. Missing evidence prevents selection.

## Reproduce the evidence

With Python 3 and an installed n8n CLI, run from this directory

```sh
python verify.py --n8n-cli /path/to/n8n/bin/n8n --evidence evidence.json
```

The verifier imports and executes both configurations in temporary n8n storage. It checks routing, loop counts, timeout handling, regression detection and the changed recommendation. It disables diagnostics and makes no live provider calls. The checked-in evidence was produced with n8n 2.8.4. The command replaces the specified evidence file.

## Scope and safeguards

This export is a standalone portfolio demonstration. Its synthetic results cannot establish actual provider quality, cost or safety. Live ChatGPT and Gemini qualification requires authorized TextGenHub execution, verified model identity and an acceptable bounded execution strategy. The demo has no shell, HTTP or credential nodes and rejects live mode. Production integration, historical result migration and provider qualification remain separate work.
