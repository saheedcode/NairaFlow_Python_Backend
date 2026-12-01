#!/bin/sh
set -eu

python manage.py migrate --noinput
if [ -n "${BOOTSTRAP_ADMIN_EMAIL:-}" ]; then
	python manage.py bootstrap_admin
fi
exec gunicorn config.wsgi:application -c gunicorn.conf.py
