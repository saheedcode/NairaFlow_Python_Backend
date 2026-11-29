import os

from celery import Celery

from config.env import default_settings_module

os.environ.setdefault("DJANGO_SETTINGS_MODULE", default_settings_module())

app = Celery("nairaflow")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

from config.beat_schedule import BEAT_SCHEDULE  # noqa: E402

app.conf.beat_schedule = BEAT_SCHEDULE
