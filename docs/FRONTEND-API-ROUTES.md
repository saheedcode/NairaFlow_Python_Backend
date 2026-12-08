# NairaFlow frontend API route reference

This document describes routes currently implemented by this backend. It is
intended to keep the frontend aligned with the actual Django API, not planned
features in product drafts. Verify changes against Django routes, serializers,
and the generated OpenAPI schema.

## Base URL and conventions

- API prefix: `/api/v1/`
- Production backend origin: `https://nairaflow-python-backend-2.onrender.com`    https://nairaflow-python-backend-2.onrender.com/api/docs/
- Production API base URL: `https://nairaflow-python-backend-2.onrender.com/api/v1/`
- The configured production frontend origin is `https://naira-flow-frontend-p8a1.vercel.app`.
  The deployed frontend origin must match the backend's `CORS_ALLOWED_ORIGINS`.
- Local Vite setup: use the frontend dev server as `VITE_API_URL`; its `/api`
  proxy forwards requests to Django. Do not append `/api/v1` to `VITE_API_URL`.
- In production, set the frontend's `VITE_API_URL` to the backend origin only
  (`https://nairaflow-python-backend-2.onrender.com`), without a path or trailing
  slash. The deployed frontend appends `/api/v1/` itself.
- Before frontend testing, verify
  `https://nairaflow-python-backend-2.onrender.com/healthz/` returns `200`.
- JSON requests use `Content-Type: application/json`.
- Authenticated requests use `Authorization: Bearer <access-token>`.
- Money amounts are integer kobo. Do not calculate fees, balances, or statuses
  as authoritative frontend values.
- DRF currently returns its normal field-error or `detail` response shapes;
  there is no configured common Section A error envelope.
- Wallet transactions use page-number pagination (`count`, `next`, `previous`,
  `results`). Payout history uses cursor pagination (`next`, `previous`,
  `results`).
- Where specified, send an `Idempotency-Key` header. Payout keys must be
  8-128 characters using letters, digits, `.`, `_`, `:`, or `-`.

The route registrations live in [`config/urls.py`](../config/urls.py) and the
app URL modules linked below.

Example login request from a browser:

```js
const apiBaseUrl = "https://nairaflow-python-backend-2.onrender.com/api/v1/";

const response = await fetch(`${apiBaseUrl}auth/login/`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ email, password }),
});

const data = await response.json();
```

Check `response.ok` before treating the request as successful. For errors,
display `data.detail` or the field errors returned by the backend. The login
response contains `access` and `refresh` tokens. Keep tokens in memory, attach
the access token as a Bearer token to protected requests, and follow the
rotation/logout behavior in the Authentication section. Never put server
secrets (for example, payment-provider keys) in frontend environment variables.

## Authentication

All eight routes are under `/api/v1/auth/`.

| Method and path | Access | Request | Response / notes |
|---|---|---|---|
| `POST auth/register/` | Public | `{ "email", "phone", "full_name", "password", "password_confirm" }` | `201`: `{ "user": PublicUser, "access": string, "refresh": string }`. Registration always creates a customer account. |
| `POST auth/login/` | Public | `{ "email", "password" }` | `200`: `{ "access": string, "refresh": string }`. Login uses email, not `identifier` or phone. Call `auth/me/` to get the user. |
| `POST auth/google/` | Public | `{ "id_token": string }` | `200`: `{ "user": PublicUser, "access": string, "refresh": string }`. Google Identity Services obtains the ID token in the browser; the backend verifies its signature, issuer, expiry, and audience against `GOOGLE_CLIENT_ID`, and requires a verified email. New accounts are customers only. A matching existing email is linked only when it has no other Google subject; otherwise returns `409`. Throttled to 10 requests/minute. |
| `POST auth/refresh/` | Public | `{ "refresh": string }` | `200`: rotated `{ "access": string, "refresh": string }`. Send the refresh token in JSON; this endpoint does not read it from a cookie. |
| `POST auth/logout/` | Bearer access token | `{ "refresh": string }` | `204` with no body. The refresh token must belong to the authenticated user and is blacklisted. |
| `GET auth/me/` | Bearer access token | None | `200`: `PublicUser`. |
| `POST auth/password-reset/` | Public | `{ "email": string }` | `202`: generic response whether or not an account exists. Sends a reset link for an active account. Throttled to 5 requests/hour. |
| `POST auth/password-reset/confirm/` | Public | `{ "uid": string, "token": string, "password": string, "password_confirm": string }` | `200`: `{ "detail", "user": PublicUser, "access": string, "refresh": string }`. Reset link expires after one hour and is single-use. Existing refresh tokens are blacklisted; the response contains a fresh token pair for immediate sign-in. |

`PublicUser` is:

```json
{
  "id": 1,
  "email": "user@example.test",
  "phone": "2348000000000",
  "full_name": "Example User",
  "role": "customer"
}
```

The user roles defined by the backend are `customer`, `merchant`, `agent`,
`admin`, `ops`, `compliance`, `support`, and `cashier`. The frontend must not
let a client-supplied role grant permissions.

Implementation: [`apps/accounts/urls.py`](../apps/accounts/urls.py),
[`apps/accounts/serializers.py`](../apps/accounts/serializers.py), and
[`apps/accounts/views.py`](../apps/accounts/views.py). Reset links point to
`{FRONTEND_URL}/reset-password?uid=...&token=...`. Local development defaults
to console email; production sends via Brevo. Set the same OAuth web client ID
as backend `GOOGLE_CLIENT_ID` and frontend `VITE_GOOGLE_CLIENT_ID`. The Google
client secret and callback URL are not used in this ID-token flow and must not
be sent to the browser.

## Wallet and transaction history

All routes require a bearer access token.

| Method and path | Request/query | Response / notes |
|---|---|---|
| `GET wallet/` | None | Wallet summary: `balance_kobo`, `balance_naira`, `currency`, `status`, `tier`, `daily_outflow_kobo`, `remaining_daily_limit_kobo`, and `limits`. `limits` contains `daily_limit_kobo`, `max_balance_kobo`, and `per_transaction_kobo` (nullable where unlimited). |
| `GET wallet/transactions/` | Optional `page`, `page_size` (default 20, maximum 100), `direction` (`in`/`out`), `type`, `status` (`successful`/`reversed`), `date_from`, `date_to` (`YYYY-MM-DD`). | Paginated `results`. Each row includes `id`, `reference`, `type`, `direction`, `amount_kobo`, `amount_naira`, `balance_after_kobo`, `balance_after_naira`, `description`, `status`, and `created_at`. |
| `GET wallet/statement/` | Required `date_from` and `date_to` (`YYYY-MM-DD`); optional `export=csv`. | JSON statement has date range, opening/closing balances, totals, count, and `lines`. `export=csv` returns a CSV download. Maximum 5,000 lines; date span must be less than 365 days. |

The wallet summary and transaction routes are read-only. There is no separate
`transactions/` list/detail API, wallet funding-account API, or funding-history
API currently registered.

Implementation: [`apps/wallets/urls.py`](../apps/wallets/urls.py),
[`apps/wallets/views.py`](../apps/wallets/views.py), and
[`apps/wallets/serializers.py`](../apps/wallets/serializers.py).

## KYC status

| Method and path | Access | Request | Response / notes |
|---|---|---|---|
| `GET /api/v1/kyc/status/` | Bearer access token | None | `tier`, `tier_name`, `status`, `verification`, `limits`, `daily_outflow`, `remaining_daily_limit`, and `next_tier`. Each money value is `{ "kobo": integer-or-null, "naira": string-or-null }`; `next_tier` may be `null`. |

This is a status/read route only. No KYC submission, document-upload, or review
route is currently registered.

Implementation: [`apps/kyc/urls.py`](../apps/kyc/urls.py) and
[`apps/kyc/views.py`](../apps/kyc/views.py).

## Bank payout and beneficiary routes

These are bank-withdrawal APIs, not general wallet-to-wallet transfers or bill
payments. All routes below require a bearer access token unless noted. Bank
data and beneficiary account resolution depend on configured Paystack access.

| Method and path | Access | Request/query | Response / notes |
|---|---|---|---|
| `GET bank/banks/` | Authenticated user | None | Array of `{ "code", "name" }`. Provider/configuration failures may make the route unavailable. |
| `GET bank/beneficiaries/` | Authenticated customer | None | Array of that customer's beneficiaries. |
| `POST bank/beneficiaries/` | Authenticated customer | Header `Idempotency-Key`; JSON `{ "bank_code": string, "account_number": "10 digits" }` | `201` or `202`: `{ "state", "beneficiary", "resolved_account_name" }`. The raw account number is not returned or stored. A new beneficiary is `pending_review`; it must become `active` before withdrawal. |
| `POST bank/beneficiaries/{id}/review/` | Staff user with `compliance` role | `{ "decision": "active" or "rejected", "reason": string }` | Returns the updated beneficiary. Customer beneficiary approval requires verified KYC. This is an operations route, not a customer screen. |

Beneficiary objects contain `id`, `scope`, `bank_code`, `bank_name`,
`account_name_masked`, `account_last4`, `status`, `verified_at`, and
`created_at`.

## Customer wallet withdrawals

All routes require a bearer access token. A withdrawal sends funds from a
customer wallet to an active, verified bank beneficiary.

| Method and path | Request/query | Response / notes |
|---|---|---|
| `POST wallet/withdrawals/quote/` | `{ "beneficiary_id": integer, "amount_kobo": integer }` | `{ "amount_kobo", "fee_kobo", "total_debit_kobo", "currency" }`. This is a quote, not a reservation. |
| `POST wallet/withdrawals/` | Header `Idempotency-Key`; `{ "beneficiary_id": integer, "amount_kobo": integer }` | `202` with a withdrawal object. |
| `GET wallet/withdrawals/` | Optional `cursor`, `page_size` (default 20, maximum 100) | Cursor-paginated withdrawals belonging to the caller. |
| `GET wallet/withdrawals/{id}/` | None | Withdrawal detail belonging to the caller. |
| `GET wallet/withdrawals/{id}/receipt/` | None | Same JSON withdrawal representation as the detail route; it is not a PDF endpoint. |

The withdrawal representation includes `id`, `flow`, nested `beneficiary`,
`provider_reference`, `amount_kobo`, `fee_kobo`, `total_debit_kobo`,
`provider_fee_kobo`, `state`, `status_code`, `approved_at`, `created_at`,
`updated_at`, and `completed_at`. States include `initiated`,
`pending_approval`, `processing`, `needs_review`, `successful`, `failed`, and
`reversed`. Only display a final result when the backend returns it.

## Admin earnings and withdrawals

All routes require a bearer access token and an active staff account with the
`admin` role.

| Method and path | Request/query | Response / notes |
|---|---|---|
| `GET admin/earnings/` | None | `{ "settled_kobo", "available_kobo", "pending_kobo", "withdrawn_kobo", "in_flight_kobo" }`. This is the summary route; there is no `admin/earnings/summary/` route. |
| `GET admin/earnings/beneficiaries/` | None | Array of the caller's admin-earnings beneficiaries. |
| `POST admin/earnings/beneficiaries/` | Header `Idempotency-Key`; `{ "bank_code", "account_number", "step_up_password" }` | `201` or `202` provision result. Admin password step-up must be configured; otherwise this is intentionally unavailable. |
| `GET admin/earnings/withdrawals/` | Optional `cursor`, `page_size` | Cursor-paginated withdrawals belonging to the admin caller. |
| `POST admin/earnings/withdrawals/` | Header `Idempotency-Key`; `{ "beneficiary_id", "amount_kobo", "step_up_password" }` | `202` with a withdrawal. Step-up and a positive dual-approval threshold must be configured. |
| `GET admin/earnings/withdrawals/{id}/` | None | Withdrawal detail belonging to the admin caller. |
| `POST admin/earnings/withdrawals/{id}/approve/` | `{ "step_up_password" }` | `202` with the updated withdrawal. Must be approved by a second administrator. |
| `POST admin/earnings/withdrawals/{id}/reject/` | `{ "step_up_password", "reason" }` | Updated withdrawal. Must be rejected by a second administrator. |

Admin password step-up and the dual-approval threshold are not configured by
default. The frontend must display a clear unavailable/error state rather than
pretend admin payout actions succeeded.

## Health and API documentation

These are not under `/api/v1/`.

| Method and path | Access | Response / notes |
|---|---|---|
| `GET /healthz/` | Public | Liveness check for database and cache. Returns `200` when healthy, otherwise `503`. |
| `GET /readyz/` | Public | Readiness check for database, migrations, cache, and optional provider check. Returns `200` or `503`. |
| `GET /api/schema/` | Staff only; only when `API_DOCS_ENABLED` | OpenAPI schema. |
| `GET /api/docs/` | Staff only; only when `API_DOCS_ENABLED` | Swagger UI. |

The Paystack callback `POST /api/v1/webhooks/paystack/` is a provider-to-server
webhook, authenticated by Paystack signature validation. It is **not** a
frontend route and must never be called by browser code.

## Frontend paths that are not implemented

Do not call these paths or show successful flows for them until the backend
adds and documents the required APIs:

- Email verification, profile update, and other account-management mutations.
- Wallet funding accounts, funding history, and wallet-to-wallet transfers.
- General transaction list/detail routes outside `wallet/transactions/`.
- Bank account resolution/health endpoints separate from beneficiary
  provisioning.
- Airtime, data, bill payments, media signing/uploads, notifications, and
  disputes.
- Merchant stores, cashier tools, and merchant-specific APIs.
- KYC submission/review APIs.
- Admin commission history/settings, generic `admin/withdrawals/`,
  `admin/beneficiaries/`, `admin/reconcile/`, audit-log, rules, AML, or route
  health APIs.

The payout reconciliation worker is an internal scheduled task, not a
user-facing reconciliation endpoint. For frontend implementation, unsupported
features should be clearly disabled or marked as unavailable; never simulate
successful financial activity.

## Current integration limitations

- The local MariaDB 13.1.2 database connection and Django migrations have been
  verified. Local health and readiness checks still return `503` while Redis
  is unavailable.
- The backend has not passed MySQL concurrency, Redis/Celery, or Paystack
  sandbox acceptance testing. See [`BASELINE-TESTS.md`](./BASELINE-TESTS.md).
- Some financial routes intentionally fail closed until provider, fee, KYC,
  admin step-up, and approval settings are configured.
- Password-reset emails in production support either Brevo
  (`EMAIL_PROVIDER=brevo`, `BREVO_API_KEY`, and `BREVO_SENDER_EMAIL`; the sender
  must be verified) or low-volume Gmail SMTP (`EMAIL_PROVIDER=gmail`,
  `GMAIL_SMTP_USER`, and `GMAIL_APP_PASSWORD`).
  Configure `FRONTEND_URL` to the frontend origin; local development defaults
  to console output unless Brevo is explicitly enabled.


Implement the frontend against docs/FRONTEND-API-ROUTES.md as the backend contract.

Password reset:
- “Forgot password” submits POST /api/v1/auth/password-reset/ with { "email" }.
- Show the same generic confirmation for any email; do not reveal whether an account exists.
- Add a reset form that reads uid and token from /reset-password?uid=...&token=...
- Submit POST /api/v1/auth/password-reset/confirm/ with
  { "uid", "token", "password", "password_confirm" }.
- Show backend validation errors. On success, replace the current in-memory token pair with the returned `access` and `refresh`, update the user from the response, and sign the user in without another login step.

Also align existing auth with the guide: login uses email/password; registration includes password_confirm; refresh and logout send the refresh token in JSON. Keep tokens in memory, handle refresh-token rotation, and never store tokens in browser storage.

Do not invent unsupported APIs or simulate success. Add focused tests and run the frontend test suite, lint, and production build. Do not send real financial transactions or expose environment secrets.
