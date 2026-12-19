# Two-Phase Commit Protocol Simulation

A simulation of distributed transaction coordination using the **two-phase commit (2PC)** protocol, built with **Python, Flask and MySQL**.

A coordinator service runs a transaction across several participant services (here, two "banks"). Each participant owns its own MySQL database. The coordinator collects votes from every participant and decides whether the transaction commits everywhere or aborts everywhere.

![Demo: a committed transfer, an abort for insufficient funds, and an abort when a participant crashes](docs/demo.png)


## How it works

```
Client ──► Coordinator ──PREPARE──► bank_a, bank_b      (phase 1: voting)
                       ◄──YES/NO──
           log decision (write-ahead)
           Coordinator ──COMMIT/ABORT──► bank_a, bank_b  (phase 2: decision)
```

1. **Phase 1 (voting):** the coordinator sends `PREPARE` to every participant. A participant checks that it can apply the change (the account exists and has enough funds, counting amounts already reserved by other prepared transactions), records the transaction as `PREPARED` in its log and votes `YES`; otherwise it votes `NO`.
2. **Decision:** `COMMIT` only if every participant voted `YES`. A participant that is down or times out counts as `NO`. The decision is written to the coordinator's log before anyone is told.
3. **Phase 2:** the coordinator sends `COMMIT` or `ABORT` to every participant. On commit, each participant applies its change; on abort, it releases the reservation.

Failure injection (`POST /failure`) lets you make a participant vote `NO` or crash during prepare.

## Project structure

```
twopc/
  models.py        SQLAlchemy models: accounts, participant log, coordinator log
  participant.py   Participant Flask service (/prepare, /commit, /abort, /accounts, /failure)
  coordinator.py   Coordinator Flask service (/transactions) and the 2PC algorithm
simulate.py        Single-process demo (no database server needed)
tests/             pytest suite
docker-compose.yml MySQL + coordinator + two participants
```

## Run the demo (no setup)

```bash
pip install -r requirements.txt
python simulate.py
```

It runs three transfers: one that commits, one aborted for insufficient funds, and one aborted because a participant crashes, then prints balances and the coordinator's log.

## Run with MySQL (Docker)

```bash
docker compose up --build
```

```bash
# create accounts
curl -X POST localhost:5001/accounts -H 'Content-Type: application/json' -d '{"id":"alice","balance":100}'
curl -X POST localhost:5002/accounts -H 'Content-Type: application/json' -d '{"id":"bob","balance":0}'

# run a distributed transfer
curl -X POST localhost:5000/transactions -H 'Content-Type: application/json' -d '{
  "operations": [
    {"participant": "bank_a", "account_id": "alice", "amount": -40},
    {"participant": "bank_b", "account_id": "bob",   "amount":  40}
  ]}'

# make bank_b crash on the next prepare, then retry
curl -X POST localhost:5002/failure -H 'Content-Type: application/json' -d '{"mode":"crash_on_prepare"}'
```

## Tests

```bash
pytest -q
```

## Limitations

This is a teaching simulation. It does not implement coordinator recovery (re-sending phase 2 after a restart), participant timeouts while waiting for a decision (the blocking problem of 2PC) or three-phase commit.
