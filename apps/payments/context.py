from contextvars import ContextVar

_actor = ContextVar("nairaflow_rule_actor", default=None)


def get_actor():
    return _actor.get()


def set_actor(actor):
    return _actor.set(actor)


def reset_actor(token):
    _actor.reset(token)
