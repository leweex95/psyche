"""Import and execute the portable workflow in a temporary n8n instance."""
import argparse
import copy
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent


def execution_result(output):
    decoder = json.JSONDecoder()
    offset = 0
    for line in output.splitlines(keepends=True):
        if line.startswith("{"):
            try:
                value, _ = decoder.raw_decode(output[offset:])
                if isinstance(value, dict) and "data" in value and "status" in value:
                    return value
            except ValueError:
                pass
        offset += len(line)
    raise ValueError("n8n returned no execution result")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n8n-cli", type=Path, required=True, help="Path to n8n's bin/n8n")
    parser.add_argument("--evidence", type=Path, help="Write sanitized execution evidence")
    args = parser.parse_args()
    cli = args.n8n_cli.resolve(strict=True)
    workflow = json.loads((ROOT / "ai-model-benchmark.json").read_text(encoding="utf-8"))
    assert not workflow["active"]
    assert all(n["type"] != "n8n-nodes-base.executeCommand" for n in workflow["nodes"])
    evidence = []
    with tempfile.TemporaryDirectory(prefix="benchmark-demo-") as directory:
        temp = Path(directory)
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT",
               "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "TEMP", "TMP", "HOME") if k in os.environ}
        env.update(N8N_USER_FOLDER=str(temp / "state"), N8N_PORT=str(free_port()),
                   N8N_RUNNERS_BROKER_PORT=str(free_port()), N8N_RUNNERS_BROKER_LISTEN_ADDRESS="127.0.0.1",
                   N8N_DIAGNOSTICS_ENABLED="false", N8N_VERSION_NOTIFICATIONS_ENABLED="false",
                   N8N_PERSONALIZATION_ENABLED="false", N8N_BLOCK_ENV_ACCESS_IN_NODE="true",
                   N8N_RUNNERS_ENABLED="true", N8N_RUNNERS_MODE="internal")

        def command(*arguments):
            return subprocess.run(["node", str(cli), *arguments], cwd=temp, env=env,
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=180)

        for scenario in ("all_profiles", "without_balanced", "multiple_models"):
            exported = copy.deepcopy(workflow)
            exported["id"] = "PsychePortfolio1"
            config = next(n for n in exported["nodes"] if n["name"] == "Experiment Configuration")
            settings = json.loads(config["parameters"]["jsonOutput"])
            if scenario == "without_balanced":
                settings["profiles"] = [p for p in settings["profiles"] if p["id"] != "balanced"]
            if scenario == "multiple_models":
                settings["profiles"].extend([
                    {"id": "accurate", "provider": "openai", "model": "sim-accurate", "thinking": False},
                    {"id": "chatgpt-pro", "provider": "textgenhub.chatgpt", "model": "sim-chatgpt-pro",
                     "thinking": False, "reasoning_effort": "high"},
                ])
            config["parameters"]["jsonOutput"] = json.dumps(settings)
            path = temp / "workflow.json"
            path.write_text(json.dumps(exported), encoding="utf-8")
            imported = command("import:workflow", "--input=" + str(path))
            if imported.returncode or "Successfully imported 1 workflow." not in imported.stdout + imported.stderr:
                raise RuntimeError("Isolated n8n import failed")
            execution = command("execute", "--id=PsychePortfolio1", "--rawOutput")
            if execution.returncode:
                raise RuntimeError("Isolated n8n execution failed")
            result = execution_result(execution.stdout)
            assert result["status"] == "success"
            run = result["data"]["resultData"]["runData"]
            portfolio = run["Portfolio Decision"][-1]["data"]["main"][0][0]["json"]["portfolio"]
            expected = {"all_profiles": "balanced", "without_balanced": "chatgpt",
                        "multiple_models": "accurate"}[scenario]
            assert portfolio["decision"]["recommended_profile"] == expected
            assert all(name in run for name in ("Browser Route", "API Route", "Score Synthetic Answers",
                                               "Handle Simulated Timeout", "Inspect Probe Outcomes"))
            assert any(p["regressions"] for p in portfolio["profiles"])
            count = len(settings["profiles"]) * len(settings["probes"]) * settings["repetitions"]
            assert len(run["Loop Over Probes"]) == count + 1
            evidence.append({"scenario": scenario, "status": "success", "probes": count,
                             "executed_nodes": sorted(run), "portfolio": portfolio})
    if args.evidence:
        args.evidence.write_text(json.dumps({"evidence_type": "isolated n8n synthetic execution",
                                             "runs": evidence}, indent=2) + "\n", encoding="utf-8")
    print("All isolated n8n scenarios passed. No provider calls.")


if __name__ == "__main__":
    main()
