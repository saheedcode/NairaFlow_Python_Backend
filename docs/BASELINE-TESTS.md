# Backend validation status

The original checkout baseline was blocked because `apps.accounts` and
`apps.ledger` were missing. The approved reconstruction has restored the
foundation, but this report does not represent a production-readiness approval.

## Latest checks

| Check | Result | Notes |
|---|---|---|
| `python manage.py check` | **passed** | No issues reported. |
| `python manage.py makemigrations --check --dry-run` | **passed with warning** | No changes detected. Django could not check migration history because local MySQL at `127.0.0.1:3306` refused the connection. |
| Ledger unit tests | **10 passed** | Ran against temporary in-memory SQLite; this does not verify MySQL locking or concurrency behavior. |
| Functional test suite | **146 passed, 3 deselected** | Ran against temporary SQLite, excluding MySQL-specific database-setting tests and tests named `parallel` or `deadlock`. Django emitted 47 missing-`staticfiles` warnings. |
| SQLite run including MySQL-specific DB tests | **not applicable / 2 expected failures** | Those tests issue MySQL system-variable SQL and assert MySQL options; they cannot validate under SQLite. |
| OpenAPI schema validation | **passed** | `manage.py spectacular --validate --file NUL` completed without schema errors. |
| Targeted payout/ledger lint and formatting | **passed** | Ruff check and Black check passed for payout code and directly changed ledger/config files. |
| Payout tests | **10 passed** | `apps/payouts/tests/test_payouts.py` ran on in-memory SQLite; verifies quote, reservation/settlement, idempotency, unknown provider outcome, duplicate webhook, late success after refund, signature, admin dual approval, and ledger invariants. Does not verify MySQL locking or Paystack sandbox behavior. |
| `pip check` | **passed** | No broken installed requirements. |
| `ruff check .` | **failed: 30 findings** | Findings are in existing core, KYC, and wallet modules/tests; targeted Ruff checks for the latest ledger/payment changes pass. |
| `black --check .` | **failed: 6 files need formatting** | Remaining files: KYC limits/services/tests, `config/env.py`, and wallet tests/services. No unrelated formatting sweep was applied. |
| MySQL 8.0.16+ migration and complete test suite | **blocked** | Local MySQL is not reachable; MySQL-only and concurrency tests have not passed. |
| Redis, Celery worker, and scheduler checks | **blocked** | Local Redis is not reachable; worker/scheduler behavior has not been verified. |
| Provider sandboxes and payout scenarios | **not run** | Customer/admin payout, webhook, and reconciliation code is implemented, but no Paystack sandbox transfer or delivered webhook has been tested. |
| Production deploy checks / CI acceptance gates | **not passed** | Must run against the intended production settings and provisioned MySQL/Redis services. |

The SQLite suites use `config.settings.local` with the database changed to
in-memory SQLite and cache changed to local memory before pytest initializes
Django. This is a functional regression check only and must not be presented
as evidence that MySQL transactions, row locks, Redis, or provider behavior work.

## Ledger integrity command

`python manage.py verify_ledger` checks that journal entries balance per
currency and that cached account balances agree with immutable journal lines.
It locks ledger accounts in primary-key order while checking; schedule it only
as a controlled maintenance/operations check because it can temporarily block
money-posting transactions. It is not a substitute for provider reconciliation.

## Remaining release blockers

1. Configure reachable MySQL 8.0.16+ and Redis-compatible services; verify
   migrations on an empty database and preservation of existing data.
2. Run the complete test suite, including repeated MySQL concurrency/deadlock
   tests, and provision both services in CI.
3. Configure and sandbox-test Paystack payouts, bank support, account resolution,
   webhooks, and reconciliation; verify the fee/refund behavior before enabling
   real money movement. Provisioning only returns masked account details and
   requires compliance ownership review; no verified legal-name field exists
   for safe automatic ownership matching.
4. Configure admin password step-up and a positive dual-approval threshold,
   connect the commission-settlement source (the ledger helper currently has
   no production caller), rotate exposed credentials, and complete
   provider/compliance approval and the operations/runbook gates.
5. Clear or explicitly baseline the remaining Ruff and Black findings, then
   run production deploy checks with production environment configuration.

Credentials previously pasted into chat must be rotated before any sandbox or
production integration is configured. Keep replacements only in environment
variables or the hosting secret store.
