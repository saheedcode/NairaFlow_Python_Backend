import os


def default_settings_module() -> str:
    """DJANGO_SETTINGS_MODULE wins; otherwise DJANGO_ENV=production selects production, anything else local."""
    explicit = os.environ.get("DJANGO_SETTINGS_MODULE")
    if explicit:
        return explicit
    return "config.settings.production" if os.environ.get("DJANGO_ENV", "local").lower() == "production" else "config.settings.local"
