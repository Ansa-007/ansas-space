import csv, io, os, secrets, smtplib, threading, time, html
from datetime import datetime, timezone
from email.message import EmailMessage
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, make_response
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash
from apscheduler.schedulers.background import BackgroundScheduler

app = Flask(__name__)
IS_PRODUCTION = os.getenv("FLASK_ENV", "").lower() == "production" or os.getenv("APP_ENV", "").lower() == "production"
secret_key = os.getenv("SECRET_KEY")
if IS_PRODUCTION and (not secret_key or secret_key == "change-this-before-deployment"):
    raise RuntimeError("Set a strong SECRET_KEY environment variable before production startup.")
app.config["SECRET_KEY"] = secret_key or "dev-only-change-me"
database_url = os.getenv("DATABASE_URL", "sqlite:///ansas_space.db")
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=IS_PRODUCTION,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=60 * 60 * 8,
    REMEMBER_COOKIE_HTTPONLY=True,
    WTF_CSRF_TIME_LIMIT=60 * 60,
)
if os.getenv("TRUSTED_HOSTS"):
    app.config["TRUSTED_HOSTS"] = [h.strip() for h in os.getenv("TRUSTED_HOSTS").split(",") if h.strip()]
if IS_PRODUCTION:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
csrf = CSRFProtect(app)
db = SQLAlchemy(app)

@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if IS_PRODUCTION:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response

class Admin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)

class Employee(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False)
    active = db.Column(db.Boolean, default=True)

class Campaign(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    subject = db.Column(db.String(255), nullable=False)
    body = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), default="Draft")
    scheduled_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    sent_count = db.Column(db.Integer, default=0)

class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaign.id"), nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey("employee.id"), nullable=False)
    token = db.Column(db.String(64), unique=True, nullable=False)
    sent_at = db.Column(db.DateTime, nullable=True)
    opened_at = db.Column(db.DateTime, nullable=True)
    clicked_at = db.Column(db.DateTime, nullable=True)
    campaign = db.relationship("Campaign", backref="events")
    employee = db.relationship("Employee")

def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("admin_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped

def now():
    return datetime.now(timezone.utc)

def smtp_configured():
    return all(os.getenv(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"))

def send_campaign(campaign_id):
    with app.app_context():
        campaign = Campaign.query.get(campaign_id)
        if not campaign or campaign.status == "Sent":
            return
        if not smtp_configured():
            campaign.status = "Needs SMTP setup"
            db.session.commit()
            return
        host = os.getenv("SMTP_HOST")
        port = int(os.getenv("SMTP_PORT", "587"))
        try:
            with smtplib.SMTP(host, port, timeout=20) as server:
                server.starttls()
                server.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD"))
                for employee in Employee.query.filter_by(active=True).all():
                    event = Event.query.filter_by(campaign_id=campaign.id, employee_id=employee.id).first()
                    if event and event.sent_at:
                        continue
                    if not event:
                        event = Event(campaign_id=campaign.id, employee_id=employee.id, token=secrets.token_urlsafe(32))
                        db.session.add(event)
                        db.session.flush()
                    tracking_url = url_for("track_click", token=event.token, _external=True)
                    open_url = url_for("track_open", token=event.token, _external=True)
                    body = campaign.body.replace("{{name}}", employee.name).replace("{{simulation_link}}", tracking_url)
                    msg = EmailMessage()
                    msg["Subject"] = campaign.subject
                    msg["From"] = os.getenv("SMTP_FROM")
                    msg["To"] = employee.email
                    msg.set_content(body + "\n\nSimulation link: " + tracking_url)
                    msg.add_alternative(
                        "<html><body><p>" + html.escape(body).replace("\n", "<br>") +
                        f'</p><img src="{html.escape(open_url, quote=True)}" width="1" height="1" alt=""></body></html>', subtype="html")
                    server.send_message(msg)
                    event.sent_at = now()
                    db.session.commit()
                    time.sleep(float(os.getenv("SEND_DELAY_SECONDS", "0.5")))
            campaign.status = "Sent"
            campaign.sent_count = Event.query.filter_by(campaign_id=campaign.id).filter(Event.sent_at.isnot(None)).count()
            db.session.commit()
        except Exception:
            app.logger.exception("Campaign delivery failed")
            campaign.status = "Delivery error"
            db.session.commit()

scheduler = BackgroundScheduler(daemon=True)
scheduler.add_job(lambda: dispatch_due_campaigns(), "interval", seconds=30, id="campaign_dispatch", replace_existing=True)

def dispatch_due_campaigns():
    with app.app_context():
        due = Campaign.query.filter(Campaign.status == "Scheduled", Campaign.scheduled_at <= now().replace(tzinfo=None)).all()
        for campaign in due:
            send_campaign(campaign.id)

@app.route("/")
def home():
    if session.get("admin_id"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        admin = Admin.query.filter_by(username=request.form.get("username", "").strip()).first()
        if admin and check_password_hash(admin.password_hash, request.form.get("password", "")):
            session.clear()
            session.permanent = True
            session["admin_id"] = admin.id
            return redirect(url_for("dashboard"))
        flash("Invalid username or password.", "danger")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/dashboard")
@admin_required
def dashboard():
    campaigns = Campaign.query.order_by(Campaign.created_at.desc()).limit(8).all()
    events = Event.query.all()
    return render_template("dashboard.html", campaigns=campaigns,
        totals={"employees": Employee.query.filter_by(active=True).count(),
                "campaigns": Campaign.query.count(),
                "sent": sum(bool(e.sent_at) for e in events),
                "opened": sum(bool(e.opened_at) for e in events),
                "clicked": sum(bool(e.clicked_at) for e in events)})

@app.route("/employees", methods=["GET", "POST"])
@admin_required
def employees():
    if request.method == "POST":
        file = request.files.get("csv_file")
        if file:
            try:
                rows = csv.DictReader(io.StringIO(file.stream.read().decode("utf-8-sig")))
                added = 0
                for row in rows:
                    email = (row.get("email") or "").strip().lower()
                    name = (row.get("name") or "").strip() or email.split("@")[0]
                    if email and "@" in email and not Employee.query.filter_by(email=email).first():
                        db.session.add(Employee(name=name, email=email)); added += 1
                db.session.commit()
                flash(f"Imported {added} employee(s). CSV headers must be name,email.", "success")
            except Exception:
                db.session.rollback(); flash("Could not read CSV. Use UTF-8 CSV with name,email headers.", "danger")
        else:
            email = request.form.get("email", "").strip().lower()
            name = request.form.get("name", "").strip()
            if name and "@" in email and not Employee.query.filter_by(email=email).first():
                db.session.add(Employee(name=name, email=email)); db.session.commit()
                flash("Employee added.", "success")
            else:
                flash("Enter a name and a valid, unique email address.", "danger")
        return redirect(url_for("employees"))
    return render_template("employees.html", employees=Employee.query.order_by(Employee.name).all())

@app.route("/employees/<int:employee_id>/toggle", methods=["POST"])
@admin_required
def toggle_employee(employee_id):
    employee = Employee.query.get_or_404(employee_id)
    employee.active = not employee.active
    db.session.commit()
    return redirect(url_for("employees"))

@app.route("/campaigns")
@admin_required
def campaigns():
    return render_template("campaigns.html", campaigns=Campaign.query.order_by(Campaign.created_at.desc()).all())

@app.route("/campaigns/new", methods=["GET", "POST"])
@admin_required
def new_campaign():
    if request.method == "POST":
        campaign = Campaign(name=request.form["name"].strip(), subject=request.form["subject"].strip(),
                            body=request.form["body"], status="Draft")
        scheduled = request.form.get("scheduled_at")
        if scheduled:
            campaign.scheduled_at = datetime.fromisoformat(scheduled)
            campaign.status = "Scheduled"
        db.session.add(campaign); db.session.commit()
        if request.form.get("action") == "send":
            send_campaign(campaign.id)
            flash("Send process started. Check campaign status and SMTP configuration.", "info")
        else:
            flash("Campaign saved.", "success")
        return redirect(url_for("campaigns"))
    return render_template("campaign_new.html")

@app.route("/campaigns/<int:campaign_id>/send", methods=["POST"])
@admin_required
def campaign_send(campaign_id):
    campaign = Campaign.query.get_or_404(campaign_id)
    campaign.status = "Draft"
    db.session.commit()
    threading.Thread(target=send_campaign, args=(campaign.id,), daemon=True).start()
    flash("Campaign send process started.", "info")
    return redirect(url_for("campaigns"))

@app.route("/reports")
@admin_required
def reports():
    campaigns = Campaign.query.order_by(Campaign.created_at.desc()).all()
    rows = []
    for c in campaigns:
        ev = c.events
        sent = sum(bool(e.sent_at) for e in ev)
        rows.append({"campaign": c, "sent": sent, "opened": sum(bool(e.opened_at) for e in ev),
                     "clicked": sum(bool(e.clicked_at) for e in ev)})
    return render_template("reports.html", rows=rows)

@app.route("/reports.csv")
@admin_required
def reports_csv():
    out = io.StringIO(); writer = csv.writer(out)
    writer.writerow(["campaign", "status", "sent", "opened", "clicked", "open_rate_percent", "click_rate_percent"])
    for c in Campaign.query.order_by(Campaign.created_at.desc()).all():
        ev = c.events; sent = sum(bool(e.sent_at) for e in ev)
        opened = sum(bool(e.opened_at) for e in ev); clicked = sum(bool(e.clicked_at) for e in ev)
        writer.writerow([c.name, c.status, sent, opened, clicked,
                         round(opened / sent * 100, 1) if sent else 0,
                         round(clicked / sent * 100, 1) if sent else 0])
    response = make_response(out.getvalue())
    response.headers["Content-Type"] = "text/csv"
    response.headers["Content-Disposition"] = "attachment; filename=ansas-space-report.csv"
    return response

@app.route("/t/open/<token>.gif")
def track_open(token):
    event = Event.query.filter_by(token=token).first()
    if event and not event.opened_at:
        event.opened_at = now(); db.session.commit()
    # Transparent 1x1 GIF; open tracking may be blocked by email clients.
    pixel = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")
    return make_response((pixel, 200, {"Content-Type": "image/gif", "Cache-Control": "no-store"}))

@app.route("/t/click/<token>")
def track_click(token):
    event = Event.query.filter_by(token=token).first_or_404()
    if not event.clicked_at:
        event.clicked_at = now(); db.session.commit()
    return render_template("training.html")

@app.route("/health")
def health():
    return jsonify(status="ok")

with app.app_context():
    db.create_all()
    if not Admin.query.first():
        username = os.getenv("ADMIN_USERNAME", "admin")
        password = os.getenv("ADMIN_PASSWORD")
        if not password:
            if IS_PRODUCTION:
                raise RuntimeError("Set ADMIN_PASSWORD before creating the production admin account.")
            password = "ChangeMe123!"
        db.session.add(Admin(username=username, password_hash=generate_password_hash(password)))
        db.session.commit()
if not scheduler.running:
    scheduler.start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=False)
