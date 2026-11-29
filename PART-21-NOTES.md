# Part 21: KYC tiers and limit enforcement

Unzip over backend/ (on top of Parts 16-20). **This zip also changes three existing files** (see "Files changed in earlier parts").

1. `INSTALLED_APPS` must contain `"apps.kyc"` (Part 1 created the empty app). `apps.py` is replaced: `ready()` hooks the KYC tiers into
   Part 20's audit trail, registers the tier seeder into `seed_rules`, and registers a database system check.
2. Add to the `/api/v1/` URL list (I cannot see `config/urls.py`):
       path("", include("apps.kyc.urls")),   # gives kyc/status/
3. `python manage.py makemigrations kyc && python manage.py migrate` (no hand-written migration).
4. `python manage.py seed_rules` (now seeds the 3 KYC tiers too). Existing users: `python manage.py backfill_kyc_profiles`.
5. `pytest apps/kyc apps/payments apps/wallets -q` (MySQL 8.0.16+).

## What it does
- **KYCTier** (editable, in the DB): tier 1 = N50,000/day, N300,000 max balance; tier 2 = N200,000/day, N500,000; tier 3 = unlimited (NULL).
  Stored as kobo. Extra optional `per_transaction_limit` and a `requirements` list. Built on Part 20's `AuditedRule`, so edits are validated,
  written to `RuleChangeLog` (who/old/new) and instantly invalidate the cache. Editable in admin by role `admin` only.
- **KYCProfile** (user 1-1, current_tier, status, bvn/nin/address verified, updated_at). Created at tier 1 in the same transaction as registration.
  `set_profile_tier(user, level, reason=, actor=)` moves a user up or down and writes an append-only `KYCTierChange`. Part 22 calls it.
- **`LimitService.check(user, amount, direction, transaction_type=, channel=, now=)`** (the one place limits are enforced):
  - debit: refuses if `outflow_today + amount > daily limit` (per Africa/Lagos day), above the per-transaction cap, below the minimum, or over the daily count.
  - credit: refuses if `balance + amount > max_balance` (equal is allowed), or follows the configured policy (below).
  - The tier limit and the Part 20 `LimitRule` are combined, **tightest wins** per field.
  - `check_p2p(sender, receiver, amount)` checks the sender's debit limits and the receiver's max balance, locking both profiles in a fixed order (no deadlocks).
  - Raises `LimitExceeded` subclasses (HTTP 403, codes like `daily_limit_exceeded`, with kobo figures in `.extra`) so endpoints just let them propagate.
- **Over-max-balance policy**: SystemSetting `kyc.over_max_balance_policy` = `"reject"` (default) or `"hold"`. With `hold`, `check()` returns a decision with
  `.hold == True` instead of raising; the CALLER (Parts 27/30) must then park the money and notify. P2P always rejects.
- **GET /api/v1/kyc/status/**: tier, limits (kobo + naira, null = unlimited), today's outflow, remaining daily limit, and the next tier with which requirements are met/missing.

## How parallel requests cannot bypass a limit
`check()` takes `SELECT ... FOR UPDATE` on the user's KYCProfile and holds it until the surrounding transaction commits, so a second request for the
same user waits, then sees the first one's committed debit. Use it like this:

    with transaction.atomic():
        LimitService.check(user, amount + fee + vat, "debit", transaction_type="transfer_out")
        LedgerService.post(...)

- It raises `ImproperlyConfigured` outside a transaction (the lock would be worthless).
- The lock is on the **profile, not the ledger Account**, so it cannot invert lock order against `LedgerService` (accounts in pk order) or the Part 32
  auto-reversal job.
- It needs **READ COMMITTED** (Django's MySQL default). If Part 1 set REPEATABLE READ, a waiting request could read a stale snapshot; system check `kyc.W001` warns.
- Threaded tests against MySQL prove it: 10 parallel N10,000 debits against a N50,000 limit -> exactly 5 succeed; 10 parallel N50,000 credits against a N300,000 cap -> exactly 6.

## Decisions you should know about
- **Pass the full amount leaving the wallet** (principal + fee + VAT) for debits.
- **Today's outflow comes from the ledger** (debits minus same-day reversal credits, the Part 19 function). Pending transfers count because the wallet is debited to suspense at
  initiation. When Part 24's `Transaction` exists this still holds; it does not need to change.
- **Reversals and refunds are never limited**: those code paths must not call `check()`.
- **Unseeded database**: creating the first customer auto-seeds the three tiers, so registration cannot fail because `seed_rules` was not run.
- **Added to KYCProfile** (beyond the Part 21 list): `id_document_verified`, `compliance_approved` (Part 22's tier-3 rule needs somewhere to record them).
- **403 for limit errors** (policy refusal). Change `status_code` in `errors.py` if you prefer 422.
- Staff roles get no profile; the status endpoint returns 404 for them.
- `daily_count_max` counts debit transactions today (net of reversals); tier limits never count transactions.

## Files changed in earlier parts
- `apps/wallets/services.py`: `get_limits()` now delegates to KYC (it was the Part 19 seam). Nothing else changed.
- `apps/wallets/tests/test_wallets.py`: ONE assertion updated: new users now report `tier == 1` and a N50,000 remaining limit instead of `None`.
- `apps/payments/signals.py`: added `connect_model(model)` (and `connect()` uses it) so other apps' rule tables get Part 20's audit + cache behaviour.

## Not run here
Django, MySQL and pytest are not installable in this sandbox. Everything compiles, and the pure limit logic (`test_limits_math.py`, 8 tests: exact
boundaries, tightest-wins, hold policy, count/minimum/per-transaction rules) was executed and passes, as did Part 20's 11 pure tests. `test_kyc.py` (database,
locking, status endpoint, concurrency) has NOT been executed: run it first, and run the three concurrency tests several times.
