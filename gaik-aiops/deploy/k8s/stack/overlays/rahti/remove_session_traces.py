#!/usr/bin/env python3
"""Find one wizard session's traces in MLflow, and delete them when told to.

For a user's request to have what was stored of a session removed (README.md, "Removing one
session's traces"). MLflow knows a session only by its pseudonym, the keyed hash the collector
makes of the session id, so this needs the session id and the pseudonym key. Without --apply it
lists and deletes nothing. It prints ids and times, never the text of a message.

    PSEUDONYM_KEY="$(oc extract secret/aiops-pseudonym -n gaik-aiops --keys=key --to=-)" \\
      python3 deploy/k8s/stack/overlays/rahti/remove_session_traces.py <session id> [--apply]

The key is read from the environment so that it is neither typed nor printed. MLflow is reached at
MLFLOW_URL (default http://127.0.0.1:5000: `oc port-forward svc/mlflow 5000:5000`, or the compose
stack); the public address refuses deletes. Python's standard library only, 3.9 or later.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request
import uuid

BATCH = 100


def pseudonym(key: str, session_id: str) -> str:
    """The collector's pseudonym of a session id (transform/privacy in otel-collector.yaml)."""
    return hashlib.sha256(f"{key}session:{uuid.UUID(session_id)}".encode()).hexdigest()


def _post(mlflow: str, path: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"{mlflow}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def experiments(mlflow: str) -> dict[str, str]:
    """Every experiment's name by its id."""
    found, token = {}, None
    while True:
        body = {"max_results": 1000, **({"page_token": token} if token else {})}
        page = _post(mlflow, "/api/2.0/mlflow/experiments/search", body)
        found.update({e["experiment_id"]: e["name"] for e in page.get("experiments", [])})
        token = page.get("next_page_token")
        if not token:
            return found


def traces_of(mlflow: str, session_pseudonym: str, experiment_ids: list[str]) -> list[dict]:
    """The traces MLflow holds under that session, in any of the experiments."""
    locations = [{"type": "MLFLOW_EXPERIMENT", "mlflow_experiment": {"experiment_id": e}} for e in experiment_ids]
    found, token = [], None
    while True:
        body = {
            "locations": locations,
            "filter": f"metadata.`mlflow.trace.session` = '{session_pseudonym}'",
            "max_results": BATCH,
            **({"page_token": token} if token else {}),
        }
        page = _post(mlflow, "/api/3.0/mlflow/traces/search", body)
        found += page.get("traces", [])
        token = page.get("next_page_token")
        if not token:
            return found


def _experiment_of(trace: dict) -> str:
    return trace["trace_location"]["mlflow_experiment"]["experiment_id"]


def delete(mlflow: str, traces: list[dict]) -> int:
    """Delete the traces; the number MLflow says it deleted."""
    by_experiment: dict[str, list[str]] = {}
    for trace in traces:
        by_experiment.setdefault(_experiment_of(trace), []).append(trace["trace_id"])
    deleted = 0
    for experiment_id, ids in by_experiment.items():
        for start in range(0, len(ids), BATCH):
            body = {"experiment_id": experiment_id, "request_ids": ids[start : start + BATCH]}
            deleted += _post(mlflow, "/api/3.0/mlflow/traces/delete-traces", body).get("traces_deleted", 0)
    return deleted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("session_id", help="the wizard session's id, as in its address (/sessions/<id>)")
    parser.add_argument("--apply", action="store_true", help="delete what was found; without it, only list")
    args = parser.parse_args(argv)
    key = os.environ.get("PSEUDONYM_KEY", "")
    if not key:
        print("PSEUDONYM_KEY is not set; see this file's first lines.", file=sys.stderr)
        return 2
    try:
        session_pseudonym = pseudonym(key, args.session_id)
    except ValueError:
        print(f"{args.session_id!r} is not a session id.", file=sys.stderr)
        return 2
    mlflow = os.environ.get("MLFLOW_URL", "http://127.0.0.1:5000").rstrip("/")

    names = experiments(mlflow)
    found = traces_of(mlflow, session_pseudonym, list(names))
    print(f"Session {uuid.UUID(args.session_id)}: pseudonym {session_pseudonym}")
    print(f"{len(found)} trace(s) in MLflow under it.")
    for trace in sorted(found, key=lambda t: t.get("request_time", "")):
        print(f"  {trace['trace_id']}  {trace.get('request_time', '')}  {names.get(_experiment_of(trace), '?')}")
    if not found or not args.apply:
        if found:
            print("Nothing deleted. Run again with --apply to delete these.")
        return 0

    print(f"MLflow deleted {delete(mlflow, found)} trace(s).")
    left = traces_of(mlflow, session_pseudonym, list(names))
    if left:
        print(f"{len(left)} trace(s) are still there: {', '.join(t['trace_id'] for t in left)}", file=sys.stderr)
        return 1
    print("Checked: MLflow holds no trace under this session now.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
