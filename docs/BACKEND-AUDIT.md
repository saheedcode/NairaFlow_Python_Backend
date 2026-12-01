# NairaFlow backend audit (Part 1)

Scope: the zip supplied on 2026-11-28. **It is a Part 21 overlay, not a full repository**, so this audit is partial and says so.
The supplied PDFs did not include Sections A (API contract) or D (PRD addendum); drafts were created from the prompts and visible code and have since been approved by the project owner for implementation.

## Recovery and approval update

- Inspected both `C:\\Users\\HP\\Downloads\\nairaflow backend.zip` and `C:\\Users\\HP\\Downloads\\nairaflow_backend.zip`. Neither archive contains `apps.accounts` or `apps.ledger`; both are partial overlays. No original source was recoverable from the supplied archives.
- The project owner approved the current `docs/SECTION-A.md` and `docs/SECTION-D.md` drafts and authorized rebuilding missing apps from them.
- This approval does not establish provider payout capability, production credentials, bank availability, or live-money authorization. Those remain explicit release blockers.

## 1. What was supplied

| Path | Status |
|---|---|
| `apps/kyc/` (models, limits, limits_math, services, errors, views, urls, admin, checks, receivers, seeding, apps, backfill command, 2 test files) | present |
| `apps/wallets/services.py`, `apps/wallets/tests/test_wallets.py` | present (only these two files) |
| `apps/payments/signals.py` | present (only this file) |
| `PART-21-NOTES.md` | present; earlier `PART-*-NOTES.md` absent |

## 2. Missing source (imported by the supplied code, not in the zip)

`apps.accounts.models` (User), `apps.ledger.models`, `apps.ledger.services`, `apps.ledger.exceptions`, `apps.payments.models`
(AuditedRule, LimitRule, SystemSetting, RuleChangeLog, FeeRule, ProviderSetting, KNOWN_SETTING_VALIDATORS), `apps.payments.admin`,
`apps.payments.cache`, `apps.payments.context`, `apps.payments.services`, `apps.payments.pricing_math`, `apps.payments.seeding`,
`apps.wallets.models`, `apps.wallets.formatting`, plus (by the notes) wallets serializers/views/receivers, all migrations, `apps.py`/`__init__.py`
for payments and wallets, and the original `config/` (settings, urls, wsgi/asgi), `manage.py`, requirements, Docker/CI files.

The missing apps and interfaces are now authorized for replacement implementation from the approved contracts. The supplied KYC and wallet tests and the approved money/security invariants are the compatibility requirements; no empty placeholders or parallel ledger will be introduced.

## 3. Models (visible from the supplied code)

- `kyc.KYCTier` (AuditedRule subclass; level unique, daily_limit/max_balance/per_transaction_limit kobo, requirements JSON), `kyc.KYCProfile` (user 1-1, current_tier, status, bvn/nin/address/id_document verified, compliance_approved), `kyc.KYCTierChange` (append-only).
- Referenced, defined elsewhere: `accounts.User` (email, phone, full_name, role; `create_user(email, password, phone=, full_name=, role=)`), `ledger.Account`, `ledger.JournalLine`, `wallets.Wallet`, `wallets.WalletStatusEvent`, `payments.LimitRule`, `SystemSetting`, `RuleChangeLog`, `FeeRule`, `ProviderSetting`.

## 4. Existing endpoints (visible)

`GET /api/v1/kyc/status/` (tier, limits, outflow, remaining, next-tier requirements). Wallet endpoints exist per the tests (statement) but their urls/views were not supplied.

## 5. Auth, errors, pagination, throttling, logging, tests

- Auth/roles: roles seen in tests: customer, admin, compliance, support. Mechanism (SimpleJWT or other) not visible.
- Error shape: KYC raises `LimitExceeded` subclasses (HTTP 403, code + kobo figures in `.extra`). Global handler not visible (Part 3 builds it).
- Pagination/throttling: not visible. Logging: none visible before Part 2.
- Tests: pytest + pytest-django; `apps/kyc/tests/test_kyc.py` (DB, locking, 3 threaded concurrency tests), `test_limits_math.py` (pure), `apps/wallets/tests/test_wallets.py`. Per the notes, only the pure tests were ever executed.
- Isolation: the KYC locking design **requires READ COMMITTED**; Part 2 now sets it explicitly (`OPTIONS.isolation_level`).

## 6. What the earlier (old numbering) Parts 1-21 delivered, per PART-21-NOTES.md

Part 1: app skeletons incl. empty `apps.kyc`; Part 19: wallets/outflow functions; Part 20: payments rules (AuditedRule, RuleChangeLog, cache, signals); Part 21: KYC tiers/limits. Parts 2-18 cannot be confirmed from this zip.

## 7. Missing versus the 30-part plan, and where each lands

| Area (from the 30-part file) | Delivered by Part |
|---|---|
| Settings split, security, health, logging, Docker, CI | **2 (done in this package)** |
| Error envelope, cursor pagination, OpenAPI, throttling | 3 |
| Users/roles/JWT/verification/reset, `me` | 4 |
| Mail service + outbox | 5 |
| Google OAuth | 6 |
| Cloudinary media | 7 |
| Idempotency infrastructure | 8 |
| Ledger hardening, chart of accounts, verify_ledger | 9 |
| Transaction model + state machine, `transactions/` | 10 |
| Rules engine, `admin/rules/` | 11 |
| Provider abstraction, Paystack, mock | 12 |
| Virtual accounts, `wallet/funding-account/` | 13 |
| Webhooks, `webhooks/paystack/` | 14 |
| Wallet funding, `wallet/funding/`, unmatched funding | 15 |
| `wallet/`, `recipients/resolve/`, notifications, beneficiaries | 16 |
| Commission quotes, `transfers/quote/`, `admin/commission/settings/` | 17 |
| `transfers/` (P2P) | 18 |
| CommissionLedger, settlement, earnings | 19 |
| Reversals, auto-reversal, `disputes/` | 20 |
| `banks/*`, `transfers/bank/`, router | 21 |
| VAS framework, catalogs, `bills/validate/` | 22 |
| `bills/pay/`, `airtime/purchase/` | 23 |
| `kyc/bvn|nin|selfie|address`, tier 3, corporate KYC | 24 |
| Merchants, stores, staff, `cashier/incoming/` | 25 |
| Admin API, audit logs, create_admin, ops queues | 26 |
| Withdrawals, beneficiaries | 27 |
| Reconciliation, jobs, AML, alerts | 28 |
| Hardening, security review, performance | 29 |
| Deployment, runbooks, go-live | 30 |

- Email: `admin@nairaflow.local`
- Password: `Ad!D2E5DC8C03F4FAD3251F2D80`    is this my login detail to earning dashbaord



Ug06pKrSylFZjOKV/ILQAMKqC7u3Th8KcNqTABjc3+o=