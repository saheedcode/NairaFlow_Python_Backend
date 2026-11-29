# Section A — API contract

**Status: Approved by the project owner for implementation from the supplied
prompt requirements. Approval does not authorize unsupported provider claims
or live-money operation.**

This draft consolidates the supplied 20-part and 30-part prompts. Those prompts
refer to a separate API contract, but the contract itself was not supplied.
Names and shapes below are therefore proposals, not a claim about implemented
routes.

## Shared API conventions

- Versioned API prefix: `/api/v1/`.
- Currency: NGN. Money request and response fields are integer kobo; never use
  floating-point values for money.
- Authenticated user APIs use the approved access-token mechanism. Refresh
  tokens, if cookie-based, must be `HttpOnly`, `Secure` in production, and
  restricted to the auth path.
- State-changing requests that can create or move money require an
  `Idempotency-Key`. Reusing a key with a different request must be rejected.
- List responses use cursor pagination. Exact JSON envelope, error codes,
  timestamp format, page-size limits, and headers require product approval.
- Never return full bank account numbers, secrets, identity numbers, raw
  provider payloads, or another user's resources.
- A provider timeout or unknown result is `processing` until verified; it is
  not automatically a failure.

## Proposed endpoint inventory

The exact paths, payloads, status codes, and response schemas must be generated
from the approved OpenAPI schema after implementation.

| Area | Proposed operations | Access |
|---|---|---|
| Auth and profile | Register, login, refresh, logout, email verification, password reset, Google sign-in, read/update profile | Public or authenticated user as appropriate |
| Wallet | Read wallet/balance, funding-account details, funding history, transaction history, recipient resolution | Authenticated owner |
| Customer bank payouts | List provider-supported banks, resolve and submit own beneficiary for compliance review, quote and request withdrawal, read status/history/receipt | Authenticated owner; KYC and limits enforced |
| Wallet transfers | Quote and commit wallet-to-wallet transfers; read receipt/timeline | Authenticated owner |
| Bank transfers | Resolve destination, quote, initiate and verify a bank transfer where approved | Authenticated owner; provider and KYC restrictions apply |
| KYC | Read status; submit approved identity/address verification requests | Authenticated owner |
| Media | Request signed upload parameters and authorized private-asset delivery links | Authenticated owner or authorized staff |
| Notifications | List, mark one read, mark all read | Authenticated owner |
| Paystack webhooks | Receive signed provider events and acknowledge only after safe processing | Provider-to-backend only; never called directly by frontend |
| Admin earnings | Read settled/available/pending/withdrawn earnings, manage verified admin beneficiaries, request and inspect earnings withdrawals, approve/reject high-value withdrawals | Admin with configured step-up auth; dual-control and audit |
| Admin operations | Reconciliation, unmatched funding, rules, review queues, and audit endpoints | Explicitly assigned staff roles; audited |

OpenAPI schema and Swagger UI are served at `/api/schema/` and `/api/docs/` when
`API_DOCS_ENABLED` is true. They are staff-only; production disables them by
default. The generated schema is the frontend integration contract.

### Implemented payout routes

All routes below are under `/api/v1/`. Money amounts are integer kobo.
State-changing requests require an `Idempotency-Key` header.

| Method and path | Purpose/access |
|---|---|
| `GET /bank/banks/` | Authenticated; fetches current Nigerian bank codes from enabled Paystack configuration |
| `GET, POST /bank/beneficiaries/` | Customer-owned beneficiary list/provisioning; new accounts remain pending until compliance approval |
| `POST /bank/beneficiaries/{id}/review/` | Staff compliance approval/rejection with a reason |
| `POST /wallet/withdrawals/quote/` | Customer fee/total/limit/balance quote; does not reserve funds |
| `GET, POST /wallet/withdrawals/` | Customer-owned wallet payout history/create |
| `GET /wallet/withdrawals/{id}/` | Customer-owned payout status |
| `GET /wallet/withdrawals/{id}/receipt/` | Customer-owned payout receipt/status representation |
| `GET /admin/earnings/` | Admin earnings summary from ledger accounts and payout records |
| `GET, POST /admin/earnings/beneficiaries/` | Admin-owned earnings beneficiary list/provisioning |
| `GET, POST /admin/earnings/withdrawals/` | Admin earnings payout history/create |
| `GET /admin/earnings/withdrawals/{id}/` | Requester's withdrawal status |
| `POST /admin/earnings/withdrawals/{id}/approve/` | Distinct admin approval with re-authentication |
| `POST /admin/earnings/withdrawals/{id}/reject/` | Distinct admin rejection with re-authentication and reason |
| `POST /webhooks/paystack/` | Paystack-signed provider events; never called directly by the frontend |

The customer beneficiary response contains a masked account name and last four
digits only. Beneficiary provisioning does not auto-approve ownership based on
the mutable profile name; a compliance reviewer must confirm ownership after
KYC verification. The customer flow charges only a configured `FeeRule` and
requires an active provider configuration. Quotes are advisory: the withdrawal
request recalculates fee, limits, and balance before reserving funds. Admin payouts remain disabled until
`payouts.admin_step_up_method` is `password` and
`payouts.admin_dual_approval_threshold_kobo` is a positive integer in
`SystemSetting`. Customer and admin payouts are separate ledger flows.

Paystack integration reference pages: [Banks and miscellaneous endpoints](https://paystack.com/docs/api/miscellaneous/),
[Transfer recipients](https://paystack.com/docs/api/transfer-recipient/),
[Transfers](https://paystack.com/docs/api/transfer/), and
[Webhooks](https://paystack.com/docs/payments/webhooks/). Provider enablement,
supported banks, sandbox behavior, and live payout approval must still be
verified for the project's Paystack account before production.

The customer payout flow and admin earnings payout flow are separate. A customer
withdrawal must use the customer's wallet ledger account; an admin earnings
withdrawal may use only settled, available commission. Neither flow may debit
another user's funds.

## Proposed withdrawal lifecycle

`initiated -> processing -> successful | failed`; a later verified return may
transition a successful payout to `reversed`. A provider timeout/unknown result
remains `processing` pending server-side verification. Only an authoritative,
verified provider result may complete the payout.

Funds must be reserved in a payout-in-flight/suspense ledger account before the
provider transfer is initiated after commit. Definitive failure releases funds
exactly once with a compensating journal entry. Duplicate requests, callbacks,
and webhooks must never produce duplicate payouts or ledger postings.

## Provider and bank support

- Bank codes and availability come from the configured provider, not a
  hard-coded frontend list.
- OPay, GTBank, or any other institution may be shown as supported only after
  confirming current provider documentation and account-resolution/transfer
  availability in the chosen environment.
- Frontend never receives provider secret keys and never decides that a
  transaction succeeded.

## Implementation and release decisions still to be resolved

1. Exact API paths, JSON envelope, error structure, pagination response, and
   timestamp format will be finalized in the generated OpenAPI schema.
2. Customer withdrawals are limited to verified beneficiary accounts owned by
   the customer.
3. Withdrawal limits, fees, quote expiry, cancellation, and fee presentation
   must be configured and tested before enabling payouts; no unapproved
   production default will be assumed.
4. Admin earning access, request/approval roles, step-up method, limits, and
   dual-approval threshold remain release blockers until configured.
5. Provider routing and bank support remain unverified. OPay/GTBank must not be
   represented as supported until current provider capability is confirmed.
6. Google production callback/origin must be configured and verified before
   enabling production sign-in.
7. Swagger production exposure and access policy must be explicitly configured;
   production documentation remains disabled by default.

