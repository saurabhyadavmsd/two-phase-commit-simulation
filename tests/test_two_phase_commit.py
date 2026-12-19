import pytest

from twopc.coordinator import InProcessTransport, create_coordinator
from twopc.participant import create_participant


@pytest.fixture
def cluster():
    a, b = create_participant("bank_a"), create_participant("bank_b")
    a.test_client().post("/accounts", json={"id": "alice", "balance": 100})
    b.test_client().post("/accounts", json={"id": "bob", "balance": 0})
    coord = create_coordinator(InProcessTransport({"bank_a": a, "bank_b": b})).test_client()
    return coord, a.test_client(), b.test_client()


def transfer(coord, amount):
    return coord.post(
        "/transactions",
        json={
            "operations": [
                {"participant": "bank_a", "account_id": "alice", "amount": -amount},
                {"participant": "bank_b", "account_id": "bob", "amount": amount},
            ]
        },
    ).get_json()


def test_commit_when_all_vote_yes(cluster):
    coord, a, b = cluster
    result = transfer(coord, 40)
    assert result["decision"] == "COMMIT"
    assert a.get("/accounts").get_json() == {"alice": 60}
    assert b.get("/accounts").get_json() == {"bob": 40}


def test_abort_on_insufficient_funds_leaves_balances_unchanged(cluster):
    coord, a, b = cluster
    result = transfer(coord, 500)
    assert result["decision"] == "ABORT"
    assert result["votes"]["bank_a"].startswith("NO")
    assert a.get("/accounts").get_json() == {"alice": 100}
    assert b.get("/accounts").get_json() == {"bob": 0}


def test_abort_when_participant_crashes(cluster):
    coord, a, b = cluster
    b.post("/failure", json={"mode": "crash_on_prepare"})
    result = transfer(coord, 10)
    assert result["decision"] == "ABORT"
    assert "unreachable" in result["votes"]["bank_b"]
    assert a.get("/accounts").get_json() == {"alice": 100}
    assert a.get("/log").get_json()[0]["state"] == "ABORTED"


def test_injected_no_vote_aborts(cluster):
    coord, a, _ = cluster
    a.post("/failure", json={"mode": "vote_no"})
    assert transfer(coord, 10)["decision"] == "ABORT"


def test_prepared_amounts_are_reserved(cluster):
    _, a, _ = cluster
    assert a.post("/prepare", json={"tx_id": "t1", "account_id": "alice", "amount": -80}).get_json()["vote"] == "YES"
    # 80 is reserved by t1, so a second debit of 30 must be refused.
    assert a.post("/prepare", json={"tx_id": "t2", "account_id": "alice", "amount": -30}).get_json()["vote"] == "NO"


def test_coordinator_logs_decisions(cluster):
    coord, _, _ = cluster
    transfer(coord, 10)
    transfer(coord, 1000)
    decisions = [t["decision"] for t in coord.get("/transactions").get_json()]
    assert decisions == ["COMMIT", "ABORT"]


def test_unknown_participant_rejected(cluster):
    coord, _, _ = cluster
    resp = coord.post("/transactions", json={"operations": [{"participant": "x", "account_id": "a", "amount": 1}]})
    assert resp.status_code == 400
