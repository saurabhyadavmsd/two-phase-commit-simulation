"""Run a self-contained demo of the two-phase commit protocol in one process.

    python simulate.py

Two participants (bank_a, bank_b) each hold one account. The coordinator
runs three transfers: one that commits, one that aborts because of
insufficient funds, and one that aborts because a participant crashes.
"""
import json

from twopc.coordinator import InProcessTransport, create_coordinator
from twopc.participant import create_participant


def show(title, result):
    print(f"\n=== {title} ===")
    print(json.dumps(result, indent=2))


def main():
    bank_a = create_participant("bank_a")
    bank_b = create_participant("bank_b")
    transport = InProcessTransport({"bank_a": bank_a, "bank_b": bank_b})
    coordinator = create_coordinator(transport).test_client()

    bank_a.test_client().post("/accounts", json={"id": "alice", "balance": 100})
    bank_b.test_client().post("/accounts", json={"id": "bob", "balance": 20})

    def transfer(amount):
        return coordinator.post(
            "/transactions",
            json={
                "operations": [
                    {"participant": "bank_a", "account_id": "alice", "amount": -amount},
                    {"participant": "bank_b", "account_id": "bob", "amount": amount},
                ]
            },
        ).get_json()

    def balances():
        return {
            "bank_a": bank_a.test_client().get("/accounts").get_json(),
            "bank_b": bank_b.test_client().get("/accounts").get_json(),
        }

    show("Initial balances", balances())
    show("Transfer 60 from alice to bob (all vote YES)", transfer(60))
    show("Transfer 500 (bank_a votes NO: insufficient funds)", transfer(500))
    bank_b.test_client().post("/failure", json={"mode": "crash_on_prepare"})
    show("Transfer 10 while bank_b is down (treated as NO)", transfer(10))
    show("Final balances", balances())
    show("Coordinator log", coordinator.get("/transactions").get_json())


if __name__ == "__main__":
    main()
