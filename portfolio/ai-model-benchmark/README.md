# AI Model Benchmark

A portable n8n demonstration of model selection for support triage. The workflow uses synthetic responses, latency and prices. It makes no provider calls.

## Try the dev editor

Open the local n8n editor at http://127.0.0.1:5689 and select **AI Model Benchmark (Dev)**. Complete the local owner setup if prompted. Run the workflow manually and inspect **Portfolio Decision**.

The local watcher checks this feature branch every 120 seconds. When the workflow JSON changes, it imports the new version into the isolated dev editor. Refresh the editor to see the update. The watcher must be running on the machine hosting the editor. It never activates the workflow or modifies production n8n.

## Start the watcher

With Python 3, Node.js and n8n installed, run

```sh
python dev.py --n8n-cli /path/to/n8n/bin/n8n --state-dir /path/to/isolated-dev-state
```

The default editor port is 5689. Use `--port` to change it. Choose a dedicated state directory. Stop the watcher to stop the editor. The editor listens on loopback only.

## Experiment

Edit **Experiment Configuration** to select synthetic profiles, tasks, repetitions and thresholds. Run **Manual Benchmark** and inspect **Portfolio Decision**. The baseline uses the same tasks and repetitions. The decision considers quality, reliability, latency, estimated cost per pass and regressions.

ChatGPT and Gemini profiles are simulated. Live browser qualification requires separate bounded execution and verified model identity. The demo has no shell or HTTP nodes.

See [the workflow](ai-model-benchmark.json) and [the example recommendation](MODEL-RECOMMENDATION.md).
