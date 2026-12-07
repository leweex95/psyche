"""Publish only the opt-in hosted synthetic fixture's native status.

The scoped Actions token is owned by this process, never inherited by n8n.
Use a dedicated metadata branch, not the live report or application repository tree.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from integrations.n8n.connectors import monitoring_telemetry as telemetry
from integrations.n8n.connectors import provider_benchmark as benchmark

REPOSITORY = "leweex95/psyche"
API = "https://api.github.com/repos/" + REPOSITORY
BRANCH = "monitoring-progress"
SAFETY_BRANCH = "monitoring-safety-progress"


def progress_branch(plan: dict, workflow: dict) -> str:
    require(plan["mode"] == "fixture", "public progress requires offline execution")
    if workflow.get("id") == "PsycheFixture001" and re.fullmatch(r"n8n-gh-\d+-\d+-\d{13}", plan["run_id"]):
        return BRANCH
    if workflow.get("id") == "PsycheSafety001" and re.fullmatch(r"n8n-safety-gh-\d+-\d+-\d{13}", plan["run_id"]):
        return SAFETY_BRANCH
    raise ValueError("public progress requires registered hosted offline workflow")
PATH = "/contents/progress.json"
MAX_BYTES = 64_000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def require(condition, message):
    if not condition:
        raise ValueError(message)


def public_trace(trace: dict, plan: dict, workflow: dict) -> dict:
    """Reconstruct only the public status contract; no free-form event content."""
    branch = progress_branch(plan, workflow)
    require(trace.get("run_id") == plan["run_id"] and trace.get("schema_version") == 1
            and trace.get("source") == "n8n_event_bus", "trace identity mismatch")
    require(type(trace.get("available")) is bool and trace.get("state") in {"unobserved", "running", "completed", "failed"},
            "invalid trace state")
    execution = trace.get("execution_id")
    require(execution is None or isinstance(execution, str) and re.fullmatch(r"[0-9]{1,20}", execution) is not None,
            "invalid execution ID")

    def stamp(value, optional=True):
        require((optional and value is None) or type(value) is int and 0 < value < 8_640_000_000_000_000,
                "invalid telemetry timestamp")
        return value

    expected = [n for n in workflow["nodes"] if not n["type"].endswith(".stickyNote")]
    require(len(trace["nodes"]) == len(expected), "node count mismatch")
    nodes = []
    for observed, node in zip(trace["nodes"], expected, strict=True):
        require(observed.get("id") == node["id"] and observed.get("name") == node["name"]
                and observed.get("status") in {"unobserved", "running", "finished", "failed"}, "node identity mismatch")
        nodes.append({"id": node["id"], "name": node["name"],
                      "type": node["type"].rsplit(".", 1)[-1],
                      "status": observed["status"], "started_ms": stamp(observed.get("started_ms")),
                      "finished_ms": stamp(observed.get("finished_ms"))})
    names = {node["name"]: node["id"] for node in nodes}
    edges = [{"from": names[source], "to": names[edge["node"]], "output": index}
             for source, connection in workflow["connections"].items() if source in names
             for index, output in enumerate(connection.get("main", [])) for edge in output if edge["node"] in names]
    jobs = benchmark.jobs_for(plan)
    require(len(trace["probes"]) == len(jobs) == (18 if branch == BRANCH else 6), "probe count mismatch")
    probes = []
    for observed, job in zip(trace["probes"], jobs, strict=True):
        expected_probe = {"index": job["index"], "profile": job["profile"]["id"], "probe": job["probe"],
                          "repetition": job["repetition"]}
        require(all(observed.get(k) == v for k, v in expected_probe.items())
                and observed.get("status") in telemetry.FINAL_PROBE_STATES | {"running", "unobserved"},
                "probe identity mismatch")
        probes.append({**expected_probe, "status": observed["status"]})
    return {"schema_version": 1, "run_id": plan["run_id"], "source": "n8n_event_bus",
            "available": trace["available"], "execution_id": execution, "state": trace["state"],
            "observed_ms": stamp(trace.get("observed_ms"), False), "last_event_ms": stamp(trace.get("last_event_ms")),
            "nodes": nodes, "edges": edges, "probes": probes}


class GitHubProgress:
    def __init__(self, token: str, plan: dict, workflow: dict):
        require(bool(token) and plan["mode"] == "fixture", "public progress token or fixture missing")
        self.token = token
        self.plan = plan
        self.workflow = workflow
        self.branch = progress_branch(plan, workflow)
        self.sha = None
        self.ready = False
        self.last = -100.0
        self.last_terminal = False
        self.had_error = False

    def request(self, method, path, body=None, allow_missing=False):
        req = Request(API + path, method=method,
                      data=None if body is None else json.dumps(body).encode("utf-8"),
                      headers={"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                               "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json",
                               "User-Agent": "psyche-fixture-progress"})
        try:
            with build_opener(NoRedirect()).open(req, timeout=4) as response:
                raw = response.read(MAX_BYTES + 1)
                require(len(raw) <= MAX_BYTES, "oversized GitHub progress response")
                return json.loads(raw)
        except HTTPError as exc:
            if allow_missing and exc.code == 404:
                return None
            raise ValueError("GitHub progress HTTP " + str(exc.code)) from None
        except (URLError, OSError):
            raise ValueError("GitHub progress network unavailable") from None

    @staticmethod
    def encoded(trace):
        raw = json.dumps(trace, separators=(",", ":"), allow_nan=False).encode("utf-8")
        require(len(raw) <= MAX_BYTES, "progress payload too large")
        return base64.b64encode(raw).decode("ascii")

    def prepare(self, trace):
        existing = self.request("GET", PATH + "?ref=" + self.branch, allow_missing=True)
        if existing is not None:
            self.sha = existing["sha"]
            self.ready = True
            return
        ref = self.request("GET", "/git/ref/heads/" + self.branch, allow_missing=True)
        if ref is None:
            blob = self.request("POST", "/git/blobs", {"content": self.encoded(trace), "encoding": "base64"})
            tree = self.request("POST", "/git/trees", {"tree": [
                {"path": "progress.json", "mode": "100644", "type": "blob", "sha": blob["sha"]},
            ]})
            commit = self.request("POST", "/git/commits", {"message": "Initialize synthetic fixture status",
                                                          "tree": tree["sha"], "parents": []})
            self.request("POST", "/git/refs", {"ref": "refs/heads/" + self.branch, "sha": commit["sha"]})
            self.sha = blob["sha"]
        self.ready = True

    def publish(self, trace):
        now = time.monotonic()
        terminal = trace.get("state") in {"completed", "failed"}
        if now - self.last < 10 and (not terminal or self.last_terminal):
            return
        self.last = now
        try:
            clean = public_trace(trace, self.plan, self.workflow)
            if not self.ready:
                self.prepare(clean)
            body = {"message": "Update synthetic fixture execution status", "branch": self.branch,
                    "content": self.encoded(clean)}
            if self.sha is not None:
                body["sha"] = self.sha
            response = self.request("PUT", PATH, body)
            self.sha = response["content"]["sha"]
            self.last_terminal = terminal
            self.had_error = False
        except (ValueError, KeyError, TypeError):
            if not self.had_error:
                print("Public fixture progress unavailable; benchmark execution continues.", flush=True)
            self.had_error = True
            self.ready = False
            self.sha = None


def authorized_publisher(plan, workflow):
    require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.environ.get("GITHUB_REF") == "refs/heads/main"
            and os.environ.get("GITHUB_REPOSITORY") == REPOSITORY, "public progress requires main dispatch")
    token = os.environ.get("PSYCHE_PROGRESS_TOKEN", "")
    return GitHubProgress(token, plan, workflow)
