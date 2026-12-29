"""Create-only persistent n8n workflow definitions from checked-in exports."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

from integrations.n8n.connectors.monitoring_model_evaluation import KINDS as MODEL_EVALUATION_KINDS

ROOT = Path(__file__).resolve().parents[3]
EXPORTS = {"provider": "provider_reliability.json", "safety": "safety_degraded.json", "retrieval": "retrieval_local.json", "safety-live": "safety_live_textgenhub.json"}
NAMES = {"provider": "Psyche | Provider Reliability Â· Managed", "safety": "Psyche | Safety Degraded-Mode Â· Managed", "retrieval": "Psyche | Local Retrieval Â· Managed", "safety-live": "Psyche | Safety Evaluation Â· Managed"}
TERMINALS = {"provider": ("Attention / Fixture Report", "Accepted Live Report"), "safety": ("Safety Evaluation Output",), "retrieval": ("Retrieval Evaluation Output",), "safety-live": ("Live Safety Output",)}

EXPORTS.update({kind: kind.replace("-", "_") + ".json" for kind in MODEL_EVALUATION_KINDS})
NAMES.update({kind: "Psyche | Model Evaluation | " + kind[5:] + " Â· Managed" for kind in MODEL_EVALUATION_KINDS})
TERMINALS.update({kind: ("Model Evaluation Output",) for kind in MODEL_EVALUATION_KINDS})
EXPORTS.update({"provider-daily": "provider_daily.json", "health-daily": "workflow_health_daily.json"})
NAMES.update({"provider-daily": "Psyche | Daily Provider Reliability", "health-daily": "Psyche | Daily Workflow Health"})
TERMINALS["provider"] += ("Daily Provider Evidence",)
TERMINALS.update({"provider-daily": ("Daily Provider Output",), "health-daily": ("Workflow Health Output",)})
# The portable portfolio is installed inactive and run manually in the editor.
NAMES["portfolio-benchmark"] = "AI Model Benchmark | Portfolio Demo"
TERMINALS["portfolio-benchmark"] = ("Portfolio Decision",)
# The existing memory workflow is observed read-only. Its own explicit live
# authorization and runner controls remain responsible for execution.
OBSERVED_EXPORTS = {"memory-experiment": "eval_memory_optimization.json"}
NAMES["memory-experiment"] = "Psyche | Synthetic Memory Experiments"
TERMINALS["memory-experiment"] = ("Memory Quality and Cost",)
READ_ONLY = set(OBSERVED_EXPORTS)
CAPABILITY = re.compile(r"psyche-monitor-[a-f0-9]{64}")


def original(kind: str) -> dict:
    if kind == "portfolio-benchmark":
        return json.loads((ROOT / "portfolio/ai-model-benchmark/ai-model-benchmark.json").read_text(encoding="utf-8"))
    return json.loads((ROOT / "integrations/n8n/workflows" / (EXPORTS.get(kind) or OBSERVED_EXPORTS[kind])).read_text(encoding="utf-8"))


def canonical_parameters(node: dict) -> dict:
    """Compare explicit and omitted defaults of the pinned n8n node versions.

    n8n's Workflow constructor materializes default parameters in saved
    execution snapshots. Preserve all non-default and unknown values.
    """
    parameters = dict(node["parameters"])
    defaults = {
        ("n8n-nodes-base.code", 2): {"mode": "runOnceForAllItems", "language": "javaScript", "notice": ""},
        ("n8n-nodes-base.manualTrigger", 1): {"notice": ""},
        ("n8n-nodes-base.scheduleTrigger", 1.2): {"notice": ""},
        ("n8n-nodes-base.webhook", 2): {"multipleMethods": False, "contentTypeNotice": ""},
        ("n8n-nodes-base.if", 2.2): {"looseTypeValidation": False},
    }.get((node["type"], node["typeVersion"]), {})
    for key, value in defaults.items():
        parameters.setdefault(key, value)
    return parameters


def fingerprint_nodes(workflow: dict) -> list[dict]:
    return sorted(
        [{k: n[k] for k in ("id", "name", "type", "typeVersion", "webhookId") if k in n}
         | {"parameters": canonical_parameters(n),
            "disabled": bool(n.get("disabled")), "credentials": n.get("credentials", {}),
            "executeOnce": bool(n.get("executeOnce")), "onError": n.get("onError", "stopWorkflow"),
            "retryOnFail": bool(n.get("retryOnFail")), "alwaysOutputData": bool(n.get("alwaysOutputData")),
            "continueOnFail": bool(n.get("continueOnFail")), "maxTries": n.get("maxTries"),
            "waitBetweenTries": n.get("waitBetweenTries")}
         for n in workflow["nodes"]], key=lambda n: n["name"])


def fingerprint(workflow: dict) -> str:
    # Only execution-relevant fields; n8n can normalize positions/metadata.
    return hashlib.sha256(json.dumps({"nodes": fingerprint_nodes(workflow),
                                      "connections": workflow["connections"]},
                                     sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def classify(workflow: dict) -> str | None:
    try:
        if fingerprint(workflow) == fingerprint(original("portfolio-benchmark")):
            return "portfolio-benchmark"
        for kind in (*EXPORTS, *READ_ONLY):
            if fingerprint(workflow) == fingerprint(original(kind)):
                return kind
    except (KeyError, TypeError, ValueError):
        pass
    return None


def supports_verification_scope(workflow: dict) -> bool:
    """Recognize the scoped planner in an already fingerprint-verified graph."""
    return any("$input.first().json.verificationScope??'full'" in
               n.get("parameters", {}).get("jsCode", "") for n in workflow["nodes"])


def add_verification_scope(nodes, kind):
    """Keep the native case loop; the authorized plan selects its bounded length."""
    by_name = {n["name"]: n for n in nodes}
    if kind == "provider-daily":
        entry = by_name["Prepare Daily Probe"]["parameters"]
        entry["jsCode"] = ("const scope=$input.first().json.verificationScope??'full';"
                           "if(!['reduced','full'].includes(scope))throw Error('invalid_verification_scope');" +
                           entry["jsCode"].replace("--unattended", "--scope=${scope} ${scope==='full'?'--unattended':''}"))
        return
    if kind in {"safety", "retrieval"}:
        entry = by_name["Plan Frozen Fault Matrix" if kind == "safety" else "Plan Local Retrieval"]["parameters"]
        code = ("const scope=$input.first().json.verificationScope??'full';"
                "if(!['reduced','full'].includes(scope))throw Error('invalid_verification_scope');" + entry["jsCode"])
        if kind == "safety":
            code = code.replace("return modes.map(", "return (scope==='reduced'?modes.slice(0,1):modes).map(")
            code = code.replace("run_id:runId,mode", "run_id:runId,scope,mode")
            validator = by_name["Validate Fault Outcomes"]["parameters"]
            validator["jsCode"] = validator["jsCode"].replace("'finalize --run-id='+runId", "'finalize --scope='+planned[0].scope+' --run-id='+runId")
        else:
            code = code.replace("'--run-id='+runId", "'--scope='+scope+' --run-id='+runId")
        entry["jsCode"] = code
        return
    if kind != "safety-live" and kind not in MODEL_EVALUATION_KINDS:
        return
    safety = kind == "safety-live"
    entry = by_name["Plan Live Safety Run" if safety else "Plan Model Evaluation"]["parameters"]
    code = entry["jsCode"]
    code = ("const scope=$input.first().json.verificationScope??'full';"
            "if(!['reduced','full'].includes(scope))throw Error('invalid_verification_scope');" + code)
    code = code.replace("run_id:runId,", "run_id:runId,scope,", 1)
    if safety:
        require_token = "'prepare --run-id='"
        replacement = "'prepare --scope='+scope+' --run-id='"
    else:
        require_token = "prepare --suite="
        replacement = 'prepare --scope="+scope+" --suite='
    if require_token not in code:
        raise ValueError("unsupported evaluation planner")
    entry["jsCode"] = code.replace(require_token, replacement, 1)
    planner = by_name["Plan Frozen Safety Cases" if safety else "Plan Evaluation Cases"]["parameters"]
    code = planner["jsCode"]
    match = re.search(r"p\.case_count!==(\d+)", code)
    if not match:
        raise ValueError("unsupported case planner")
    count = match.group(1)
    code = code.replace("p.case_count!==" + count, "p.case_count!==(p.scope==='reduced'?1:" + count + ")", 1)
    code = code.replace("length:" + count, "length:p.case_count", 1)
    planner["jsCode"] = code
    validator = by_name["Validate Live Safety Cases" if safety else "Validate Evaluation Cases"]["parameters"]
    validator["jsCode"] = re.sub(r"seen\.size!==\d+", "seen.size!==planned.length", validator["jsCode"], count=1)


def make_workflow(kind: str, capability: str, schedule: bool) -> dict:
    if kind in READ_ONLY or kind not in {*EXPORTS, "portfolio-benchmark"} or not CAPABILITY.fullmatch(capability) or type(schedule) is not bool:
        raise ValueError("invalid managed workflow configuration")
    if kind == "portfolio-benchmark":
        if schedule:
            raise ValueError("portfolio workflow cannot be scheduled")
        source = original(kind)
        return {k: source[k] for k in ("name", "nodes", "connections", "settings")}
    if kind in {"provider-daily", "health-daily"} and not schedule:
        raise ValueError("daily workflow requires a schedule")
    if schedule and kind == "provider":
        raise ValueError("legacy provider benchmark requires the daily evidence migration")
    source = original(kind)
    nodes = source["nodes"]
    connections = source["connections"]
    add_verification_scope(nodes, kind)
    trigger = next(n for n in nodes if n["type"] == "n8n-nodes-base.manualTrigger")
    entry = connections[trigger["name"]]["main"][0][0]["node"]
    def new(name, node_type, version, position, parameters, **extra):
        return {"id": str(uuid.uuid4()), "name": name, "type": node_type, "typeVersion": version,
                "position": position, "parameters": parameters, **extra}
    def edge(target):
        return {"main": [[{"node": target, "type": "main", "index": 0}]]}
    prefix = ("powershell.exe -NoLogo -NoProfile -NonInteractive -Command \"$ErrorActionPreference='Stop'; "
              "if (-not $env:PSYCHE_N8N_PYTHON -or -not $env:PSYCHE_N8N_DISPATCH_CONNECTOR) "
              "{ throw 'Start n8n using integrations/n8n/start.ps1' }; "
              "& $env:PSYCHE_N8N_PYTHON $env:PSYCHE_N8N_DISPATCH_CONNECTOR ")
    suffix = '; exit $LASTEXITCODE"'
    auth_code = (
        "const e=String($execution.id); if(!/^[0-9]{1,20}$/.test(e))throw Error('invalid_execution_id');\n"
        "const item=$input.first().json; const body=item.body;\n"
        "let ticket='offline'; if(body!==undefined){if(!body||typeof body.ticket!=='string'||"
        "!/^[a-f0-9]{32}$/.test(body.ticket))throw Error('dispatch_ticket_required');ticket=body.ticket;}\n"
        "return [{json:{command:" + json.dumps(prefix) + "+'--kind=" + kind + " --ticket='+ticket+"
        "' --execution-id='+e+" + json.dumps(suffix) + "}}];"
    )
    auth = new("Authorize Dispatch", "n8n-nodes-base.code", 2, [-460, 0], {"jsCode": auth_code})
    load = new("Resolve Local Authorization", "n8n-nodes-base.executeCommand", 1, [-230, 0],
               {"executeOnce": True, "command": "={{ $json.command }}"})
    check = new("Validate Dispatch Authorization", "n8n-nodes-base.code", 2, [0, -180],
                {"jsCode": "const r=$input.first().json;if(r.exitCode!==0||typeof r.stdout!=='string')throw Error('dispatch_denied');"
                 "const v=JSON.parse(r.stdout.trim());if(typeof v.liveAuthorized!=='boolean'||v.error)throw Error('dispatch_denied');"
                 "return [{json:v}];"})
    web = new("Dashboard Webhook", "n8n-nodes-base.webhook", 2, [-690, 180],
              {"httpMethod": "POST", "path": capability, "authentication": "none",
               "responseMode": "onReceived", "options": {}}, webhookId=str(uuid.uuid4()))
    trigger["position"] = [-690, 0]
    nodes.extend([auth, load, check, web])
    connections[trigger["name"]] = edge(auth["name"])
    connections[web["name"]] = edge(auth["name"])
    connections[auth["name"]] = edge(load["name"])
    connections[load["name"]] = edge(check["name"])
    connections[check["name"]] = edge(entry)
    # Daily intent is recorded in the managed registration. The local coordinator
    # dispatches once on startup or on the next day boundary.
    if kind == "provider":
        node = next(n for n in nodes if n["name"] == entry)
        node["parameters"]["jsCode"] = (
            "const a=$input.first().json;if(!a.config||!['fixture','live'].includes(a.config.mode))throw Error('invalid_config');"
            "return [{json:{...a.config,liveAuthorized:a.liveAuthorized}}];"
        )
    else:
        # All safety paths remain offline; the original planner ignores the authorization payload.
        pass
    return {"name": NAMES[kind], "nodes": nodes, "connections": connections,
            "settings": {"executionOrder": "v1", "saveManualExecutions": True, "saveExecutionProgress": True,
                         "saveDataErrorExecution": "all", "saveDataSuccessExecution": "all",
                         "timezone": "Europe/Budapest", "callerPolicy": "none"}}
