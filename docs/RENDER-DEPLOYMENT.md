# Render deployment

The backend and frontend have separate Render Blueprints:

- Backend: [`render.yaml`](../render.yaml)
- Frontend: `render.yaml` in the frontend project root

Both project folders currently need to be pushed to GitHub before Render can
build them. Keep them as separate repositories, or place both in a monorepo
and adjust the service root directories. Never commit `.env`, `.env.*.local`,
provider credentials, or database URLs.

## Database and service requirements

The backend supports PostgreSQL and MySQL/MariaDB. The recommended Render
deployment uses a Render PostgreSQL database: set `DATABASE_URL` to the
database's internal or external PostgreSQL connection URL. For an external
database, confirm its TLS requirements and allow Render's outbound IP ranges
if it uses an IP allowlist.

The backend Blueprint creates a private Render Key Value service and wires
`REDIS_URL` to its **internal** connection URL.
The database URL, Redis URL, Brevo API key, sender address, and Google client ID
are supplied as environment variables in Render; do not put their values in
this repository. `GOOGLE_CLIENT_ID` in the backend and `VITE_GOOGLE_CLIENT_ID`
in the frontend must be the same OAuth web client ID.

The example service names imply these origins:

- API: `https://nairaflow-api.onrender.com`
- Frontend: `https://nairaflow-web.onrender.com`

If Render assigns different subdomains, update `ALLOWED_HOSTS`,
`CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, and `FRONTEND_URL` on the API;
also update `VITE_API_URL` on the frontend and redeploy it.

## Deploy order

1. Push each project folder to its own GitHub repository (or configure one
   monorepo with the correct root directories).
2. In Render, create a Blueprint from the backend repository and apply its
   `render.yaml`. Provide `SECRET_KEY`, `DATABASE_URL`, `GOOGLE_CLIENT_ID`,
   `BREVO_API_KEY`, and `BREVO_SENDER_EMAIL` when prompted. Generate the
   Django secret locally with
   `python -c "import secrets; print(secrets.token_urlsafe(64))"` and paste it
   directly into Render; never commit or share it.
3. Confirm the API health check succeeds before deploying the frontend.
4. Create a Blueprint from the frontend repository and apply its `render.yaml`.
   Set `VITE_GOOGLE_CLIENT_ID` to the same web client ID. Because Vite embeds
   `VITE_*` values at build time, redeploy after changing them.
5. In Google Cloud Console, allow the deployed frontend origin as an authorized
   JavaScript origin. This ID-token flow does not use a client secret or
   redirect URI.
6. Test `/healthz/`, `/readyz/`, then complete a real Google sign-in in the
   deployed frontend.

## Initial admin on the free plan

Render Free web services do not provide Shell access. To create the first
admin, add these temporary environment variables to the backend service:

- `BOOTSTRAP_ADMIN_EMAIL`: an email address you control
- `BOOTSTRAP_ADMIN_FULL_NAME`: the admin's name
- `BOOTSTRAP_ADMIN_PASSWORD`: a unique strong password

Save the variables to trigger a deploy. After migrations, startup creates the
superuser if no account with that email exists. Confirm the startup log reports
success, then remove all three variables and redeploy. The admin account
remains in the database; the bootstrap command does not change existing users.
Sign in at `/admin/` on the deployed API. Never commit these values or share
them in chat.

## Demo-tier warning

Both Blueprints use Render's free tier for testing. Free web services can spin
down when idle, and free Key Value has limited capacity and no persistence.
This is not suitable for a production financial service. The API command runs
migrations at startup because Render's free plan does not support a pre-deploy
command; do not scale it to multiple instances. For production, use paid
services and move the database migration command to Render's pre-deploy command.
