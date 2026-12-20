"""Verify the portable provider demo with a real, isolated n8n runtime."""
from __future__ import annotations

import argparse
import copy
import json
import os
import socket
import subprocess
import tempfile
from pathlib import Path

EXPORT = Path(__file__).resolve().parent / "portfolio/provider_reliability_demo.json"


def ports() -> tuple[int, int]:
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        return a.getsockname()[1], b.getsockname()[1]


def result_json(output: str) -> dict:
    decoder = json.JSONDecoder()
    for line in output.splitlines(keepends=True):
        if line.startswith("{"):
            offset = output.index(line)
            try:
                value, _ = decoder.raw_decode(output[offset:])
            except ValueError:
                continue
            if isinstance(value, dict) and "data" in value and "status" in value:
                return value
    raise ValueError("n8n did not return an execution result")


def verify(cli: Path) -> None:
    workflow = json.loads(EXPORT.read_text(encoding="utf-8"))
    if workflow["active"] or any(n["type"] == "n8n-nodes-base.executeCommand" for n in workflow["nodes"]):
        raise ValueError("Portable export must be inactive and contain no shell nodes")
    with tempfile.TemporaryDirectory(prefix="psyche-portfolio-") as directory:
        root = Path(directory)
        env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT",
               "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "TEMP", "TMP") if k in os.environ}
        port, broker = ports()
        env.update(N8N_USER_FOLDER=str(root / "state"), N8N_PORT=str(port),
                   N8N_RUNNERS_BROKER_PORT=str(broker), N8N_RUNNERS_BROKER_LISTEN_ADDRESS="127.0.0.1",
                   N8N_DIAGNOSTICS_ENABLED="false", N8N_VERSION_NOTIFICATIONS_ENABLED="false",
                   N8N_PERSONALIZATION_ENABLED="false", N8N_BLOCK_ENV_ACCESS_IN_NODE="true",
                   N8N_RUNNERS_ENABLED="true", N8N_RUNNERS_MODE="internal")

        def command(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(["node", str(cli), *args], env=env, cwd=root, capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=180, check=False)

        for without_balanced in (False, True):
            exported = copy.deepcopy(workflow)
            exported["id"] = "PsychePortfolio1"
            config = next(n for n in exported["nodes"] if n["name"] == "Experiment Configuration")
            if without_balanced:
                settings = json.loads(config["parameters"]["jsonOutput"])
                settings["profiles"] = [p for p in settings["profiles"] if p["id"] != "balanced"]
                config["parameters"]["jsonOutput"] = json.dumps(settings, indent=2)
            path = root / "workflow.json"
            path.write_text(json.dumps(exported, ensure_ascii=False), encoding="utf-8")
            imported = command("import:workflow", "--input=" + str(path))
            if imported.returncode or "Successfully imported 1 workflow." not in imported.stdout + imported.stderr:
                raise RuntimeError("Isolated n8n import failed")
            execution = command("execute", "--id=PsychePortfolio1", "--rawOutput")
            if execution.returncode:
                raise RuntimeError("Isolated n8n execution failed")
            result = result_json(execution.stdout)
            if result["status"] != "success":
                raise ValueError("Workflow did not complete")
            run = result["data"]["resultData"]["runData"]
            portfolio = run["Portfolio Decision"][-1]["data"]["main"][0][0]["json"]["portfolio"]
            expected = "chatgpt" if without_balanced else "balanced"
            if portfolio["decision"]["recommended_profile"] != expected:
                raise ValueError("Unexpected model selection")
            if "Browser Route" not in run or "API Route" not in run or "Score Synthetic Answers" not in run:
                raise ValueError("Expected native routes did not execute")
            if "Handle Simulated Timeout" not in run:
                raise ValueError("Expected timeout branch did not execute")
            if not any(p["regressions"] for p in portfolio["profiles"]):
                raise ValueError("Expected synthetic regression was not detected")
            if len(run["Loop Over Probes"]) != 1 + (27 if without_balanced else 36):
                raise ValueError("Unexpected loop execution count")
    print("Portable n8n demo verified for two configurations; no credentials or provider calls.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n8n-cli", type=Path, required=True, help="Path to n8n's bin/n8n entry point")
    args = parser.parse_args()
    verify(args.n8n_cli.resolve(strict=True))


if __name__ == "__main__":
    main()
