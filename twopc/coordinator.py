"""Coordinator node of the two-phase commit protocol.

POST /transactions
    {"operations": [{"participant": "bank_a", "account_id": "alice", "amount": -50},
                    {"participant": "bank_b", "account_id": "bob",   "amount":  50}]}
    -> {"tx_id", "decision": "COMMIT" | "ABORT", "votes": {...}, "acks": {...}}
GET  /transactions          -> coordinator log
GET  /participants          -> configured participants

Phase 1 (voting): send PREPARE to every participant and collect votes.
Phase 2 (decision): COMMIT if every vote is YES, otherwise ABORT, and
tell every participant. The decision is written to the coordinator's log
before phase 2 starts, so it survives a coordinator restart.
"""
import json
import os
import uuid

import requests
from flask import Flask, jsonify, request

from .models import CoordinatorLog, make_session_factory


class HttpTransport:
    """Talks to participants over HTTP (used in Docker / multi-process mode)."""

    def __init__(self, urls: dict, timeout: float = 2.0):
        self.urls = urls
        self.timeout = timeout

    def post(self, participant: str, path: str, payload: dict) -> dict:
        resp = requests.post(f"{self.urls[participant]}{path}", json=payload, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()


class InProcessTransport:
    """Talks to participant Flask apps directly (used for the demo and tests)."""

    def __init__(self, apps: dict):
        self.clients = {name: app.test_client() for name, app in apps.items()}
        self.urls = {name: f"in-process://{name}" for name in apps}

    def post(self, participant: str, path: str, payload: dict) -> dict:
        resp = self.clients[participant].post(path, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"{participant}{path} -> HTTP {resp.status_code}")
        return resp.get_json()


def run_two_phase_commit(transport, Session, operations: list) -> dict:
    tx_id = uuid.uuid4().hex[:12]
    with Session() as s:
        s.add(CoordinatorLog(tx_id=tx_id, decision="PENDING", votes="{}"))
        s.commit()

    # Phase 1: voting
    votes = {}
    for op in operations:
        name = op["participant"]
        try:
            reply = transport.post(
                name, "/prepare", {"tx_id": tx_id, "account_id": op["account_id"], "amount": op["amount"]}
            )
            votes[name] = reply.get("vote", "NO")
            if reply.get("reason"):
                votes[name] += f" ({reply['reason']})"
        except Exception as exc:  # timeout or crash counts as a NO vote
            votes[name] = f"NO (unreachable: {exc.__class__.__name__})"

    decision = "COMMIT" if votes and all(v == "YES" for v in votes.values()) else "ABORT"

    # Log the decision before telling anyone (write-ahead).
    with Session() as s:
        entry = s.get(CoordinatorLog, tx_id)
        entry.decision = decision
        entry.votes = json.dumps(votes)
        s.commit()

    # Phase 2: decision
    acks = {}
    path = "/commit" if decision == "COMMIT" else "/abort"
    for name in votes:
        try:
            acks[name] = transport.post(name, path, {"tx_id": tx_id}).get("state")
        except Exception as exc:
            acks[name] = f"pending retry ({exc.__class__.__name__})"
    return {"tx_id": tx_id, "decision": decision, "votes": votes, "acks": acks}


def create_coordinator(transport, db_url: str = "sqlite://") -> Flask:
    app = Flask("coordinator")
    Session = make_session_factory(db_url)

    @app.get("/health")
    def health():
        return jsonify(node="coordinator", status="ok")

    @app.get("/participants")
    def participants():
        return jsonify(transport.urls)

    @app.post("/transactions")
    def new_transaction():
        body = request.get_json(force=True)
        ops = body.get("operations") or []
        unknown = [op["participant"] for op in ops if op.get("participant") not in transport.urls]
        if not ops or unknown:
            return jsonify(error="operations must name known participants", unknown=unknown), 400
        return jsonify(run_two_phase_commit(transport, Session, ops))

    @app.get("/transactions")
    def list_transactions():
        with Session() as s:
            rows = s.query(CoordinatorLog).order_by(CoordinatorLog.created_at).all()
            return jsonify(
                [{"tx_id": r.tx_id, "decision": r.decision, "votes": json.loads(r.votes)} for r in rows]
            )

    return app


if __name__ == "__main__":  # pragma: no cover
    # PARTICIPANTS="bank_a=http://bank_a:5001,bank_b=http://bank_b:5002"
    pairs = [p.split("=", 1) for p in os.environ["PARTICIPANTS"].split(",") if p]
    transport = HttpTransport(dict(pairs))
    url = os.environ.get("DATABASE_URL", "sqlite:///coordinator.db")
    create_coordinator(transport, url).run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
