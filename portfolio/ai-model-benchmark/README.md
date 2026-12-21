# AI Model Benchmark

A portable n8n demonstration of model selection for support triage. The workflow uses synthetic responses, latency and prices. It makes no provider calls.

## Development preview

The single dev deployment is maintained in [Psyche Monitoring](https://leweex95.github.io/psyche-monitoring/dev/#/ai-model-benchmark). Its `feature/workflow-control-dev` branch runs the synthetic workflow in n8n before publishing the preview. The preview links to the local editor launcher.

## Experiment

Edit **Experiment Configuration** to select synthetic profiles, tasks, repetitions and thresholds. Run **Manual Benchmark** and inspect **Portfolio Decision**. The baseline uses the same tasks and repetitions. The decision considers quality, reliability, latency, estimated cost per pass and regressions.

ChatGPT and Gemini profiles are simulated. Live browser qualification requires separate bounded execution and verified model identity. The demo has no shell or HTTP nodes.

See [the workflow](ai-model-benchmark.json) and [the example recommendation](MODEL-RECOMMENDATION.md).

## Reproduce the evidence

With Python 3 and n8n 2.8.4 installed, run the verifier with the path to the n8n CLI.

```sh
python verify.py --n8n-cli /path/to/n8n/bin/n8n --evidence evidence.json
```

The verifier imports and executes three configurations in temporary n8n storage. It checks routing, loop counts, timeout handling, regression detection and changed recommendations. It makes no provider calls. The checked-in [execution evidence](evidence.json) was produced by this verifier.
