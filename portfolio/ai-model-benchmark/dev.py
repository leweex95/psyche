"""Run an isolated n8n editor and refresh the demo from the feature branch."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import urllib.request

SOURCE = ("https://api.github.com/repos/leweex95/psyche/contents/portfolio/"
          "ai-model-benchmark/ai-model-benchmark.json?ref=feature%2Fai-model-benchmark-portfolio")
ALLOWED = {"manualTrigger", "set", "code", "if", "splitInBatches", "stickyNote"}
WORKFLOW_ID = "PsycheBenchDev1"


def sanitize(data):
    workflow = json.loads(data)
    if not isinstance(workflow.get("nodes"), list) or not workflow["nodes"]:
        raise ValueError("Invalid workflow")
    for node in workflow["nodes"]:
        kind = node["type"].removeprefix("n8n-nodes-base.")
        if not node["type"].startswith("n8n-nodes-base.") or kind not in ALLOWED or node.get("credentials"):
            raise ValueError("Only credential-free demo nodes are allowed")
    return {"id": WORKFLOW_ID, "name": "AI Model Benchmark (Dev)", "active": False,
            "nodes": workflow["nodes"], "connections": workflow["connections"],
            "settings": {"executionOrder": "v1"}, "pinData": {}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n8n-cli", required=True, type=Path)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--port", type=int, default=5689)
    parser.add_argument("--interval", type=int, default=120)
    args = parser.parse_args()
    if not 1024 <= args.port < 65535 or args.interval < 90:
        parser.error("Use an unprivileged port and an interval of at least 90 seconds")
    cli = args.n8n_cli.resolve(strict=True)
    state = args.state_dir.resolve()
    state.mkdir(parents=True, exist_ok=True)
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT",
           "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "TEMP", "TMP", "HOME") if k in os.environ}
    env.update(N8N_USER_FOLDER=str(state), N8N_PORT=str(args.port), N8N_HOST="127.0.0.1",
               N8N_LISTEN_ADDRESS="127.0.0.1", N8N_PROTOCOL="http", N8N_SECURE_COOKIE="false",
               N8N_DIAGNOSTICS_ENABLED="false", N8N_VERSION_NOTIFICATIONS_ENABLED="false",
               N8N_PERSONALIZATION_ENABLED="false", N8N_BLOCK_ENV_ACCESS_IN_NODE="true",
               N8N_RUNNERS_ENABLED="true", N8N_RUNNERS_MODE="internal",
               N8N_RUNNERS_BROKER_PORT=str(args.port + 1),
               N8N_RUNNERS_BROKER_LISTEN_ADDRESS="127.0.0.1")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    command = ["node", str(cli)]
    digest_file = state / "source.sha256"

    def refresh():
        request = urllib.request.Request(SOURCE, headers={
            "User-Agent": "Psyche-Benchmark-Dev",
            "Accept": "application/vnd.github.raw+json",
            "Cache-Control": "no-cache",
        })
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("Workflow exceeds size limit")
        digest = hashlib.sha256(data).hexdigest()
        if digest_file.exists() and digest_file.read_text().strip() == digest:
            return
        workflow = sanitize(data)
        path = state / "benchmark-import.json"
        path.write_text(json.dumps(workflow), encoding="utf-8")
        subprocess.run([*command, "import:workflow", "--input=" + str(path)], cwd=state, env=env,
                       check=True, capture_output=True, timeout=180, creationflags=flags)
        digest_file.write_text(digest, encoding="ascii")
        print("Imported updated AI Model Benchmark (Dev)", flush=True)

    # Refuse to attach to an existing editor on this port.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", args.port))
    refresh()
    server = subprocess.Popen([*command, "start"], cwd=state, env=env, creationflags=flags)
    try:
        while server.poll() is None:
            time.sleep(args.interval)
            if server.poll() is not None:
                break
            try:
                refresh()
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                print("Refresh failed: " + type(exc).__name__, flush=True)
        raise RuntimeError("n8n editor exited")
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait(timeout=20)


if __name__ == "__main__":
    main()
