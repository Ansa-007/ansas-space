# Ansa'sSpace
**Think Before You Click.** A Flask-based phishing-awareness simulation platform for authorized internal security training.

## Features
- Admin login with Werkzeug password hashing and Flask sessions.
- Employee directory with manual entry and CSV import (`name,email` headers).
- Campaign creation, immediate sending, and scheduled sending.
- Per-recipient opaque tracking tokens; open pixel and click event tracking.
- Dashboard and downloadable campaign CSV report.
- Dockerfile and GitHub Actions CI workflow.

## Safety and privacy
Use only with written authorization and recipients who are in scope for your organization's awareness program. This application is for controlled simulations, not credential harvesting. It does not ask for, collect, or store passwords. The click destination is an educational page. Open tracking is inherently approximate because email clients may block or proxy images. Inform employees according to your organization's policy and applicable law. Use a dedicated sender domain and follow your email provider's acceptable-use rules.

## Local setup
1. Install Python 3.12.
2. Create a virtual environment: `python -m venv .venv` and activate it.
3. Install dependencies: `pip install -r requirements.txt`.
4. Copy `.env.example` to `.env`; set a strong `SECRET_KEY`, `ADMIN_USERNAME`, and `ADMIN_PASSWORD`.
5. Configure SMTP credentials only when ready to send to your authorized test group.
6. Run: `python app.py`; open `http://127.0.0.1:5000`.

The initial admin account is created from `ADMIN_USERNAME` and `ADMIN_PASSWORD` when the database is first initialized. Change the example credentials before deployment.

## Docker
```bash
cp .env.example .env
# Edit .env with strong secrets and approved SMTP settings.
docker build -t ansas-space .
docker run --env-file .env -p 5000:5000 -v ansas-data:/app/instance ansas-space
```
For persistent SQLite storage, set `DATABASE_URL=sqlite:////app/instance/ansas_space.db` and mount `/app/instance`.

## SMTP
Set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, and `SMTP_FROM`. Use a provider-approved SMTP account. Gmail generally requires an app password where supported; do not use your normal account password. Verify sender authentication (SPF/DKIM/DMARC) and provider sending limits.

## Scheduling
Campaigns with a scheduled date are dispatched by the in-process APScheduler job every 30 seconds. Keep one application process/replica for this SQLite starter deployment. For multi-worker or scaled production deployment, move scheduling to a dedicated worker/queue (e.g. Celery + Redis) to avoid duplicate dispatch.

## Production hardening checklist
- Set a long random `SECRET_KEY`; never commit `.env`.
- Use HTTPS behind a production reverse proxy.
- Add CSRF protection, rate limiting, login lockout/MFA, audit logs, and secure cookie settings.
- Back up SQLite; migrate to PostgreSQL for concurrent/multi-instance use.
- Add unsubscribe/opt-out handling and consent/authorization records.
- Add pagination, data-retention controls, and role-based access before broader deployment.
- Test email deliverability in a controlled mailbox before an employee campaign.

## CSV employee format
```csv
name,email
Alex Example,alex@example.com
Sam Example,sam@example.com
```

## Notes
This is a functional starter project, not a fully audited enterprise product. Do not use real brands or impersonation in ways that violate law or provider policy. Keep simulations clearly authorized and limited to your organization.


## Production deployment
See [DEPLOYMENT.md](DEPLOYMENT.md) and the included `render.yaml` Blueprint. Production uses PostgreSQL, Flask-WTF CSRF, secure cookies, and HTTPS-aware security headers. Keep one web instance/worker until the in-process scheduler is moved to a dedicated worker.
