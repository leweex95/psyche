"""Export the credential-free portfolio view of the canonical provider workflow."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "workflows/provider_reliability.json"
DESTINATION = ROOT / "portfolio/provider_reliability_demo.json"

DEMO_CONFIG = {
    "mode": "demo", "liveAuthorized": False, "suite": "support-triage-v1",
    "profiles": [
        {"id": "fast", "provider": "openai", "model": "sim-fast", "thinking": False},
        {"id": "balanced", "provider": "deepseek", "model": "sim-balanced", "thinking": False},
        {"id": "chatgpt", "provider": "textgenhub.chatgpt", "model": "sim-chatgpt", "thinking": False},
        {"id": "gemini", "provider": "textgenhub.gemini", "model": "sim-gemini", "thinking": False},
    ],
    "probes": ["generation", "streaming", "structured"], "repetitions": 3,
    "max_logical_probes": 60, "max_output_tokens": 128, "timeout_seconds": 30,
    "baseline_run_id": None, "minimum_success_rate": 0.95, "minimum_quality": 0.9,
    "max_p95_increase_percent": 20,
}


def export_demo() -> str:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    by_name = {node["name"]: node for node in source["nodes"]}
    names = {
        "Manual Benchmark", "Experiment Configuration", "Validate Budget & Plan",
        "Expand Probe Matrix", "Loop Over Probes", "Browser Provider?", "Browser Route",
        "API Route", "Simulate Candidate & Baseline", "Candidate Timed Out?", "Handle Simulated Timeout", "Score Synthetic Answers",
        "Inspect Probe Outcomes", "Portfolio Decision", "Product Brief", "Experiment Guide",
        "Orchestration Guide", "Decision Guide",
    }
    missing = names - by_name.keys()
    if missing:
        raise ValueError("Missing canonical nodes: " + ", ".join(sorted(missing)))
    nodes = [node for node in source["nodes"] if node["name"] in names]
    if any(node["type"] == "n8n-nodes-base.executeCommand" for node in nodes):
        raise ValueError("Portable demo must not execute shell commands")
    # Expose configuration through n8n's Edit Fields JSON editor.
    config = by_name["Experiment Configuration"]
    config["type"] = "n8n-nodes-base.set"
    config["typeVersion"] = 3.4
    config["parameters"] = {"mode": "raw", "jsonOutput": json.dumps(DEMO_CONFIG, indent=2), "options": {}}
    validator = by_name["Validate Budget & Plan"]["parameters"]
    validator["jsCode"] = "if ($input.first().json.mode !== 'demo') throw Error('portable_demo_only');\n" + validator["jsCode"]
    by_name["Experiment Guide"]["parameters"]["content"] = (
        "## Configure the experiment\nEdit **Experiment Configuration** to select simulated profiles, "
        "tasks, repetitions and thresholds. Run **Manual Benchmark** and inspect **Portfolio Decision**. "
        "The bundled baseline uses identical tasks and repetitions."
    )
    by_name["Orchestration Guide"]["parameters"]["content"] = (
        "## Canvas guide\nThe loop processes one bounded probe at a time. Provider routing selects "
        "the browser or API path. The simulation produces candidate and baseline responses; "
        "the next node scores them. This portable export has no shell or live provider access."
    )

    def edge(*outputs):
        return {"main": [[{"node": name, "type": "main", "index": 0} for name in output]
                         for output in outputs]}

    connections = {
        "Manual Benchmark": edge(["Experiment Configuration"]),
        "Experiment Configuration": edge(["Validate Budget & Plan"]),
        "Validate Budget & Plan": edge(["Expand Probe Matrix"]),
        "Expand Probe Matrix": edge(["Loop Over Probes"]),
        "Loop Over Probes": edge(["Inspect Probe Outcomes"], ["Browser Provider?"]),
        "Browser Provider?": edge(["Browser Route"], ["API Route"]),
        "Browser Route": edge(["Simulate Candidate & Baseline"]),
        "API Route": edge(["Simulate Candidate & Baseline"]),
        "Simulate Candidate & Baseline": edge(["Candidate Timed Out?"]),
        "Candidate Timed Out?": edge(["Handle Simulated Timeout"], ["Score Synthetic Answers"]),
        "Handle Simulated Timeout": edge(["Score Synthetic Answers"]),
        "Score Synthetic Answers": edge(["Loop Over Probes"]),
        "Inspect Probe Outcomes": edge(["Portfolio Decision"]),
    }
    workflow = {"name": "Psyche | Provider Portfolio Demo", "nodes": nodes,
                "connections": connections, "pinData": {}, "active": False,
                "settings": source["settings"]}
    return json.dumps(workflow, ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the checked-in export is stale")
    args = parser.parse_args()
    result = export_demo()
    if args.check:
        if not DESTINATION.is_file() or DESTINATION.read_text(encoding="utf-8") != result:
            raise SystemExit("Portable provider demo is stale; run the exporter")
    else:
        DESTINATION.parent.mkdir(parents=True, exist_ok=True)
        DESTINATION.write_text(result, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
