"""Celery beat schedule. Empty until the jobs exist; each later part adds its entry here.

Planned (Part -> job): 5 send_outbox | 8 cleanup_idempotency | 13 ensure_virtual_accounts | 17 expire_quotes |
19 settle_commissions | 20 auto_reverse_stuck | 21 refresh_banks | 28 reconcile_payments, verify_ledger, purge_webhooks.
Example entry:
    "send-outbox": {"task": "apps.notifications.tasks.send_outbox", "schedule": 30.0},
"""

BEAT_SCHEDULE: dict = {
    "reconcile-payouts": {
        "task": "apps.payouts.tasks.reconcile_payouts",
        "schedule": 60.0,
    },
}
