from uuid import uuid4

from django.core.cache import cache

_VERSION_TIMEOUT = None
_ROW_TIMEOUT = 300


def _version_key(group: str) -> str:
    return f"payments:{group}:version"


def bump_version(group: str) -> str:
    key = _version_key(group)
    version = uuid4().hex
    cache.set(key, version, timeout=_VERSION_TIMEOUT)
    return version


def cached_rows(group: str, loader):
    version_key = _version_key(group)
    version = cache.get(version_key)
    if version is None:
        version = uuid4().hex
        if not cache.add(version_key, version, timeout=_VERSION_TIMEOUT):
            version = cache.get(version_key)
            if version is None:
                version = uuid4().hex
                cache.set(version_key, version, timeout=_VERSION_TIMEOUT)
    key = f"payments:{group}:rows:{version}"
    value = cache.get(key)
    if value is None:
        value = loader()
        cache.set(key, value, timeout=_ROW_TIMEOUT)
    return value
