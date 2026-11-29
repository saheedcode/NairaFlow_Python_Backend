# Section D — Product requirements addendum

**Status: Approved by the project owner for implementation from the supplied
backend prompts and visible KYC/wallet code. This is not a replacement for the
missing original PRD. Approval does not authorize live-money operation or
unverified provider/bank support.**

## Product goal and scope

NairaFlow is an NGN wallet and payments backend for customers and merchants,
with audited operations for administrators and staff. The backend—not the
frontend or a client request—is authoritative for balances, limits, provider
results, permissions, and transaction state.

In scope: registration/authentication, KYC tiers and limits, wallet and ledger,
funding, wallet transfers, supported bank transfers/payouts, merchant flows,
notifications/email, media handling, admin operations, commission accounting,
reconciliation, and deployment.

Out of scope unless separately approved: frontend screens, lending/credit,
multi-currency, unsupported provider products, production movement of real
funds before provider/compliance approval, and regulatory filings beyond the
approved first-phase requirements.

## Users and permissions

Proposed roles include customer, merchant, agent, admin, ops, compliance, and
cashier. Each role receives only the minimum permissions specified by an
approved permission matrix. Sensitive admin reads/writes are audited.

Roles and their permission matrix must be configured before production access
to sensitive operations. Until then, sensitive operations fail closed.

## Money and accounting requirements

- NGN money is integer kobo.
- Every movement is a balanced, immutable double-entry ledger posting.
- Wallet and commission balances are derived from ledger-backed records and
  reconciled; no success-shaped fallback or unbalanced cached balance.
- Reversals are compensating entries; original ledger rows are never edited or
  deleted.
- Provider calls happen outside database transactions. Unknown outcomes remain
  pending/processing and are resolved by verification.
- Idempotency and unique provider/business references prevent duplicate credit
  or payout.

## Customer wallet funding and transfers

Customers may fund wallets only through an approved provider flow and verified
server-side event/transaction result. Wallet-to-wallet transfers require
ownership, sufficient funds, KYC/limit checks, quotes where fees apply,
idempotency, ledger posting, receipts, and notification. A client cannot mark a
funding or transfer as successful.

## Customer withdrawals to banks

Customers should be able to request payouts to their own verified beneficiary
accounts at banks supported by the configured, approved provider. OPay, GTBank,
and other banks are supported only if current provider documentation and live
account-resolution/transfer checks confirm support.

Before payout: resolve and verify the beneficiary, mask account details,
validate ownership/KYC/limits/balance/fees, and obtain an idempotency key.
Reserve funds in the ledger, initiate transfer after commit, and expose
processing until verified. A definitive failure releases funds once; unknown
provider outcomes are verified rather than blindly retried.

Customer payout beneficiaries must belong to the requesting customer. Fees,
limits, quote/cancel behavior, destination support, and provider selection
remain operational configuration/release gates; no payout is enabled until
they are approved and tested.

## Admin earnings and withdrawals

The admin earnings view represents commission/platform earnings, not customer
wallet balances. It distinguishes pending, settled, available, in-flight, and
withdrawn amounts. Admin payout is limited to verified beneficiary accounts
and settled available earnings. It requires role checks, step-up authentication,
audit history, idempotency, and an approved dual-control threshold. Failure
restores availability exactly once.

Earning-recognition/settlement rules, authorized roles, approval threshold,
and withdrawal limits must be set before admin withdrawals are enabled.

## Provider integrations

Use Paystack only for products enabled on the account and supported by its
current official API. Verify webhook signatures and transaction/transfer status
server-side. Use Brevo for transactional email, Google for verified OAuth,
Cloudinary for signed uploads, and an approved identity provider for KYC. Each
provider must have sandbox tests, documented credentials, retry/timeout
behavior, and a production approval checklist. Provider credentials previously
shared in chat must be rotated before use.

## Data protection and operations

Secrets are environment-only and never logged or returned. Sensitive identity
data is encrypted, minimized, masked, and access-audited. MySQL 8.0.16+ uses
utf8mb4, strict SQL mode, and READ COMMITTED. Redis-compatible storage backs
cache and Celery. Health/readiness checks report real dependency state.
Migrations, backups, rollback, incident response, key rotation, reconciliation,
and alerting are documented.

## Release gates

No live-money release until:

- The complete source and approved Sections A/D are present.
- MySQL migrations, Redis/Celery connectivity, production checks, and all
  applicable tests pass in staging.
- Ledger invariants, race/idempotency behavior, verified webhooks, payout
  success/failure/unknown paths, and recovery have passing tests.
- Provider accounts, payout features, callback/webhook URLs, sender domains,
  legal/compliance approvals, monitoring, backups, and rollback are confirmed.
- The final report lists what was tested, what was not, and all remaining risks.

