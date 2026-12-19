"""Participant node of the two-phase commit protocol.

Endpoints
---------
POST /prepare   {"tx_id", "account_id", "amount"}  -> {"vote": "YES" | "NO", "reason"?}
POST /commit    {"tx_id"}                          -> {"state": "COMMITTED"}
POST /abort     {"tx_id"}                          -> {"state": "ABORTED"}
GET  /accounts                                     -> balances
GET  /log                                          -> participant log
POST /accounts  {"id", "balance"}                  -> create/overwrite an account (setup helper)
POST /failure   {"mode": "none" | "vote_no" | "crash_on_prepare"}  -> failure injection

``amount`` is applied to the account balance on commit (negative = debit).
A participant votes NO if the account is unknown, the balance would go
negative, or a failure is injected.
"""
import os

from flask import Flask, jsonify, request

from .models import Account, ParticipantLog, make_session_factory


def create_participant(name: str, db_url: str = "sqlite://") -> Flask:
    app = Flask(f"participant-{name}")
    Session = make_session_factory(db_url)
    app.config["NODE_NAME"] = name
    app.config["FAILURE_MODE"] = "none"

    @app.get("/health")
    def health():
        return jsonify(node=name, status="ok")

    @app.post("/failure")
    def set_failure():
        mode = (request.get_json(silent=True) or {}).get("mode", "none")
        if mode not in {"none", "vote_no", "crash_on_prepare"}:
            return jsonify(error="unknown failure mode"), 400
        app.config["FAILURE_MODE"] = mode
        return jsonify(node=name, failure_mode=mode)

    @app.post("/accounts")
    def upsert_account():
        body = request.get_json(force=True)
        with Session() as s:
            s.merge(Account(id=body["id"], balance=int(body.get("balance", 0))))
            s.commit()
        return jsonify(ok=True), 201

    @app.get("/accounts")
    def list_accounts():
        with Session() as s:
            return jsonify({a.id: a.balance for a in s.query(Account).all()})

    @app.get("/log")
    def get_log():
        with Session() as s:
            return jsonify(
                [
                    {"tx_id": r.tx_id, "state": r.state, "account_id": r.account_id, "amount": r.amount}
                    for r in s.query(ParticipantLog).order_by(ParticipantLog.updated_at).all()
                ]
            )

    @app.post("/prepare")
    def prepare():
        body = request.get_json(force=True)
        tx_id, account_id, amount = body["tx_id"], body["account_id"], int(body["amount"])
        mode = app.config["FAILURE_MODE"]
        if mode == "crash_on_prepare":
            # Simulates a node that never answers: the coordinator sees an error/timeout.
            return jsonify(error="participant crashed"), 503

        with Session() as s:
            existing = s.get(ParticipantLog, tx_id)
            if existing is not None:  # idempotent retry
                return jsonify(vote="YES" if existing.state == "PREPARED" else "NO", state=existing.state)

            reason = None
            account = s.get(Account, account_id)
            if mode == "vote_no":
                reason = "failure injected"
            elif account is None:
                reason = f"unknown account {account_id}"
            else:
                reserved = sum(
                    r.amount
                    for r in s.query(ParticipantLog).filter_by(account_id=account_id, state="PREPARED")
                )
                if account.balance + reserved + amount < 0:
                    reason = "insufficient funds"

            state = "ABORTED" if reason else "PREPARED"
            s.add(ParticipantLog(tx_id=tx_id, state=state, account_id=account_id, amount=amount))
            s.commit()
        if reason:
            return jsonify(vote="NO", reason=reason)
        return jsonify(vote="YES")

    @app.post("/commit")
    def commit():
        tx_id = request.get_json(force=True)["tx_id"]
        with Session() as s:
            entry = s.get(ParticipantLog, tx_id)
            if entry is None:
                return jsonify(error="unknown transaction"), 404
            if entry.state == "COMMITTED":
                return jsonify(state="COMMITTED")
            if entry.state != "PREPARED":
                return jsonify(error=f"cannot commit from state {entry.state}"), 409
            account = s.get(Account, entry.account_id)
            account.balance += entry.amount
            entry.state = "COMMITTED"
            s.commit()
        return jsonify(state="COMMITTED")

    @app.post("/abort")
    def abort():
        tx_id = request.get_json(force=True)["tx_id"]
        with Session() as s:
            entry = s.get(ParticipantLog, tx_id)
            if entry is not None and entry.state == "COMMITTED":
                return jsonify(error="already committed"), 409
            if entry is not None:
                entry.state = "ABORTED"
                s.commit()
        return jsonify(state="ABORTED")

    return app


if __name__ == "__main__":  # pragma: no cover
    node = os.environ.get("NODE_NAME", "participant")
    url = os.environ.get("DATABASE_URL", f"sqlite:///{node}.db")
    create_participant(node, url).run(host="0.0.0.0", port=int(os.environ.get("PORT", 5001)))
