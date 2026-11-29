.PHONY: install run migrate test lint fmt check up down shell
install:; pip install -r requirements/dev.txt
run:; python manage.py runserver
migrate:; python manage.py migrate
test:; pytest
lint:; ruff check . && black --check .
fmt:; ruff check --fix . && black .
check:; python manage.py check && python manage.py makemigrations --check --dry-run
up:; docker compose up --build
down:; docker compose down
shell:; python manage.py shell
