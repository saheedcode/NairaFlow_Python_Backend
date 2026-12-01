#!/bin/sh
set -eu

python manage.py migrate --noinput
exec gunicorn config.wsgi:application -c gunicorn.conf.py
