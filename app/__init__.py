import secrets

from flask import Flask, g, request

from .config import BASE_DIR, DEFAULT_SECRET, Config
from .extensions import db, migrate


def _persistent_secret_key() -> str:
    """Sessions are signed with this. If .env has no real SECRET_KEY, make one once and keep it."""
    path = BASE_DIR / "instance" / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


def create_app(config_object=Config):
    app = Flask(__name__)
    app.config.from_object(config_object)

    # A placeholder (change-me) or short key is guessable, so ignore it and use a generated one.
    if app.config["SECRET_KEY"] == DEFAULT_SECRET or len(app.config["SECRET_KEY"]) < 16:
        app.config["SECRET_KEY"] = _persistent_secret_key()

    db.init_app(app)
    migrate.init_app(app, db)

    from . import models  # noqa: F401  (registers tables for migrations)
    from .api import bp as api_bp
    from .assets import register_assets
    from .auth import bp as auth_bp
    from .auth import csrf_token
    from .cli import register_cli
    from .deploy import bp as deploy_bp
    from .inventory import bp as inventory_bp
    from .inventory_report import bp as inventory_report_bp
    from .material_match import bp as material_match_bp
    from .clients import bp as clients_bp
    from .projects import bp as projects_bp
    from .billing import bp as billing_bp
    from .attendance import bp as attendance_bp
    from .commissions import bp as commissions_bp
    from .fooding import bp as fooding_bp
    from .petrol import bp as petrol_bp
    from .adhoc import bp as adhoc_bp
    from .accounts import bp as accounts_bp
    from .reports import bp as reports_bp
    from .lead_analysis import bp as lead_analysis_bp
    from .cash_purchases import bp as cash_purchases_bp
    from .wages import bp as wages_bp
    from .payroll import bp as payroll_bp
    from .advances import bp as advances_bp
    from .deductions import bp as deductions_bp
    from .allowances import bp as allowances_bp
    from .leaves import bp as leaves_bp
    from .holidays import bp as holidays_bp
    from .slips import bp as slips_bp
    from .workplan import bp as workplan_bp
    from .tools import bp as tools_bp
    from .planner import bp as planner_bp
    from .client_portal import bp as client_portal_bp
    from .me import bp as me_bp
    from .modules import bp as modules_bp, modules_for, has_module
    from .roles import bp as roles_bp
    from .users import bp as users_bp, page_bp as users_page_bp
    from .workers import bp as workers_bp, page_bp as workers_page_bp, staff_bp, workforce_bp
    from .uploads import bp as uploads_bp
    from .views import bp as views_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(users_bp)
    app.register_blueprint(users_page_bp)
    app.register_blueprint(workers_bp)
    app.register_blueprint(workers_page_bp)
    app.register_blueprint(staff_bp)
    app.register_blueprint(workforce_bp)
    app.register_blueprint(uploads_bp)
    app.register_blueprint(modules_bp)
    app.register_blueprint(roles_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(inventory_report_bp)
    app.register_blueprint(material_match_bp)
    app.register_blueprint(clients_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(attendance_bp)
    app.register_blueprint(commissions_bp)
    app.register_blueprint(fooding_bp)
    app.register_blueprint(petrol_bp)
    app.register_blueprint(adhoc_bp)
    app.register_blueprint(accounts_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(lead_analysis_bp)
    app.register_blueprint(cash_purchases_bp)
    app.register_blueprint(wages_bp)
    app.register_blueprint(payroll_bp)
    app.register_blueprint(advances_bp)
    app.register_blueprint(deductions_bp)
    app.register_blueprint(allowances_bp)
    app.register_blueprint(leaves_bp)
    app.register_blueprint(holidays_bp)
    app.register_blueprint(slips_bp)
    app.register_blueprint(workplan_bp)
    app.register_blueprint(tools_bp)
    app.register_blueprint(planner_bp)
    app.register_blueprint(client_portal_bp)
    app.register_blueprint(me_bp)
    app.register_blueprint(views_bp)
    app.register_blueprint(deploy_bp)
    register_cli(app)

    app.jinja_env.globals["csrf_token"] = csrf_token
    register_assets(app)

    @app.context_processor
    def inject_shell():
        user = g.get("user")
        if user is None:
            return {"current_user": None, "nav_modules": [], "current_module": None}
        modules = modules_for(user)
        key = g.get("module_key")
        on_leads = request.endpoint == "views.index"
        # The bottom tabs show on every signed-in page, for everyone - Leads/Clients/Projects/Inventory/
        # Attendance each only appear for a role that actually has that module (see _bottom_nav.html), so a
        # role without Leads still gets Me and whatever else it does have, rather than no nav bar at all
        # (kohal, 2026-10-16: a Leads-less role landing on an empty page with nowhere to go). On the Leads
        # page the tab switches views in place and app.js keeps it current; elsewhere it leads back into
        # Leads and the Active tab's due count is counted here.
        bottom_nav = True
        has_leads = any(m.key == "leads" for m in modules)
        due_count = 0
        if has_leads and not on_leads:
            from .auth import visible_leads
            from .constants import OPEN_STAGES
            from .models import Lead
            from .timeutil import today_local
            due_count = visible_leads().filter(Lead.stage.in_(OPEN_STAGES), Lead.follow_up_date <= today_local()).count()
        return {
            "current_user": user,
            "nav_modules": modules,
            "tools_tab": has_module(user, "tools"),     # Tools & equipment lives in the Inventory tab, not as a tile of its own
            "current_module": next((m for m in modules if m.key == key), None),
            "bottom_nav": bottom_nav,
            "leads_url": "" if on_leads else "/",
            "due_count": due_count,
        }

    return app
