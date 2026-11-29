"""Audit trail + cache invalidation for every rule change (Part 20).

Signals (not model.save overrides alone) so that queryset.delete() and admin bulk actions are covered too.
The RuleChangeLog row is written inside the same transaction as the change: both commit or neither does.
"""

from __future__ import annotations

import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save

from .cache import bump_version
from .context import get_actor
from .models import FeeRule, LimitRule, ProviderSetting, RuleChangeLog, SystemSetting

RULE_MODELS = (FeeRule, LimitRule, ProviderSetting, SystemSetting)
_NOISE = {"created_at", "updated_at"}  # timestamps change on every save and are not "rule values"


def snapshot(obj) -> dict:
    data = {f.name: f.value_from_object(obj) for f in obj._meta.concrete_fields if f.name not in _NOISE}
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def _invalidate(group: str) -> None:
    bump_version(group)  # now: so this transaction's own readers see fresh data
    transaction.on_commit(lambda: bump_version(group))  # again after commit: drops anything cached mid-transaction


def _log(instance, action, old, new):
    RuleChangeLog.objects.create(
        model_label=instance._meta.label_lower,
        object_id=str(instance.pk),
        object_repr=str(instance)[:255],
        action=action,
        actor=get_actor(),
        old_value=old,
        new_value=new,
    )


def _pre_save(sender, instance, raw=False, **kwargs):
    if raw:
        return
    instance._rule_before = None
    if not instance._state.adding:
        previous = sender._base_manager.filter(pk=instance.pk).first()
        instance._rule_before = snapshot(previous) if previous else None


def _post_save(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    before = getattr(instance, "_rule_before", None)
    after = snapshot(instance)
    if created or before is None:
        _log(instance, RuleChangeLog.Action.CREATE, None, after)
    elif before != after:  # a save that changed nothing is not a "change"
        _log(instance, RuleChangeLog.Action.UPDATE, before, after)
    _invalidate(sender.cache_group)


def _post_delete(sender, instance, **kwargs):
    _log(instance, RuleChangeLog.Action.DELETE, snapshot(instance), None)
    _invalidate(sender.cache_group)


def connect_model(model):
    """Give any AuditedRule subclass the audit trail + cache invalidation (idempotent via dispatch_uid)."""
    uid = f"payments.rules.{model._meta.label_lower}"
    pre_save.connect(_pre_save, sender=model, dispatch_uid=f"{uid}.pre_save")
    post_save.connect(_post_save, sender=model, dispatch_uid=f"{uid}.post_save")
    post_delete.connect(_post_delete, sender=model, dispatch_uid=f"{uid}.post_delete")


def connect():
    for model in RULE_MODELS:
        connect_model(model)
