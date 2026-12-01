# NairaFlow Backend

NairaFlow Backend is a Django REST API for the NairaFlow application. It provides account and authentication endpoints, wallet services, KYC status, and payouts. Background work is handled by Celery with Redis.

## Technology

- Python 3.12 and Django 5.2
- Django REST Framework with JWT authentication
- MySQL or PostgreSQL
- Redis and Celery for background jobs
- Docker Compose for local services

## Getting started

### Requirements

- Docker Desktop with Docker Compose, or Python 3.12 with a configured database and Redis
- Git

### Run with Docker Compose

1. Create a local `.env` file using `.env.example` as a reference. Set a development `SECRET_KEY` and local-only service credentials. Keep `.env` local; never commit credentials or production connection strings.

2. Start the API and its supporting services:

   ```powershell
   docker compose up --build
   ```

The API is available at `http://localhost:8000`. Compose starts MySQL, Redis, the API, a Celery worker, and Celery beat. The API container runs database migrations at startup.

### Run the Django development server

Install the development dependencies and configure `.env` with connection details for a reachable database and Redis instance:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements/dev.txt
python manage.py migrate
python manage.py runserver
```

## API

- `GET /healthz/` - basic health check
- `GET /readyz/` - readiness check
- `/api/v1/` - versioned API routes
- `/admin/` - Django admin

The API route guide, including authentication and frontend integration details, is in [docs/FRONTEND-API-ROUTES.md](docs/FRONTEND-API-ROUTES.md). Local API documentation can be enabled with `API_DOCS_ENABLED`; it is disabled by default in production and requires staff authentication.

## Development

```powershell
python manage.py test
pytest
ruff check .
black --check .
python manage.py check
python manage.py makemigrations --check --dry-run
```

Equivalent Makefile targets include `make test`, `make lint`, and `make check`.

Background-job details are in [docs/BACKGROUND-JOBS.md](docs/BACKGROUND-JOBS.md). For Render setup and deployment requirements, see [docs/RENDER-DEPLOYMENT.md](docs/RENDER-DEPLOYMENT.md).

## Configuration and security

Local settings are selected by default. Set `DJANGO_ENV=production` to use production settings. Configure secrets and service connections through environment variables; do not commit `.env` files, API keys, signing keys, or database URLs.
