# Background jobs: decision

Celery + beat with Redis as broker. Reasons: retries with backoff for the mail outbox and webhook processing, scheduled jobs
(settlement, auto-reversal, reconciliation) via `config/beat_schedule.py`, and separate worker/beat processes already in
`docker-compose.yml`. Outcomes are stored in the database (no Celery result backend). Every job must be idempotent and safe to run
concurrently (see Parts 19, 20, 28). A cron + management-command fallback works for each job: the task body just calls the command.


// apps/
│   ├── accounts/
│   ├── wallets/
│   ├── transfers/
│   ├── ledger/
│   ├── withdrawals/
│   ├── fees/
│   ├── kyc/
│   ├── notifications/
│   ├── transactions/
│   └── audit/