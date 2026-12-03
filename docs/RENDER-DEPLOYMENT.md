# Render deployment

The backend is deployed on Render; the frontend is deployed separately on Vercel:

- Backend: [`render.yaml`](../render.yaml)
- Frontend: `https://naira-flow-frontend-p8a1.vercel.app`

The source repositories can be separate or part of a monorepo; configure each
platform's project root to the appropriate folder. Never commit `.env`,
`.env.*.local`, provider credentials, or database URLs.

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

Current deployment origins:

- API: `https://nairaflow-python-backend-2.onrender.com`
- Frontend: `https://naira-flow-frontend-p8a1.vercel.app`

If the frontend uses a different Vercel domain or custom domain, update
`CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, and `FRONTEND_URL` on the API;
also update `VITE_API_URL` on Vercel and redeploy it. `ALLOWED_HOSTS` must list
the API's hostname, not the frontend hostname.

## Deploy order

1. Push the backend and frontend to GitHub (separate repositories or a
   monorepo with the correct root directories).
2. In Render, create a Blueprint from the backend repository and apply its
   `render.yaml`. Provide `SECRET_KEY`, `DATABASE_URL`, `GOOGLE_CLIENT_ID`,
   `BREVO_API_KEY`, and `BREVO_SENDER_EMAIL` when prompted. Add and verify the
   sender in Brevo before using it. Generate the Django secret locally with
   `python -c "import secrets; print(secrets.token_urlsafe(64))"` and paste it
   directly into Render; never commit or share it.
3. Confirm the API health check succeeds before deploying the frontend.
4. In Vercel, import the frontend repository (or set its monorepo root
   directory), set `VITE_API_URL` to the API's complete `/api/v1/` base URL, and
   set `VITE_GOOGLE_CLIENT_ID` to the same web client ID as the backend.
   Because Vite embeds `VITE_*` values at build time, redeploy after changing
   them.
5. In Google Cloud Console, allow the deployed frontend origin as an authorized
   JavaScript origin. This ID-token flow does not use a client secret or
   redirect URI.

For low-volume Gmail SMTP instead, set `EMAIL_PROVIDER=gmail` and provide
`GMAIL_SMTP_USER` and `GMAIL_APP_PASSWORD` in Render's environment settings.
Gmail SMTP requires a Google App Password and is subject to Google's sending
limits and account policies.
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
