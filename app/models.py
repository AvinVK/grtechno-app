import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from .constants import DEFAULT_SETTINGS, PETROL_RATE_PER_KM, PROJECT_DOCUMENT_TYPES, PROJECT_STAGES
from .crypto import EncryptedText
from .extensions import db


def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite has no timezone support)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt):
    return dt.isoformat() + "Z" if dt else None


# A lead or project can call for more than one service (e.g. an AMC plus a Fire NOC in the same enquiry) -
# plain association tables, no extra columns needed on either side of the link.
lead_services = db.Table(
    "lead_services",
    db.Column("lead_id", db.Integer, db.ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True),
    db.Column("service_id", db.Integer, db.ForeignKey("services.id", ondelete="CASCADE"), primary_key=True),
)

project_services = db.Table(
    "project_services",
    db.Column("project_id", db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
    db.Column("service_id", db.Integer, db.ForeignKey("services.id", ondelete="CASCADE"), primary_key=True),
)


class User(db.Model):
    """A person who can sign in. The 4-digit code is the primary key and the tail of the userid
    (name-1234). PINs and setup codes are stored only as hashes."""

    __tablename__ = "users"

    code = db.Column(db.String(4), primary_key=True)
    userid = db.Column(db.String(40), nullable=False, unique=True)
    name = db.Column(db.String(60), nullable=False)
    is_admin = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    phone = db.Column(EncryptedText, nullable=True)
    password_hash = db.Column(db.String(255), nullable=True)
    setup_code_hash = db.Column(db.String(255), nullable=True)
    setup_code_expires = db.Column(db.DateTime, nullable=True)
    failed_attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    locked_until = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    role_key = db.Column(db.String(30), db.ForeignKey("roles.key"), nullable=True)
    # Which customer this login belongs to - only meaningful for role_key "client" (kohal, 2026-10-22: "a
    # new role called client but along with that the admin would also have to choose which client it is").
    # Set once, when the admin gives a client login access (see app/clients.py's give_login) - nothing else
    # in the app ever changes it, so a client's own visible_projects (app/auth.py) stays pinned to exactly
    # the customer they were set up as, even if their name is later edited.
    # use_alter: clients.owner_code already points back at users.code, so this FK would otherwise make a
    # circular dependency between the two tables - SQLite can't order a DROP TABLE (or a from-scratch
    # create_all, like the test suite's own setup) around that without it.
    client_id = db.Column(db.Integer, db.ForeignKey(
        "clients.id", ondelete="SET NULL", use_alter=True, name="fk_users_client_id_clients",
    ), nullable=True, index=True)

    role = db.relationship("Role")
    states = db.relationship("UserState", cascade="all, delete-orphan", order_by="UserState.state")
    client = db.relationship("Client", foreign_keys=[client_id], overlaps="logins")

    @property
    def sees_all(self) -> bool:
        """The admin, and any role marked sees_all (for example Accounts), see every client and project."""
        return bool(self.is_admin or (self.role and self.role.sees_all))

    @property
    def state_names(self) -> list:
        return [s.state for s in self.states]

    @property
    def status(self) -> str:
        if not self.is_active:
            return "off"
        return "active" if self.password_hash else "pending"


class UserState(db.Model):
    """One state a sub-admin can see clients and projects for (visible_clients/visible_projects in auth.py).
    Only meaningful for role_key 'sub_admin' - a role change away just leaves these unused, not deleted,
    in case they're moved back."""

    __tablename__ = "user_states"

    user_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="CASCADE"), primary_key=True)
    state = db.Column(db.String(80), primary_key=True)


class Lead(db.Model):
    __tablename__ = "leads"

    id = db.Column(db.Integer, primary_key=True)
    contact_name = db.Column(db.String(120), nullable=False, default="")
    company = db.Column(db.String(160), nullable=False, default="")
    phone = db.Column(EncryptedText, nullable=False, default="")
    email = db.Column(EncryptedText, nullable=False, default="")
    service = db.Column(db.String(120), nullable=False, default="")  # legacy: pre-multi-service leads only
    source = db.Column(db.String(120), nullable=False, default="")
    est_value = db.Column(db.Numeric(14, 2), nullable=True)  # set at Quote sent, not at creation, for new leads
    stage = db.Column(db.String(30), nullable=False, default="New enquiry", index=True)
    follow_up_date = db.Column(db.Date, nullable=True, index=True)
    notes = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    closed_at = db.Column(db.DateTime, nullable=True)
    owner_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id"), nullable=True, index=True)
    quote_sent_date = db.Column(db.Date, nullable=True)
    work_order_no = db.Column(db.String(60), nullable=False, default="", server_default="")
    work_order_date = db.Column(db.Date, nullable=True)
    advance_amount = db.Column(db.Numeric(14, 2), nullable=True)
    advance_date = db.Column(db.Date, nullable=True)
    advance_mode = db.Column(db.String(40), nullable=False, default="", server_default="")
    advance_comments = db.Column(db.Text, nullable=False, default="", server_default="")
    # When the advance was entered (naive UTC) - the time Accounts shows on it (kohal, 2026-12-11: "timestamps like hh:mm:ss for every account
    # transaction"). Null on an advance from before this existed; app/accounts.py works its time out from the lead's history instead.
    advance_recorded_at = db.Column(db.DateTime, nullable=True)
    enquired_by_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)

    owner = db.relationship("User")
    client = db.relationship("Client")
    enquired_by = db.relationship("Worker", foreign_keys=[enquired_by_id])
    services = db.relationship("Service", secondary=lead_services)
    activities = db.relationship(
        "Activity",
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="Activity.id.desc()",
    )
    project = db.relationship("Project", back_populates="lead", uselist=False)
    survey = db.relationship("LeadSurvey", back_populates="lead", uselist=False, cascade="all, delete-orphan")
    negotiations = db.relationship(
        "LeadNegotiation", back_populates="lead", cascade="all, delete-orphan",
        order_by="LeadNegotiation.round_no",
    )
    documents = db.relationship("LeadDocument", back_populates="lead", cascade="all, delete-orphan")

    def to_dict(self, with_activities: bool = False) -> dict:
        service_names = [s.name for s in self.services] if self.services else ([self.service] if self.service else [])
        data = {
            "id": self.id,
            "contact_name": self.contact_name,
            "company": self.company,
            "phone": self.phone,
            "email": self.email,
            "service": self.service,
            "services": service_names,
            "source": self.source,
            "est_value": float(self.est_value) if self.est_value is not None else None,
            "stage": self.stage,
            "follow_up_date": self.follow_up_date.isoformat() if self.follow_up_date else None,
            "notes": self.notes,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
            "closed_at": _iso(self.closed_at),
            "owner_name": self.owner.name if self.owner else None,
            "project_id": self.project.id if self.project else None,
            "client_id": self.client_id,
            "client_name": self.client.name if self.client else None,
            "quote_sent_date": self.quote_sent_date.isoformat() if self.quote_sent_date else None,
            "work_order_no": self.work_order_no,
            "work_order_date": self.work_order_date.isoformat() if self.work_order_date else None,
            "advance_amount": float(self.advance_amount) if self.advance_amount is not None else None,
            "advance_date": self.advance_date.isoformat() if self.advance_date else None,
            "advance_mode": self.advance_mode,
            "advance_comments": self.advance_comments,
            "enquired_by_id": self.enquired_by_id,
            "enquired_by_name": self.enquired_by.name if self.enquired_by else None,
            "survey": self.survey.to_dict() if self.survey else None,
            "negotiations": [n.to_dict() for n in self.negotiations],
            "documents": {d.doc_type: d.to_dict() for d in self.documents},
        }
        if with_activities:
            data["activities"] = [a.to_dict() for a in self.activities]
        return data


class Activity(db.Model):
    """Timeline entry on a lead: a typed note or an automatic change record."""

    __tablename__ = "activities"

    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(
        db.Integer, db.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind = db.Column(db.String(20), nullable=False, default="note")  # note | created | stage | followup
    text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    lead = db.relationship("Lead", back_populates="activities")

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "text": self.text, "created_at": _iso(self.created_at)}


class LeadSurvey(db.Model):
    """The one site survey done for a lead: when, who from the staff list went, and who they met on
    site. Moving a lead to Quote sent requires this to exist with a date."""

    __tablename__ = "lead_surveys"

    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, unique=True)
    survey_date = db.Column(db.Date, nullable=True)
    surveyor_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)
    rep_name = db.Column(db.String(120), nullable=False, default="", server_default="")
    rep_role = db.Column(db.String(60), nullable=False, default="", server_default="")
    rep_phone = db.Column(db.String(40), nullable=False, default="", server_default="")
    # What tells this site apart from another at the same client - a client can go on to have more than
    # one project, each at its own site, and this is the one thing that distinguishes them anywhere a lead
    # or project is listed (see title() in app.js and Project.title below).
    site_name = db.Column(db.String(160), nullable=False, default="", server_default="")
    site_category = db.Column(db.String(60), nullable=False, default="", server_default="")
    site_pincode = db.Column(db.String(6), nullable=False, default="", server_default="")
    site_state = db.Column(db.String(80), nullable=False, default="", server_default="")
    site_district = db.Column(db.String(80), nullable=False, default="", server_default="")
    site_city = db.Column(db.String(120), nullable=False, default="", server_default="")
    site_address = db.Column(EncryptedText, nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    lead = db.relationship("Lead", back_populates="survey")
    surveyor = db.relationship("Worker")
    photos = db.relationship(
        "SurveyPhoto", back_populates="survey", cascade="all, delete-orphan", order_by="SurveyPhoto.id",
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "survey_date": self.survey_date.isoformat() if self.survey_date else None,
            "surveyor_id": self.surveyor_id,
            "surveyor_name": self.surveyor.name if self.surveyor else None,
            "rep_name": self.rep_name, "rep_role": self.rep_role, "rep_phone": self.rep_phone,
            "site_name": self.site_name,
            "site_category": self.site_category, "site_pincode": self.site_pincode,
            "site_state": self.site_state, "site_district": self.site_district, "site_city": self.site_city,
            "site_address": self.site_address,
            "photos": [p.to_dict() for p in self.photos],
        }


class SurveyPhoto(db.Model):
    """One photo taken during a site survey. filename is the random name it's stored under, never the
    original - see app/uploads.py."""

    __tablename__ = "survey_photos"

    id = db.Column(db.Integer, primary_key=True)
    survey_id = db.Column(db.Integer, db.ForeignKey("lead_surveys.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = db.Column(db.String(80), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    survey = db.relationship("LeadSurvey", back_populates="photos")

    def to_dict(self) -> dict:
        return {"id": self.id, "url": f"/uploads/survey/{self.filename}"}


class LeadNegotiation(db.Model):
    """One round of a lead's negotiation, repeated as many times as it takes until it's marked won or
    lost. round_no just numbers them in order for display."""

    __tablename__ = "lead_negotiations"

    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    round_no = db.Column(db.Integer, nullable=False)
    date = db.Column(db.Date, nullable=True)
    authorized_person = db.Column(db.String(120), nullable=False, default="", server_default="")
    estimate = db.Column(db.Numeric(14, 2), nullable=True)
    finalized = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    lead = db.relationship("Lead", back_populates="negotiations")

    def to_dict(self) -> dict:
        return {
            "id": self.id, "round_no": self.round_no,
            "date": self.date.isoformat() if self.date else None,
            "authorized_person": self.authorized_person,
            "estimate": float(self.estimate) if self.estimate is not None else None,
            "finalized": self.finalized,
        }


class Role(db.Model):
    """What a kind of user is called and whether they see every client and project. Edited in the database."""

    __tablename__ = "roles"

    key = db.Column(db.String(30), primary_key=True)
    name = db.Column(db.String(60), nullable=False)
    sees_all = db.Column(db.Boolean, nullable=False, default=False, server_default="0")


class RoleModule(db.Model):
    """Which services a role can open (the admin can open all of them), and whether that's look-only -
    Accountant and Office Assistant can open Users & roles and Employee management to see them, but not
    add, edit or remove anything there; everywhere else write_access is left at its default, True."""

    __tablename__ = "role_modules"

    role_key = db.Column(db.String(30), db.ForeignKey("roles.key", ondelete="CASCADE"), primary_key=True)
    module_key = db.Column(db.String(30), db.ForeignKey("modules.key", ondelete="CASCADE"), primary_key=True)
    write_access = db.Column(db.Boolean, nullable=False, default=True, server_default="1")


class Client(db.Model):
    """A customer. Only ever created automatically when a lead is won - never added by hand - and kept for
    every project done for them; one client can go on to have several projects over time."""

    __tablename__ = "clients"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    contact_name = db.Column(db.String(120), nullable=False, default="", server_default="")
    phone = db.Column(EncryptedText, nullable=False, default="", server_default="")
    email = db.Column(EncryptedText, nullable=False, default="", server_default="")
    site_name = db.Column(db.String(160), nullable=False, default="", server_default="")
    site_category = db.Column(db.String(60), nullable=False, default="", server_default="")
    pincode = db.Column(db.String(6), nullable=False, default="", server_default="")
    state = db.Column(db.String(80), nullable=False, default="", server_default="")
    district = db.Column(db.String(80), nullable=False, default="", server_default="")
    city = db.Column(db.String(120), nullable=False, default="", server_default="")
    address = db.Column(EncryptedText, nullable=False, default="", server_default="")
    # The client's own GST number (kohal, 2026-12-22) - shown on each of their projects' More details tab, and offered on a bill raised on them.
    gst_no = db.Column(db.String(20), nullable=False, default="", server_default="")
    notes = db.Column(db.Text, nullable=False, default="", server_default="")
    # An adhoc client (kohal, 2026-10-30) - someone who buys or gets extinguishers refilled once or now and
    # then, kept apart from the normal clients; identified by their contact number (see app/adhoc.py).
    is_adhoc = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    owner_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    owner = db.relationship("User", foreign_keys=[owner_code])
    projects = db.relationship("Project", back_populates="client", order_by="Project.id.desc()")
    # Every login given to this client (kohal, 2026-10-22) - almost always zero or one, but nothing stops
    # a second if one's ever reissued under a new code rather than reusing the old one. overlaps: both
    # this and User.client read/write the same users.client_id column from opposite ends - expected here,
    # not a sign either one should be viewonly.
    logins = db.relationship("User", foreign_keys="User.client_id", overlaps="client")

    @property
    def total_estimated_value(self):
        amounts = [p.estimated_amount for p in self.projects if p.estimated_amount is not None]
        return sum(amounts) if amounts else None

    def to_dict(self) -> dict:
        services = sorted({name for p in self.projects for name in p.service_names})
        return {
            "id": self.id, "name": self.name, "contact_name": self.contact_name, "phone": self.phone,
            "is_adhoc": self.is_adhoc,
            "email": self.email, "site_name": self.site_name, "site_category": self.site_category, "pincode": self.pincode,
            "state": self.state, "district": self.district, "city": self.city, "address": self.address, "gst_no": self.gst_no,
            "notes": self.notes, "owner_name": self.owner.name if self.owner else None,
            "project_count": len(self.projects), "services": services,
            "total_estimated_value": float(self.total_estimated_value) if self.total_estimated_value is not None else None,
            "created_at": _iso(self.created_at),
            # So the Clients list can flag this without a tap into each client (kohal, 2026-10-22: "i wanna
            # show an indicator that this client has been given access" - later changed to "has logged in",
            # so a login that's still sitting on an unused setup code doesn't count yet).
            "has_logged_in": any(u.status == "active" for u in self.logins),
        }


class Project(db.Model):
    """A piece of work for a client, usually created when a lead is won."""

    __tablename__ = "projects"

    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id"), nullable=False, index=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id", ondelete="SET NULL"), nullable=True, unique=True)
    title = db.Column(db.String(160), nullable=False)
    site_name = db.Column(db.String(160), nullable=False, default="", server_default="")
    work_category = db.Column(db.String(120), nullable=False, default="", server_default="")
    status = db.Column(db.String(20), nullable=False, default="planned", server_default="planned", index=True)
    site_pincode = db.Column(db.String(6), nullable=False, default="", server_default="")
    site_state = db.Column(db.String(80), nullable=False, default="", server_default="")
    site_district = db.Column(db.String(80), nullable=False, default="", server_default="")
    site_city = db.Column(db.String(120), nullable=False, default="", server_default="")
    site_address = db.Column(EncryptedText, nullable=False, default="", server_default="")
    work_order_no = db.Column(db.String(60), nullable=False, default="", server_default="")
    work_order_date = db.Column(db.Date, nullable=True)
    start_date = db.Column(db.Date, nullable=True)
    completion_days = db.Column(db.Integer, nullable=True)
    estimated_amount = db.Column(db.Numeric(14, 2), nullable=True)
    discount_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    # An adhoc order's installation and transportation charges (kohal, 2026-10-31) - added to its items in the value.
    installation_charge = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    transport_charge = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    # Set at closing time, from the final on-site measurement - once present it's the figure that counts,
    # not the negotiated estimate (the work actually done can come in more or less than what was quoted).
    final_amount = db.Column(db.Numeric(14, 2), nullable=True)
    payment_terms = db.Column(db.Text, nullable=False, default="", server_default="")
    special_terms = db.Column(db.Text, nullable=False, default="", server_default="")
    manager_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True, index=True)
    owner_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True, index=True)
    completed_at = db.Column(db.DateTime, nullable=True)          # set when it is closed (status completed)
    # A project another team runs and the admin only pays for (kohal, 2026-11-14: "projects which are maintained by other team but admin
    # pays for this and he wants to keep a tally of expenses") - material requests and returns are off, and its Expense tab takes
    # plain expenses (ProjectExpense kind "expense").
    managed_by_others = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    client = db.relationship("Client", back_populates="projects")
    lead = db.relationship("Lead", back_populates="project")
    manager = db.relationship("User", foreign_keys=[manager_code])
    owner = db.relationship("User", foreign_keys=[owner_code])
    services = db.relationship("Service", secondary=project_services)
    payments = db.relationship(
        "ProjectPayment", back_populates="project", cascade="all, delete-orphan",
        order_by="ProjectPayment.position, ProjectPayment.id",
    )
    bills = db.relationship(
        "ProjectBill", back_populates="project", cascade="all, delete-orphan",
        order_by="ProjectBill.bill_date, ProjectBill.id",
    )
    expenses = db.relationship(
        "ProjectExpense", back_populates="project", cascade="all, delete-orphan",
        order_by="ProjectExpense.entry_date.desc(), ProjectExpense.id.desc()",
    )
    documents = db.relationship("ProjectDocument", back_populates="project", cascade="all, delete-orphan")
    adhoc_items = db.relationship("AdhocItem", back_populates="project", cascade="all, delete-orphan",
                                  order_by="AdhocItem.position, AdhocItem.id")
    stages = db.relationship("ProjectStage", back_populates="project", cascade="all, delete-orphan")

    @property
    def code(self) -> str:
        return f"PRJ-{self.id:04d}"

    @property
    def current_stage_key(self):
        """The first of the fixed stages (constants.PROJECT_STAGES) not yet marked done - the only one
        that can be worked on right now (kohal, 2026-10-22: "only when mark done of current stage then
        only goto next stage" - the same one-stage-at-a-time model as a lead's own Lead.stage/STAGE_ORDER).
        None once every stage is done."""
        done_keys = {s.stage_key for s in self.stages if s.done}
        for key, _label, _note in PROJECT_STAGES:
            if key not in done_keys:
                return key
        return None

    @property
    def stage_rows(self) -> list:
        """The fixed installation checklist (constants.PROJECT_STAGES), merged with whatever's actually
        been set for this project - a ProjectStage row only exists once the admin has touched it (set a
        day count and/or marked it done), same lazy pattern as missing_documents/ProjectDocument above.
        Used by both the admin's Progress tab (app/projects.py) and the client portal's read-only mirror
        of it (app/client_portal.py), kohal 2026-10-22."""
        by_key = {s.stage_key: s for s in self.stages}
        rows = []
        for key, label, note in PROJECT_STAGES:
            s = by_key.get(key)
            rows.append({
                "key": key, "label": label, "note": note,
                "days": s.days if s else None,
                "done": s.done if s else False,
                "completed_at": _iso(s.completed_at) if s else None,
                "paused": s.paused if s else False,
                "pause_reason": s.pause_reason if s else None,
                "pause_note": s.pause_note if s else "",
                "paused_at": _iso(s.paused_at) if s else None,
                "remarks": s.remarks if s else "",
                "payment_required": s.payment_required if s else False,
                "payment_amount": float(s.payment_amount) if s and s.payment_amount is not None else None,
                "payment_due_date": s.payment_due_date.isoformat() if s and s.payment_due_date else None,
                "payment_received": bool(s and s.payment_received_at),
                "payment_received_at": _iso(s.payment_received_at) if s else None,
                "photos": [p.to_dict() for p in s.photos] if s else [],
            })
        return rows

    @property
    def net_amount(self):
        if self.final_amount is not None:
            return self.final_amount
        if self.estimated_amount is None:
            return None
        return self.estimated_amount - (self.discount_amount or 0)

    @property
    def paid_amount(self):
        """What's actually been received - the payment steps with a date of payment recorded, not every
        step in the schedule (a future step can sit there unpaid)."""
        return sum((p.amount for p in self.payments if p.paid_date is not None), Decimal(0))

    @property
    def missing_documents(self) -> list:
        """Which of the required closing documents (see constants.PROJECT_DOCUMENT_TYPES) haven't been
        uploaded yet - only meaningful once the final measurement is in, but returned regardless; the
        caller decides when it matters (close_project checks it only once final_amount is set)."""
        have = {d.doc_type for d in self.documents}
        return [key for key, _label in PROJECT_DOCUMENT_TYPES if key not in have]

    @property
    def service_names(self) -> list:
        """The services this project covers - the new multi-service list if it has one, else the old
        single work_category string for a project created before that existed."""
        if self.services:
            return [s.name for s in self.services]
        return [self.work_category] if self.work_category else []

    def to_dict(self, detail: bool = False) -> dict:
        def num(v):
            return float(v) if v is not None else None

        data = {
            "id": self.id, "code": self.code, "title": self.title, "site_name": self.site_name, "status": self.status,
            "work_category": self.work_category, "services": self.service_names,
            "client_id": self.client_id, "client_name": self.client.name,
            "estimated_amount": num(self.estimated_amount), "discount_amount": num(self.discount_amount),
            "final_amount": num(self.final_amount), "net_amount": num(self.net_amount),
            "paid_amount": num(self.paid_amount), "manager_code": self.manager_code,
            "manager_name": self.manager.name if self.manager else None,
            "lead_id": self.lead_id, "is_adhoc": self.client.is_adhoc,
            "site_state": self.site_state, "site_district": self.site_district, "site_city": self.site_city,
        }
        if detail:
            data.update({
                "site_pincode": self.site_pincode, "site_address": self.site_address,
                "work_order_no": self.work_order_no,
                "work_order_date": self.work_order_date.isoformat() if self.work_order_date else None,
                "start_date": self.start_date.isoformat() if self.start_date else None,
                "completion_days": self.completion_days, "managed_by_others": self.managed_by_others,
                "payment_terms": self.payment_terms, "special_terms": self.special_terms,
                "payments": [p.to_dict() for p in self.payments],
                "documents": {d.doc_type: d.to_dict() for d in self.documents},
                "adhoc_items": [i.to_dict() for i in self.adhoc_items],
            })
        return data


class AdhocItem(db.Model):
    """One line of an adhoc project (kohal, 2026-10-30): an extinguisher type or fire material, its weight/spec,
    quantity and rate - and, for a refill, when it was refilled, when its hydro pressure test (HPT) was done and
    when it expires. The project's value is the total of qty x rate (see app/adhoc.py)."""

    __tablename__ = "adhoc_items"

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    fe_type = db.Column(db.String(120), nullable=False, default="", server_default="")
    weight = db.Column(db.String(60), nullable=False, default="", server_default="")
    qty = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    rate = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    refill_date = db.Column(db.Date, nullable=True)
    hpt_date = db.Column(db.Date, nullable=True)
    expiry_date = db.Column(db.Date, nullable=True)
    remark = db.Column(db.String(400), nullable=False, default="", server_default="")
    # kohal, 2026-10-31: each item has a selling price (rate) and a GST slab; its total is qty x rate plus the GST.
    gst_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default="0")

    project = db.relationship("Project", back_populates="adhoc_items")

    @property
    def base_amount(self):
        return Decimal(self.qty) * self.rate

    @property
    def gst_amount(self):
        return (self.base_amount * (self.gst_percent or 0) / Decimal("100")).quantize(Decimal("0.01"))

    @property
    def amount(self):
        return self.base_amount + self.gst_amount

    def to_dict(self) -> dict:
        def day(d):
            return d.isoformat() if d else None
        return {
            "id": self.id, "fe_type": self.fe_type, "weight": self.weight, "qty": self.qty, "rate": float(self.rate),
            "gst_percent": float(self.gst_percent or 0), "gst_amount": float(self.gst_amount),
            "amount": float(self.amount), "refill_date": day(self.refill_date), "hpt_date": day(self.hpt_date),
            "expiry_date": day(self.expiry_date), "remark": self.remark,
        }


def keep_recorded_at(old_rows, new_rows):
    """Stamp when each paid step of a payment schedule was entered (kohal, 2026-12-11: "timestamps like hh:mm:ss for every account transaction").
    A project's payment schedule, and a worker's salary/wages log, is saved as a whole new list, so a paid step that is still there unchanged (the same
    amount, account and paid date) keeps the time it had; one that is newly paid, or whose payment changed, is stamped now. Unpaid steps have none."""
    pool = [(o.amount, o.mode, o.paid_date, o.recorded_at) for o in old_rows if o.paid_date]
    now = utcnow()
    for row in new_rows:
        if not row.paid_date:
            row.recorded_at = None
            continue
        match = next((i for i, (amount, mode, paid, _at) in enumerate(pool)
                      if amount == row.amount and mode == row.mode and paid == row.paid_date), None)
        row.recorded_at = pool.pop(match)[3] if match is not None else now
    return new_rows


def schedule_changes(old_rows, new_rows):
    """{account: (added, removed, latest date added)} - what saving a payment schedule as `new_rows` (dicts or rows, with amount / mode /
    paid_date) newly pays out of each account, and gives back to it, compared with `old_rows`. A paid step that is still there unchanged is
    neither (the same matching as keep_recorded_at). Used to hold a salary / wages log to what each account holds."""
    get = lambda r, k: r[k] if isinstance(r, dict) else getattr(r, k)      # noqa: E731
    pool = [(o.amount, o.mode, o.paid_date) for o in old_rows if o.paid_date]
    changes = {}
    for row in new_rows:
        if not get(row, "paid_date"):
            continue
        key = (get(row, "amount"), get(row, "mode"), get(row, "paid_date"))
        match = next((i for i, old in enumerate(pool) if old == key), None)
        if match is not None:
            pool.pop(match)
            continue
        added, removed, latest = changes.get(key[1], (Decimal("0"), Decimal("0"), None))
        changes[key[1]] = (added + Decimal(str(key[0] or 0)), removed, max(filter(None, (latest, key[2]))))
    for amount, mode, _paid in pool:
        added, removed, latest = changes.get(mode, (Decimal("0"), Decimal("0"), None))
        changes[mode] = (added, removed + Decimal(str(amount or 0)), latest)
    return changes


class ProjectPayment(db.Model):
    """One step of a project's payment schedule (advance, on delivery, on completion, ...)."""

    __tablename__ = "project_payments"

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    label = db.Column(db.String(120), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    due_date = db.Column(db.Date, nullable=True)
    position = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    mode = db.Column(db.String(40), nullable=False, default="", server_default="")
    paid_date = db.Column(db.Date, nullable=True)
    comments = db.Column(db.Text, nullable=False, default="", server_default="")
    # When the payment was entered as paid (naive UTC), for the time on Accounts - see keep_recorded_at.
    recorded_at = db.Column(db.DateTime, nullable=True)

    project = db.relationship("Project", back_populates="payments")

    def to_dict(self) -> dict:
        return {
            "label": self.label, "amount": float(self.amount),
            "due_date": self.due_date.isoformat() if self.due_date else None,
            "mode": self.mode,
            "paid_date": self.paid_date.isoformat() if self.paid_date else None,
            "comments": self.comments,
        }


class ProjectBill(db.Model):
    """A bill (an RA bill, or the final one) raised on a client for work and material billed on a project (kohal, 2026-12-20). One line per bill.
    The party, address and GST number are written onto the bill when it is raised - the client's own record can change later, the bill must not.
    It stays open until receipts are recorded against it (ProjectBillPayment); nothing here moves money."""

    __tablename__ = "project_bills"

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    bill_no = db.Column(db.String(60), nullable=False)
    bill_date = db.Column(db.Date, nullable=False)
    bill_type = db.Column(db.String(10), nullable=False, default="ra", server_default="ra")     # "ra" or "final"
    po_no = db.Column(db.String(60), nullable=False, default="", server_default="")
    po_date = db.Column(db.Date, nullable=True)
    party_name = db.Column(db.String(160), nullable=False, default="", server_default="")
    address = db.Column(db.Text, nullable=False, default="", server_default="")
    gst_no = db.Column(db.String(20), nullable=False, default="", server_default="")
    particulars = db.Column(db.String(300), nullable=False)
    uom = db.Column(db.String(20), nullable=False, default="", server_default="")
    qty = db.Column(db.Numeric(14, 3), nullable=False, default=0, server_default="0")
    amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")          # before GST
    gst_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default="0")
    gst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    total_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    # The bill itself - a PDF or a photo of the copy sent to the client (kohal, 2026-12-21: "give bill upload option"); optional, attached any time.
    bill_filename = db.Column(db.String(80), nullable=True)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    project = db.relationship("Project", back_populates="bills")
    created_by = db.relationship("User", foreign_keys=[created_by_code])
    payments = db.relationship(
        "ProjectBillPayment", back_populates="bill", cascade="all, delete-orphan",
        order_by="ProjectBillPayment.paid_date, ProjectBillPayment.id",
    )
    credit_notes = db.relationship(
        "ProjectBillCreditNote", back_populates="bill", cascade="all, delete-orphan",
        order_by="ProjectBillCreditNote.credit_note_date, ProjectBillCreditNote.id",
    )


class ProjectBillPayment(db.Model):
    """Money received against one bill. `base_amount` + `gst_amount` is how much of the bill it settles; the client's TDS comes off that, so
    `amount_received` (what reached the account) is smaller. Counts as money in on the Accounts page (app/accounts.py)."""

    __tablename__ = "project_bill_payments"

    id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(db.Integer, db.ForeignKey("project_bills.id", ondelete="CASCADE"), nullable=False, index=True)
    base_percent = db.Column(db.Numeric(7, 3), nullable=False, default=0, server_default="0")
    base_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    gst_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default="0")
    gst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    tds_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default="0")
    tds_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    amount_received = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    payment_account = db.Column(db.String(40), nullable=False)
    mode = db.Column(db.String(40), nullable=False, default="", server_default="")
    paid_date = db.Column(db.Date, nullable=False)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    bill = db.relationship("ProjectBill", back_populates="payments")
    created_by = db.relationship("User", foreign_keys=[created_by_code])


class ProjectBillCreditNote(db.Model):
    """What a client paid over the amount billed, kept as a credit note against the bill (kohal, 2026-12-22). Only once the bill is fully received.
    `amount` is the extra that reached `payment_account`, so it counts as money in on the Accounts page; `filename` is the credit note itself."""

    __tablename__ = "project_bill_credit_notes"

    id = db.Column(db.Integer, primary_key=True)
    bill_id = db.Column(db.Integer, db.ForeignKey("project_bills.id", ondelete="CASCADE"), nullable=False, index=True)
    credit_note_no = db.Column(db.String(60), nullable=False)
    credit_note_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    payment_account = db.Column(db.String(40), nullable=False)
    mode = db.Column(db.String(40), nullable=False, default="", server_default="")
    filename = db.Column(db.String(80), nullable=True)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    bill = db.relationship("ProjectBill", back_populates="credit_notes")
    created_by = db.relationship("User", foreign_keys=[created_by_code])


class ProjectExpense(db.Model):
    """Money paid out of a project to someone connected to it, not to the client - starts with commission
    (kohal, 2026-10-18: the Project manager Chandrapur role earns a percentage of a project's negotiated
    amount, entered from the project's own Expense tab). Site food is meant to land in this same table as
    another `kind` later - for now `kind` is always "commission" (see _expense_fields in app/projects.py).
    Daily wages are *not* stored here: they're computed straight from attendance rather than entered (kohal,
    2026-10-20), see app/projects.py's own _wage_expenses.

    Since 2026-11-08 the commission is typed in as a rupee amount (kohal: "for Commission, have amount instead of percentage
    field") and paid in parts (CommissionPayment, "commission can be paid in parts to one person"); percent and basis_amount
    are then only a record of what share of the project's amount it came to at the time (0 when the project had no amount).
    Older entries were typed as a percent of the negotiated amount, snapshotted the same way.

    kind "expense" (kohal, 2026-11-14) is a plain expense on a project - at first only one another team runs, on every project since
    2026-12-16: `category` says which kind, `note` what it was for, `person_name` who it was paid to (optional), percent and basis_amount are 0, and it is paid in full the day it is entered -
    from an account when one is picked, as a single CommissionPayment, so it shows as a debit in Accounts."""

    __tablename__ = "project_expenses"

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False, default="commission", server_default="commission")
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="SET NULL"), nullable=True, index=True)
    # Who it was given to, typed in (kohal, 2026-11-09: "commission can be any person outside org as well") - worker_id is only set
    # when that name is one of the employees, so their own commission totals still add up.
    person_name = db.Column(db.String(120), nullable=False, default="", server_default="")
    percent = db.Column(db.Numeric(5, 2), nullable=False)
    basis_amount = db.Column(db.Numeric(14, 2), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    entry_date = db.Column(db.Date, nullable=False)
    note = db.Column(db.Text, nullable=False, default="", server_default="")
    # Which kind of plain expense (kohal, 2026-12-16: constants.PROJECT_EXPENSE_CATEGORIES) - empty on a commission and on an older expense.
    category = db.Column(db.String(40), nullable=False, default="", server_default="")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    project = db.relationship("Project", back_populates="expenses")
    worker = db.relationship("Worker", back_populates="commissions")
    created_by = db.relationship("User")

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind,
            "project_id": self.project_id, "project_code": self.project.code, "project_title": self.project.title,
            "worker_id": self.worker_id, "worker_name": self.given_to or None, "person_name": self.person_name,
            "percent": float(self.percent), "basis_amount": float(self.basis_amount), "amount": float(self.amount),
            "entry_date": self.entry_date.isoformat(), "note": self.note, "category": self.category,
            "created_by_name": self.created_by.name if self.created_by else None,
            "paid": float(self.paid_total), "remaining": float(self.amount - self.paid_total),
            "cash_from": _cash_from(CashPurchase.project_expense_id, self.id),
            "payments": [p.to_dict() for p in sorted(self.payments, key=lambda p: (p.paid_date, p.id))],
        }

    @property
    def paid_total(self):
        return sum((p.amount for p in self.payments), Decimal(0))

    @property
    def given_to(self) -> str:
        """The name it was given to: the employee's current name when it is one, otherwise the name typed in."""
        return self.worker.name if self.worker else self.person_name


class CommissionPayment(db.Model):
    """One part of a commission actually paid out (kohal, 2026-11-08: "commission can be paid in parts to one person") - how much,
    when and from which account; it shows as a debit on that account in Accounts."""

    __tablename__ = "commission_payments"

    id = db.Column(db.Integer, primary_key=True)
    expense_id = db.Column(db.Integer, db.ForeignKey("project_expenses.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    paid_date = db.Column(db.Date, nullable=False)
    payment_account = db.Column(db.String(40), nullable=False, default="", server_default="")
    note = db.Column(db.String(300), nullable=False, default="", server_default="")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    expense = db.relationship("ProjectExpense", backref=db.backref("payments", cascade="all, delete-orphan", lazy=True))
    created_by = db.relationship("User")

    def to_dict(self) -> dict:
        return {"id": self.id, "amount": float(self.amount), "paid_date": self.paid_date.isoformat(),
                "payment_account": self.payment_account, "note": self.note,
                "cash_from": _cash_from(CashPurchase.commission_payment_id, self.id),
                "created_by_name": self.created_by.name if self.created_by else None}


def _cash_from(column, value):
    """Whose allocated cash paid for this expense or commission part (app/project_cash.py), or None."""
    row = CashPurchase.query.filter(column == value, CashPurchase.status == "approved").first()
    return row.account.worker.name if row else None


class LeadDocument(db.Model):
    """The work order (BOQ) or purchase order uploaded at a lead's Work order & advance step (kohal,
    2026-10-26) - see constants.PROJECT_ATTACHMENT_TYPES for the doc_type values. Optional, and copied onto the
    project as ProjectDocument rows when the lead is won. Re-uploading a type replaces it."""

    __tablename__ = "lead_documents"
    __table_args__ = (db.UniqueConstraint("lead_id", "doc_type", name="uq_lead_documents_lead_type"),)

    id = db.Column(db.Integer, primary_key=True)
    lead_id = db.Column(db.Integer, db.ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True)
    doc_type = db.Column(db.String(30), nullable=False)
    filename = db.Column(db.String(80), nullable=False)
    uploaded_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    lead = db.relationship("Lead", back_populates="documents")

    def to_dict(self) -> dict:
        return {"doc_type": self.doc_type, "url": f"/uploads/lead_documents/{self.filename}", "created_at": _iso(self.created_at)}


class PetrolPayout(db.Model):
    """One ask for petrol money (kohal, 2026-11-04: "the petrol cash request should accumulate and the employee should
    have raise petrol cash request to admin so that once that is paid, it should settle whatever is paid and have the
    remaining showing") - the employee asks for any part of what they are owed, the admin pays an amount (which may be
    less than asked) from one of their accounts, and that amount settles against the balance: approved petrol, less
    whatever has been paid (per-day payments from before this existed, and these). `amount` is what was asked for,
    `amount_paid` what was actually paid."""

    __tablename__ = "petrol_payouts"

    id = db.Column(db.Integer, primary_key=True)
    user_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    amount_paid = db.Column(db.Numeric(14, 2), nullable=True)
    status = db.Column(db.String(10), nullable=False, default="requested", server_default="requested")   # requested | paid | rejected
    payment_account = db.Column(db.String(40), nullable=False, default="", server_default="")
    requested_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    decided_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    decided_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", foreign_keys=[user_code])
    decided_by = db.relationship("User", foreign_keys=[decided_by_code])

    def to_dict(self) -> dict:
        return {
            "id": self.id, "user_code": self.user_code, "user_name": self.user.name if self.user else None,
            "amount": float(self.amount), "amount_paid": float(self.amount_paid) if self.amount_paid is not None else None,
            "status": self.status, "payment_account": self.payment_account,
            "requested_at": _iso(self.requested_at), "decided_at": _iso(self.decided_at),
            "decided_by_name": self.decided_by.name if self.decided_by else None,
        }


class PetrolEntry(db.Model):
    """One check-in/out session's petrol claim (kohal, 2026-10-27: "at checkin time submit odometer pic and
    its reading as integer and at checkout submit odometer reading pic and its reading as integer... both
    should be mandatory if toggle is on... approved by admin or project manager... nex day, you can delete
    that pic so that the backend db does not get heavier... everyday petrol amount = diff in kilometer *4").

    Created at check-in (in_reading/in_photo), completed at check-out (out_reading/out_photo) - only then can
    an approver act on it, once, for the pair. The amount only counts once approved. The two photos are
    deleted (the filename cleared, the file removed) on a later day once the entry has been decided - see
    app/petrol.py's purge_old_photos; the readings, km and amount stay."""

    __tablename__ = "petrol_entries"
    __table_args__ = (db.UniqueConstraint("attendance_id", name="uq_petrol_entries_attendance"),)

    id = db.Column(db.Integer, primary_key=True)
    attendance_id = db.Column(db.Integer, db.ForeignKey("attendance.id", ondelete="CASCADE"), nullable=False)
    user_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="CASCADE"), nullable=False, index=True)
    work_date = db.Column(db.Date, nullable=False, index=True)
    in_reading = db.Column(db.Integer, nullable=False)
    in_photo = db.Column(db.String(80), nullable=True)
    out_reading = db.Column(db.Integer, nullable=True)
    out_photo = db.Column(db.String(80), nullable=True)
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")   # pending | approved | rejected
    approved_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    # Getting paid for it (kohal, 2026-10-30): once approved, the employee can ask for that amount in cash;
    # the admin or accountant approves it and records how it was paid. "" = not asked | requested | paid |
    # rejected (a rejected one can be asked for again).
    cash_status = db.Column(db.String(10), nullable=False, default="", server_default="")
    cash_requested_at = db.Column(db.DateTime, nullable=True)
    cash_decided_by_code = db.Column(db.String(4), nullable=True)
    cash_decided_at = db.Column(db.DateTime, nullable=True)
    cash_mode = db.Column(db.String(20), nullable=False, default="", server_default="")

    attendance = db.relationship("Attendance", backref=db.backref("petrol", uselist=False, cascade="all, delete-orphan", passive_deletes=True))
    user = db.relationship("User", foreign_keys=[user_code])
    approved_by = db.relationship("User", foreign_keys=[approved_by_code])

    @property
    def km(self):
        return self.out_reading - self.in_reading if self.out_reading is not None else None

    @property
    def amount(self):
        return Decimal(self.km) * Decimal(PETROL_RATE_PER_KM) if self.km is not None else None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "user_code": self.user_code, "user_name": self.user.name if self.user else None,
            "work_date": self.work_date.isoformat(),
            "project_title": self.attendance.project.title if self.attendance and self.attendance.project else None,
            "in_reading": self.in_reading, "out_reading": self.out_reading,
            "in_photo_url": f"/uploads/odometer/{self.in_photo}" if self.in_photo else None,
            "out_photo_url": f"/uploads/odometer/{self.out_photo}" if self.out_photo else None,
            "km": self.km, "amount": float(self.amount) if self.amount is not None else None,
            "status": self.status,
            "approved_by_name": self.approved_by.name if self.approved_by else None,
            "cash_status": self.cash_status, "cash_mode": self.cash_mode,
            "cash_requested_at": _iso(self.cash_requested_at), "cash_decided_at": _iso(self.cash_decided_at),
            "cash_decided_by_name": (db.session.get(User, self.cash_decided_by_code).name
                                     if self.cash_decided_by_code and db.session.get(User, self.cash_decided_by_code) else None),
        }


class ProjectDocument(db.Model):
    """One of the documents a project must have on file before it can close, once the final measurement is
    in (kohal, 2026-10-21: "need to mandatorily upload these 3 things once measure done = true. final
    estimate, work completion certi, final invoice") - see constants.PROJECT_DOCUMENT_TYPES for which
    doc_type values are required, and app/projects.py's close_project for the gate. Re-uploading the same
    doc_type replaces what was there, so there's at most one row per (project, doc_type)."""

    __tablename__ = "project_documents"
    __table_args__ = (db.UniqueConstraint("project_id", "doc_type", name="uq_project_documents_project_type"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    doc_type = db.Column(db.String(30), nullable=False)
    filename = db.Column(db.String(80), nullable=False)
    uploaded_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    project = db.relationship("Project", back_populates="documents")
    uploaded_by = db.relationship("User")

    def to_dict(self) -> dict:
        return {
            "doc_type": self.doc_type, "url": f"/uploads/project_documents/{self.filename}",
            "uploaded_by_name": self.uploaded_by.name if self.uploaded_by else None,
            "created_at": _iso(self.created_at),
        }


class ProjectStage(db.Model):
    """One of a project's fixed installation stages (see constants.PROJECT_STAGES) - a row only exists
    once the admin has set something on it (a day count and/or marked it done), same lazy pattern as
    ProjectDocument above; Project.stage_rows fills in the rest of the fixed list as untouched. kohal,
    2026-10-22: "admin will set the days and mark done" - days is a planned target shown to the client, not
    something that auto-advances done on its own."""

    __tablename__ = "project_stages"
    __table_args__ = (db.UniqueConstraint("project_id", "stage_key", name="uq_project_stages_project_stage"),)

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    stage_key = db.Column(db.String(40), nullable=False)
    days = db.Column(db.Integer, nullable=True)
    done = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    completed_at = db.Column(db.DateTime, nullable=True)
    # Why work on this stage has stalled (kohal, 2026-10-22: "add pause button after each stage. if paused
    # then whats the reason?") - current state only, not a log of every past pause; see constants.PAUSE_REASONS.
    paused = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    pause_reason = db.Column(db.String(30), nullable=True)
    pause_note = db.Column(db.Text, nullable=False, default="", server_default="")
    paused_at = db.Column(db.DateTime, nullable=True)
    # A free note from the admin on this stage (kohal, 2026-10-22: "add note at each step") - distinct from
    # pause_note above (that one only ever exists alongside a pause) and from PROJECT_STAGES' own fixed
    # per-stage hint text (constants.py's "note" item, the same for every project).
    remarks = db.Column(db.Text, nullable=False, default="", server_default="")
    # An optional "pay before this stage can be marked done" gate (kohal, 2026-10-22: "give an option of
    # adding 'add sheduled payment' checkbox after every step... only when that payment is marked as
    # recived it should move to next step"). Deliberately its own fields here, not a link into the
    # project's existing payment schedule (ProjectPayment) - that schedule is fully replaced wholesale
    # every time the Payment tab is saved (see update_project's `project.payments = [...]`), which would
    # silently orphan an id-based link the next time anyone touched it.
    payment_required = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    payment_amount = db.Column(db.Numeric(14, 2), nullable=True)
    payment_due_date = db.Column(db.Date, nullable=True)
    payment_received_at = db.Column(db.DateTime, nullable=True)

    project = db.relationship("Project", back_populates="stages")
    photos = db.relationship(
        "ProjectStagePhoto", back_populates="stage", cascade="all, delete-orphan",
        order_by="ProjectStagePhoto.created_at",
    )


class ProjectStagePhoto(db.Model):
    """One work photo for a project stage - see app/uploads.py. filename is the random name it's stored
    under, never the original."""

    __tablename__ = "project_stage_photos"

    id = db.Column(db.Integer, primary_key=True)
    stage_id = db.Column(db.Integer, db.ForeignKey("project_stages.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = db.Column(db.String(80), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    stage = db.relationship("ProjectStage", back_populates="photos")

    def to_dict(self) -> dict:
        return {"id": self.id, "url": f"/uploads/project_stages/{self.filename}"}


class FoodingAccount(db.Model):
    """A daily-wage worker's food allowance (kohal, 2026-10-18: "the admin or accountant will alot some
    money to the daily wages employee. 200 rs per day should be deducted daily for food automatically
    unless admin or accountant pauses that feature"). One per Worker, created the first time money is
    allotted to them.

    There is no scheduled job in this app to apply the daily 200 (PythonAnywhere's free plan has no cron -
    see app/deploy.py's own docstring) - instead, deducted_total/anchor_date are kept current by settle()
    below, called before every read or change, which simply catches the account up to today. allotted_total
    only ever grows (a top-up adds to it, kohal's own answer, rather than replacing it). The food keeps coming
    off once the balance is out, so remaining goes below zero (kohal, 2026-11-11: "let the fooding balance go
    negative and once the amount is credited to the employee, it should auto adjust the amount") - the next
    amount credited is simply netted against it, because remaining is always allotted_total - deducted_total.
    Only an account that has been funded at least once is charged; one made by pausing or resuming an
    employee nobody has allotted anything to stays at zero.

    A starting balance and date (kohal, 2026-11-13: "fooding starting date and starting balance which is similar to
    account starting date and balance") work like an account's opening balance (AccountOpening): the balance was
    opening_amount at the start of opening_date, and only what happened on or after that day counts. Nothing earlier is
    deleted - it is only left out (see app/fooding.py set_opening). Setting one also means food is charged from that day."""

    __tablename__ = "fooding_accounts"

    DAILY_AMOUNT = Decimal("200")
    # When the balance falls below one day's food, a top-up request of this size is raised for the admin to approve
    # (kohal, 2026-11-02: "only if fooding is <200, it should raise auto request for 1500rs").
    AUTO_TOPUP = Decimal("1500")

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    allotted_total = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    deducted_total = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    anchor_date = db.Column(db.Date, nullable=False, default=date.today)   # deducted_total is accurate as of this day
    is_paused = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    opening_amount = db.Column(db.Numeric(14, 2), nullable=True)           # the balance at the start of opening_date
    opening_date = db.Column(db.Date, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    worker = db.relationship("Worker", back_populates="fooding_account")
    entries = db.relationship(
        "FoodingEntry", back_populates="account", cascade="all, delete-orphan",
        order_by="FoodingEntry.entry_date.desc(), FoodingEntry.id.desc()",
    )

    deductions = db.relationship(
        "FoodingDeduction", back_populates="account", cascade="all, delete-orphan",
        order_by="FoodingDeduction.day.desc()",
    )

    def settle(self, today: date = None) -> None:
        """Bring deducted_total/anchor_date up to date for every day since anchor_date, at DAILY_AMOUNT a
        day - a no-op while paused, or for an account nobody has funded yet. The balance is allowed to go below zero (see the
        class docstring), so every day is charged in full."""
        today = today or date.today()
        if not self.is_paused and today > self.anchor_date and self.funded:
            # One FoodingDeduction per day, so the register can list each day's food (kohal, 2026-11-02).
            day = self.anchor_date
            while day < today:
                day += timedelta(days=1)
                self.deductions.append(FoodingDeduction(day=day, amount=self.DAILY_AMOUNT))
                self.deducted_total += self.DAILY_AMOUNT
        self.anchor_date = today

    @property
    def funded(self) -> bool:
        """Whether food is being charged: money has been credited, or a starting balance and date were set."""
        return self.opening_date is not None or self.allotted_total > 0

    def counts(self, day: date) -> bool:
        """Whether something dated `day` is part of the balance - everything is, unless a starting date says otherwise."""
        return self.opening_date is None or day >= self.opening_date

    @property
    def remaining(self) -> Decimal:
        """What is left - negative once the food has been charged past what was credited."""
        return self.allotted_total - self.deducted_total

    def to_dict(self) -> dict:
        return {
            "worker_id": self.worker_id, "worker_name": self.worker.name,
            "allotted_total": float(self.allotted_total), "deducted_total": float(self.deducted_total),
            "remaining": float(self.remaining), "is_paused": self.is_paused,
            "daily_amount": float(self.DAILY_AMOUNT),
            "opening_amount": float(self.opening_amount) if self.opening_amount is not None else None,
            "opening_date": self.opening_date.isoformat() if self.opening_date else None,
        }


class FoodingDeduction(db.Model):
    """One day's automatic food deduction from a FoodingAccount (see FoodingAccount.settle). Only days taken since
    this table existed are here - the register rebuilds earlier ones (app/fooding.py _daily_food)."""

    __tablename__ = "fooding_deductions"

    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("fooding_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    day = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)

    account = db.relationship("FoodingAccount", back_populates="deductions")


class FoodingEntry(db.Model):
    """One human-entered line against a FoodingAccount - money going in (kind="allot", with how it was
    paid) or going out for something other than the automatic daily food deduction (kind="expense" - kohal,
    2026-10-18: "the daily wages employee can also use the money for travelling or for any reason...
    add expense which will open a form... the amount, how was it paid and for what was it used").

    The account's own allotted_total/deducted_total still drive the running balance (an allot entry adds to
    the former, an expense entry adds to the latter, same as a top-up always did before this table existed)
    - this is purely the human-readable record of each of those changes: who it was, how it was paid, and
    (for an expense) what it was for. purpose is blank for an allot entry - there's nothing to explain."""

    __tablename__ = "fooding_entries"

    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("fooding_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)                   # allot | expense
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    payment_mode = db.Column(db.String(20), nullable=False)           # Cash | Online/UPI
    purpose = db.Column(db.String(200), nullable=False, default="", server_default="")
    entry_date = db.Column(db.Date, nullable=False)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    # An allotment is a request until the other of admin / accountant approves it (kohal, 2026-10-27: "if admin
    # gives, accountant can approve or vice versa") - pending | approved | rejected | cancelled. Only an
    # approved allot adds to the account's allotted_total. Every expense, and every entry from before this
    # existed, is 'approved'.
    status = db.Column(db.String(10), nullable=False, default="approved", server_default="approved")
    decided_by_code = db.Column(db.String(4), nullable=True)
    decided_at = db.Column(db.DateTime, nullable=True)

    account = db.relationship("FoodingAccount", back_populates="entries")
    created_by = db.relationship("User")

    AUTO_PURPOSE = "Automatic top-up"      # purpose of an allot the app raised itself, so it stays marked once decided

    @property
    def is_auto(self) -> bool:
        """An allot the app raised when the balance ran low (see fooding.raise_auto_topup) - not one a person asked for,
        and not an older entry that just has no creator recorded."""
        return self.kind == "allot" and self.purpose == self.AUTO_PURPOSE

    def to_dict(self) -> dict:
        decider = db.session.get(User, self.decided_by_code) if self.decided_by_code else None
        return {
            "id": self.id, "kind": self.kind, "amount": float(self.amount), "payment_mode": self.payment_mode,
            "purpose": self.purpose, "entry_date": self.entry_date.isoformat(),
            "created_by_name": self.created_by.name if self.created_by else None,
            "created_by_code": self.created_by_code, "status": self.status,
            "auto": self.is_auto,
            "decided_by_name": decider.name if decider else None, "decided_at": _iso(self.decided_at),
            "created_at": _iso(self.created_at),
            "worker_id": self.account.worker_id, "worker_name": self.account.worker.name,
        }


class CashAccount(db.Model):
    """A running tally of cash an employee has been handed to buy something with - fuel, a small stock
    top-up, whatever comes up (kohal, 2026-10-21: "many a times, admin gives money to employees to purchase
    a stock or fuel etc, we need to track that"). One per Worker, created the first time money is given to
    them - same shape as FoodingAccount, but deliberately without its settle()/anchor_date/DAILY_AMOUNT
    machinery: nothing here is ever deducted automatically, only when the employee logs what they actually
    bought *and* the admin approves it (kohal: "cash given by admin -> purchase recorded by employee and
    approved by admin ... -> once approved by admin then balance gets deducted") - closer to
    MaterialMovement's pending/approved lifecycle than to fooding's instant deduction.

    given_total only ever grows (a top-up adds to it, same answer kohal gave for fooding's own allotted_total
    - a later top-up tops up, it doesn't replace what's already there). spent_total only grows too, by an
    *approved* CashPurchase's own amount - never a pending or rejected one. remaining can go negative (an
    employee who spent more than they were given is owed the difference back) - unlike fooding's remaining,
    which floors at zero, there's no daily drip to worry about overshooting here."""

    __tablename__ = "cash_accounts"

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    given_total = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    spent_total = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    worker = db.relationship("Worker", back_populates="cash_account")
    topups = db.relationship(
        "CashTopup", back_populates="account", cascade="all, delete-orphan",
        order_by="CashTopup.entry_date.desc(), CashTopup.id.desc()",
    )
    purchases = db.relationship(
        "CashPurchase", back_populates="account", cascade="all, delete-orphan",
        order_by="CashPurchase.entry_date.desc(), CashPurchase.id.desc()",
    )

    @property
    def remaining(self) -> Decimal:
        return self.given_total - self.spent_total

    def to_dict(self) -> dict:
        return {
            "worker_id": self.worker_id, "worker_name": self.worker.name,
            "given_total": float(self.given_total), "spent_total": float(self.spent_total),
            "remaining": float(self.remaining),
        }


class CashRequest(db.Model):
    """An employee asking for cash, before any has ever been given or on top of what they already have
    (kohal, 2026-10-21: "add cash request for employees so that admin sees the request and then alocates...
    the flow is employee requests for cash, admin sees the request -> allocates money -> employees logs
    expense -> admin approves"). Purely the ask - giving the money still only ever happens through
    CashTopup/give() below, same action as if the admin had decided to hand it over unprompted; a request
    just closes itself out as "fulfilled" the moment give() is called with this request's id (kohal: "after
    clicking on that, it should open allocate form"), or the admin can turn it down outright instead
    (rejected), leaving nothing given. One pending request per worker at a time - a second ask on top of an
    unanswered one would just be noise, same reasoning as a pending purchase."""

    __tablename__ = "cash_requests"

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    note = db.Column(db.String(500), nullable=False, default="", server_default="")
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    resolved_at = db.Column(db.DateTime, nullable=True)
    resolved_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)

    worker = db.relationship("Worker", back_populates="cash_requests")
    resolved_by = db.relationship("User")

    def to_dict(self) -> dict:
        return {
            "id": self.id, "worker_id": self.worker_id, "worker_name": self.worker.name,
            "amount": float(self.amount), "note": self.note, "status": self.status,
            "created_at": _iso(self.created_at),
            "resolved_by_name": self.resolved_by.name if self.resolved_by else None,
            "resolved_at": _iso(self.resolved_at),
        }


class AccountTransfer(db.Model):
    """Money the admin moved between two of their own accounts (kohal, 2026-11-02: "a self transfer feature so that
    i can transfer money from one account to other ... the credit and debit should also take care of itself").
    One row is both sides: the Accounts view shows it as a debit on from_account and a credit on to_account."""

    __tablename__ = "account_transfers"

    id = db.Column(db.Integer, primary_key=True)
    from_account = db.Column(db.String(40), nullable=False)
    to_account = db.Column(db.String(40), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    note = db.Column(db.String(200), nullable=False, default="", server_default="")
    entry_date = db.Column(db.Date, nullable=False)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    created_by = db.relationship("User")


class AccountOpening(db.Model):
    """What an account held on a chosen day (kohal, 2026-11-08: "add bank account opening balance and opening balance date also so that
    the app calculates from that day and that amount all the credit and debit"). The Accounts view then ignores anything dated before
    `as_of` and starts the balance from `amount`. One row per account; saving again replaces it."""

    __tablename__ = "account_openings"

    id = db.Column(db.Integer, primary_key=True)
    account = db.Column(db.String(40), nullable=False, unique=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    as_of = db.Column(db.Date, nullable=False)
    updated_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class CashTopup(db.Model):
    """One "admin gave this employee cash" record - the human-readable ledger behind CashAccount.given_total,
    same relationship FoodingEntry has to FoodingAccount.allotted_total. Always applied immediately (the
    admin handing over cash is itself the fact, nothing to approve), unlike CashPurchase below."""

    __tablename__ = "cash_topups"

    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("cash_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    payment_mode = db.Column(db.String(20), nullable=False)           # Cash | Online/UPI
    note = db.Column(db.String(200), nullable=False, default="", server_default="")
    entry_date = db.Column(db.Date, nullable=False)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    account = db.relationship("CashAccount", back_populates="topups")
    created_by = db.relationship("User")

    def to_dict(self) -> dict:
        return {
            "id": self.id, "amount": float(self.amount), "payment_mode": self.payment_mode,
            "note": self.note, "entry_date": self.entry_date.isoformat(),
            "created_by_name": self.created_by.name if self.created_by else None,
        }


class CashPurchase(db.Model):
    """What an employee actually bought with cash they were given - waits on the admin (or accountant) to
    approve before it counts against the balance (kohal, 2026-10-21: "purchase recorded by employee and
    approved by admin ... once approved by admin then balance gets deducted"), same pending/approved/
    rejected shape as MaterialMovement, right down to banning self-approval (and self-rejection, same as
    material requests - deciding your own entry either way is still deciding it). A rejected one never
    touches spent_total - it was never real spending, same as a rejected material request never drew down
    stock.

    material_name is free text, not a Material FK - this has nothing to do with Inventory's own stock
    (fuel isn't a stock item, and a one-off purchase for a project doesn't belong on the material catalog
    just because this form happens to ask the same questions a stock-in does). quantity/unit are optional
    for the same reason - not everything bought has a clean count (a toll receipt, say)."""

    __tablename__ = "cash_purchases"

    id = db.Column(db.Integer, primary_key=True)
    account_id = db.Column(db.Integer, db.ForeignKey("cash_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    entry_date = db.Column(db.Date, nullable=False)
    material_name = db.Column(db.String(120), nullable=False)
    quantity = db.Column(db.Numeric(12, 2), nullable=True)
    unit = db.Column(db.String(20), nullable=False, default="", server_default="")
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    supplier = db.Column(db.String(120), nullable=False, default="", server_default="")
    note = db.Column(db.String(500), nullable=False, default="", server_default="")
    bill_filename = db.Column(db.String(80), nullable=True)
    # material | other (kohal, 2026-11-04) - an approved *material* purchase is stocked into Inventory on the spot;
    # movement_id is that stock-in (a plain id, no FK: if it is later deleted from Inventory the purchase stays).
    # Rows from before this existed are "other".
    category = db.Column(db.String(10), nullable=False, default="other", server_default="other")
    # Optional GST (kohal, 2026-11-04): `amount` is what was actually spent - cost plus GST - so the balance maths
    # never changes; gst_amount says how much of it was GST (the cost before GST is amount - gst_amount).
    gst_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default="0")
    gst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    movement_id = db.Column(db.Integer, nullable=True)
    # A material purchase: the store it is stocked into once approved (kohal, 2026-12-13). Empty for other expenses.
    store_id = db.Column(db.Integer, db.ForeignKey("stores.id"), nullable=True)
    # A project expense, or part of a commission, paid out of this person's cash (kohal, 2026-12-16 - app/project_cash.py): which project,
    # which commission when it is a part of one, and - once approved - what was written on the project. Plain ids, like movement_id.
    project_id = db.Column(db.Integer, nullable=True)
    commission_id = db.Column(db.Integer, nullable=True)
    project_expense_id = db.Column(db.Integer, nullable=True)
    commission_payment_id = db.Column(db.Integer, nullable=True)
    expense_category = db.Column(db.String(40), nullable=False, default="", server_default="")
    paid_to = db.Column(db.String(120), nullable=False, default="", server_default="")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")
    approved_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)

    account = db.relationship("CashAccount", back_populates="purchases")
    store = db.relationship("Store")
    created_by = db.relationship("User", foreign_keys=[created_by_code])
    approved_by = db.relationship("User", foreign_keys=[approved_by_code])

    def to_dict(self) -> dict:
        project = db.session.get(Project, self.project_id) if self.project_id else None
        return {
            "store_id": self.store_id, "store_name": self.store.name if self.store else None,
            "project_id": self.project_id, "project_code": project.code if project else None,
            "project_title": project.title if project else None, "commission_id": self.commission_id, "paid_to": self.paid_to,
            "id": self.id, "worker_id": self.account.worker_id, "worker_name": self.account.worker.name,
            "entry_date": self.entry_date.isoformat(), "material_name": self.material_name,
            "quantity": float(self.quantity) if self.quantity is not None else None, "unit": self.unit,
            "amount": float(self.amount), "supplier": self.supplier, "note": self.note,
            "category": self.category, "stocked": self.movement_id is not None,
            "gst_percent": float(self.gst_percent), "gst_amount": float(self.gst_amount),
            "bill_url": f"/uploads/cash_purchases/{self.bill_filename}" if self.bill_filename else None,
            "created_by_name": self.created_by.name if self.created_by else None,
            "created_at": _iso(self.created_at),
            "status": self.status,
            "approved_by_name": self.approved_by.name if self.approved_by else None,
            "approved_at": _iso(self.approved_at),
        }


class AdminPurchase(db.Model):
    """Something the admin bought directly (kohal, 2026-11-04) - paid from one of their own accounts, so there is no
    cash allotted to anyone and nothing to approve. Same shape as an employee's CashPurchase (category, material or
    free-text name, quantity/unit, GST, supplier, bill) plus `payment_account`. A material one is also stocked into
    Inventory straight away (movement_id is that stock-in); the Accounts page reads the debit from this row, for both
    categories, which is why that stock-in carries no account of its own. `amount` is what was paid - cost plus GST."""

    __tablename__ = "admin_purchases"

    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(10), nullable=False, default="other", server_default="other")
    # For "Other expenses": which kind (constants.EXPENSE_HEADS, kohal 2026-11-09); empty for a material purchase.
    expense_head = db.Column(db.String(60), nullable=False, default="", server_default="")
    entry_date = db.Column(db.Date, nullable=False)
    material_name = db.Column(db.String(120), nullable=False)
    quantity = db.Column(db.Numeric(12, 2), nullable=True)
    unit = db.Column(db.String(20), nullable=False, default="", server_default="")
    gst_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default="0")
    gst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    supplier = db.Column(db.String(120), nullable=False, default="", server_default="")
    note = db.Column(db.String(500), nullable=False, default="", server_default="")
    payment_account = db.Column(db.String(40), nullable=False)
    bill_filename = db.Column(db.String(80), nullable=True)
    movement_id = db.Column(db.Integer, nullable=True)
    # A material purchase: the store it was stocked into (kohal, 2026-12-13). Empty for other expenses.
    store_id = db.Column(db.Integer, db.ForeignKey("stores.id"), nullable=True)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    created_by = db.relationship("User")
    store = db.relationship("Store")

    def to_dict(self) -> dict:
        return {
            "store_id": self.store_id, "store_name": self.store.name if self.store else None,
            "id": self.id, "category": self.category, "expense_head": self.expense_head, "entry_date": self.entry_date.isoformat(),
            "material_name": self.material_name, "quantity": float(self.quantity) if self.quantity is not None else None,
            "unit": self.unit, "gst_percent": float(self.gst_percent), "gst_amount": float(self.gst_amount),
            "amount": float(self.amount), "supplier": self.supplier, "note": self.note,
            "payment_account": self.payment_account, "stocked": self.movement_id is not None,
            "bill_url": f"/uploads/admin_purchases/{self.bill_filename}" if self.bill_filename else None,
            "created_by_name": self.created_by.name if self.created_by else None,
        }


# The store every older stock entry belongs to (kohal, 2026-12-13: "the current inventory is of nagpur store"). It is row 1 of `stores`,
# put there by the migration (and by the test fixtures), so an entry that never named a store is simply a Nagpur one.
DEFAULT_STORE_ID = 1


class Store(db.Model):
    """A place stock is kept (kohal, 2026-12-13: Nagpur store, Dhanbad store and a Virtual local store). Every stock-in, issue and return
    names the store it moved in or out of (MaterialMovement.store_id), and how much of a material a store holds is worked out from
    those entries - see app/inventory.py's store_quantities. A virtual store has no shelves: it is for material bought locally and
    sent straight to a site."""

    __tablename__ = "stores"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), nullable=False, unique=True)
    is_virtual = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "is_virtual": self.is_virtual}


class Material(db.Model):
    """One kind of stock the business buys and uses on projects (cement, pipes, valves...), admin only for
    now. Stock on hand and its cost are kept right here, moved only through MaterialMovement entries below -
    a running balance, the same way a bank balance isn't re-summed from every transaction each time someone
    checks it. avg_rate is a weighted average cost per unit: a stock-in blends its own rate into it; usage
    just draws down the quantity at whatever that average already is, so it never needs a rate typed in."""

    __tablename__ = "materials"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    unit = db.Column(db.String(20), nullable=False, default="", server_default="")   # bags, kg, pcs, mtr...
    stock_qty = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    avg_rate = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    notes = db.Column(db.String(400), nullable=False, default="", server_default="")
    # How often this material goes into a job - "every_project" / "special_project" / "occasional", or ""
    # for not set yet. A small fixed set (see app/inventory.py's FREQUENCY_CHOICES), so this stores the key,
    # not a display label.
    frequency = db.Column(db.String(20), nullable=False, default="", server_default="")
    # Which fire-protection system(s) it's used in - Hydrant, Pump house, Sprinkler, Fire alarm, Portable
    # devices, or a typed-in "Other" - a material can span more than one, so this is a JSON list of strings
    # in a plain text column rather than its own table; see Material.used_in_list / app/inventory.py.
    used_in = db.Column(db.Text, nullable=False, default="", server_default="")
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    movements = db.relationship(
        "MaterialMovement", back_populates="material", cascade="all, delete-orphan",
        order_by="MaterialMovement.entry_date.desc(), MaterialMovement.id.desc()",
    )

    @property
    def code(self) -> str:
        # The item's own business key - shown everywhere instead of the raw database id. Derived from id,
        # like Project.code, so it's unique and immutable for free - no stored column to keep in sync.
        return f"MAT-{self.id:04d}"

    @property
    def stock_value(self):
        return (self.stock_qty * self.avg_rate).quantize(Decimal("0.01"))

    @property
    def used_in_list(self) -> list:
        return json.loads(self.used_in) if self.used_in else []

    @property
    def pending_requested_qty(self) -> Decimal:
        """Still owed to pending issue requests (kohal, 2026-10-17: "a flag for that material saying we need
        min of 2 of these next time we stock in") - the total a stock-in should cover at minimum to clear
        every project waiting on this material, not just get stock_qty back above zero."""
        return sum((mv.quantity for mv in self.movements if mv.kind == "out" and mv.status == "pending"),
                   start=Decimal("0"))

    def to_dict(self) -> dict:
        return {
            "id": self.id, "code": self.code, "name": self.name, "unit": self.unit,
            "stock_qty": float(self.stock_qty), "avg_rate": float(self.avg_rate),
            "stock_value": float(self.stock_value), "notes": self.notes, "is_active": self.is_active,
            "frequency": self.frequency, "used_in": self.used_in_list,
            "pending_requested_qty": float(self.pending_requested_qty),
        }


class Tool(db.Model):
    """A kind of tool or equipment the company owns (kohal, 2026-12-17: "tools and equipment management"). How many there are, and where they
    are, is never stored here - it is worked out from the approved ToolEntry rows (app/tools.py), so it cannot drift from them."""

    __tablename__ = "tools"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    description = db.Column(db.String(300), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class ToolEntry(db.Model):
    """One thing that happened to a tool: bought (into the store), given to a mistri, taken back from one (damaged or for repair), or moved from
    one mistri to another. A project manager's entry waits for the admin (status pending) and changes no count until approved; the admin's own is
    approved at once. A mistri is a daily-wage Worker, kept here as a plain id plus the name at the time (nothing stops the worker record changing
    later, and the history should still read the same). A purchase by the admin names the bank account it was paid from (the Accounts page
    reads the debit from here); one by anyone else comes off their own allocated cash when approved, and cash_purchase_id is the entry that
    puts in their cash history."""

    __tablename__ = "tool_entries"

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(10), nullable=False, index=True)           # purchase | assign | remove | move
    tool_id = db.Column(db.Integer, db.ForeignKey("tools.id"), nullable=False, index=True)
    qty = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    entry_date = db.Column(db.Date, nullable=False)
    from_worker_id = db.Column(db.Integer, nullable=True, index=True)
    from_name = db.Column(db.String(120), nullable=False, default="", server_default="")
    to_worker_id = db.Column(db.Integer, nullable=True, index=True)
    to_name = db.Column(db.String(120), nullable=False, default="", server_default="")
    rate = db.Column(db.Numeric(14, 2), nullable=True)
    amount = db.Column(db.Numeric(14, 2), nullable=True)
    supplier = db.Column(db.String(120), nullable=False, default="", server_default="")
    payment_account = db.Column(db.String(40), nullable=False, default="", server_default="")
    purpose = db.Column(db.String(200), nullable=False, default="", server_default="")     # the purpose of a removal, the reason for a movement
    remark = db.Column(db.String(500), nullable=False, default="", server_default="")
    cash_purchase_id = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    approved_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)

    tool = db.relationship("Tool")
    created_by = db.relationship("User", foreign_keys=[created_by_code])

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "tool_id": self.tool_id, "tool_name": self.tool.name, "qty": self.qty,
            "entry_date": self.entry_date.isoformat(), "from_worker_id": self.from_worker_id, "from_name": self.from_name,
            "to_worker_id": self.to_worker_id, "to_name": self.to_name,
            "rate": float(self.rate) if self.rate is not None else None, "amount": float(self.amount) if self.amount is not None else None,
            "supplier": self.supplier, "payment_account": self.payment_account, "purpose": self.purpose, "remark": self.remark,
            "status": self.status, "created_by": self.created_by.name if self.created_by else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Supplier(db.Model):
    """Who a material was bought from - its own short list (like Role), built up as stock-in entries name
    a new one, rather than typed fresh every time."""

    __tablename__ = "suppliers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False, unique=True)
    # Who to pay and how (kohal, 2026-11-04) - both optional; "Make payment" fills them in and saves any change.
    phone = db.Column(EncryptedText, nullable=True)
    upi_id = db.Column(EncryptedText, nullable=True)
    # The rest of who they are, and what was already owed to them in the ledger kept before this app (kohal, 2026-11-05:
    # "a field called starting balance ... since we had this ledger earlier and we are migrating to the app") - what is
    # owed now is this plus the credit stock-ins, less the payments.
    contact_person = db.Column(db.String(120), nullable=False, default="", server_default="")
    email = db.Column(EncryptedText, nullable=True)
    gstin = db.Column(db.String(20), nullable=False, default="", server_default="")
    address = db.Column(EncryptedText, nullable=True)
    opening_balance = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class SupplierPayment(db.Model):
    """A payment the admin made to a supplier against what is owed on credit stock-ins (kohal, 2026-11-04). What is
    still owed is the credit stock-ins' total cost minus these. Paid from one of the admin's own accounts, so the
    Accounts page shows it as a debit there; `mode` is how it went (Cash, UPI, Bank transfer, Cheque)."""

    __tablename__ = "supplier_payments"

    id = db.Column(db.Integer, primary_key=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    payment_account = db.Column(db.String(40), nullable=False)
    mode = db.Column(db.String(20), nullable=False)
    note = db.Column(db.String(200), nullable=False, default="", server_default="")
    entry_date = db.Column(db.Date, nullable=False)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    supplier = db.relationship("Supplier", backref=db.backref("payments", cascade="all, delete-orphan", passive_deletes=True))
    created_by = db.relationship("User")

    def to_dict(self) -> dict:
        return {"id": self.id, "amount": float(self.amount), "payment_account": self.payment_account, "mode": self.mode,
                "note": self.note, "entry_date": self.entry_date.isoformat(),
                "created_by_name": self.created_by.name if self.created_by else None}


class MaterialUnit(db.Model):
    """The unit a material is counted in (Meter, EA, LOT...) - its own short list, same idea as Supplier,
    seeded with the usual set and grown whenever someone types a new one on Add/Edit material. Material.unit
    itself stays a plain string (see Material) - this table only backs the picker's suggestions, so a typo
    or a one-off unit never needs a migration."""

    __tablename__ = "material_units"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(20), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class MaterialMovement(db.Model):
    """One stock-in (a purchase or receipt) or stock-out (issued to a project) entry for a material - a
    ledger, so the stock and value on the Material row can always be traced back to where they came from
    or where they went.

    Some movements need sign-off before they count: a stock-in ('in') from someone who isn't themselves an
    accountant/office assistant needs approval from one (kohal, 2026-10-16). An issue ('out') always starts
    'pending', as a project's own request (`requested=True`) - the requester can never be the one to approve
    it, no matter what access they otherwise have (kohal, 2026-10-19: "creator user cannot be approval").
    Approved from Inventory's own Material requests tab by anyone *else* with Inventory access, who records
    there who physically took it out, how it was transported and when (given_by_worker_id/transport_mode/
    transported_at). Approving less than what was asked for (not enough in stock) splits it: this row
    becomes the approved amount, and a new 'pending' row for the shortfall takes its place, surfacing again
    once there's enough stock - see inventory.py's approve_material_request.

    A project can also ask for the reverse (kohal, 2026-10-20: "whatever material is requested by the site
    supervisor, some of them are not used in the project, so there should be a return to inventory request
    as well") - a return is a stock-*in* (`kind='in'`) that also carries `project_id` and `requested=True`,
    the one place `project_id` means anything for an 'in' row at all. Same request/approve shape as an
    issue, reusing the exact same `requested`/approval machinery, except: the quantity is capped at what's
    still actually out at that project for that material (see app/projects.py's _net_issued), there's no
    stock ceiling to hit on approval (adding stock can't go negative), and approving less than claimed just
    corrects the quantity down - no shortfall remainder row, there's nothing still owed anyone the way an
    under-stocked issue has. given_by_worker_id/transport_mode there record who received it back and how,
    not who took it out.

    `requested` used to also tell a project's own issue request apart from a direct issue straight from
    Inventory itself - a shortcut, self-approved on the spot, that existed briefly (kohal, 2026-10-17 to
    2026-10-19, `requested=False`) before being removed entirely ("even issue to project should have the
    same process as material request") in favour of always going through a request. A `requested=False` row
    still on file from that era is historical only - still visible on its material's own movement history,
    just never in the Material requests tab, same as always.

    A movement stays `status='pending'` - excluded from _recompute_material's replay, so it has no effect on
    stock_qty/avg_rate at all - until approved. Rejected the same way, permanently. Every movement from
    before any of this existed is 'approved'."""

    __tablename__ = "material_movements"

    id = db.Column(db.Integer, primary_key=True)
    material_id = db.Column(db.Integer, db.ForeignKey("materials.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)                                        # in | out
    quantity = db.Column(db.Numeric(14, 2), nullable=False)
    rate = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")      # purchase cost per unit
    amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")    # quantity * rate, pre-GST
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    note = db.Column(db.String(200), nullable=False, default="", server_default="")         # "Remarks"
    entry_date = db.Column(db.Date, nullable=False)
    # Stock-in only (a material can be bought from a different supplier, on different terms, each time, so
    # these live on the movement, not the material itself) - stock on hand is still valued at `rate`
    # (pre-GST), unaffected by any of this; it's kept purely for the paper trail.
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True)
    bill_no = db.Column(db.String(60), nullable=False, default="", server_default="")
    payment_mode = db.Column(db.String(10), nullable=False, default="", server_default="")  # credit | cash
    # Which account a cash purchase was paid from (constants.PAYMENT_ACCOUNTS) - empty for credit and for older entries.
    payment_account = db.Column(db.String(30), nullable=False, default="", server_default="")
    gst_percent = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default="0")
    gst_amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")    # amount * gst_percent / 100
    total_cost = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")    # amount + gst_amount
    bill_filename = db.Column(db.String(80), nullable=True)
    # A project's own request only (issue or return, see the class docstring) - who physically took the
    # material out of the store (or received it back in), not who happened to be signed in and recorded
    # the entry (created_by_code, below); how it travelled between the store and the project, and when that
    # actually happened - filled in at approval time (kohal, 2026-10-17).
    given_by_worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="SET NULL"), nullable=True, index=True)
    transport_mode = db.Column(db.String(40), nullable=False, default="", server_default="")
    transported_at = db.Column(db.DateTime, nullable=True)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    # Approval (see the class docstring) - pending | approved | rejected.
    status = db.Column(db.String(10), nullable=False, default="approved", server_default="approved")
    approved_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    # A project's own request - an issue ('out') to it, or a return ('in') from it back to stock - vs a
    # direct stock-in with no project involved at all (see the class docstring). Always False for a plain
    # stock-in purchase.
    requested = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    # Which store this moved in to / out of (kohal, 2026-12-13). Older entries are all the Nagpur store - see DEFAULT_STORE_ID.
    store_id = db.Column(db.Integer, db.ForeignKey("stores.id"), nullable=False, default=DEFAULT_STORE_ID,
                         server_default=str(DEFAULT_STORE_ID), index=True)

    material = db.relationship("Material", back_populates="movements")
    store = db.relationship("Store")
    project = db.relationship("Project")
    supplier = db.relationship("Supplier")
    given_by = db.relationship("Worker")
    created_by = db.relationship("User", foreign_keys=[created_by_code])
    approved_by = db.relationship("User", foreign_keys=[approved_by_code])

    def to_dict(self) -> dict:
        return {
            "id": self.id, "material_id": self.material_id, "kind": self.kind,
            "store_id": self.store_id, "store_name": self.store.name if self.store else None,
            "quantity": float(self.quantity), "rate": float(self.rate), "amount": float(self.amount),
            "project_id": self.project_id, "project_title": self.project.title if self.project else None,
            "project_code": self.project.code if self.project else None,
            "note": self.note, "entry_date": self.entry_date.isoformat(),
            "supplier_id": self.supplier_id, "supplier_name": self.supplier.name if self.supplier else None,
            "bill_no": self.bill_no, "payment_mode": self.payment_mode, "payment_account": self.payment_account,
            "gst_percent": float(self.gst_percent), "gst_amount": float(self.gst_amount),
            "total_cost": float(self.total_cost),
            "bill_url": f"/uploads/materials/{self.bill_filename}" if self.bill_filename else None,
            "given_by_worker_id": self.given_by_worker_id, "given_by_name": self.given_by.name if self.given_by else None,
            "transport_mode": self.transport_mode, "transported_at": _iso(self.transported_at),
            "created_by_name": self.created_by.name if self.created_by else None,
            "created_at": _iso(self.created_at),
            "status": self.status,
            "requested": self.requested,
            "approved_by_name": self.approved_by.name if self.approved_by else None,
            "approved_at": _iso(self.approved_at),
        }


class Pincode(db.Model):
    """Pincode to state / district / city. Filled from India Post the first time a pincode is used,
    then served from here. Rows can be corrected directly in the database."""

    __tablename__ = "pincodes"

    pincode = db.Column(db.String(6), primary_key=True)
    state = db.Column(db.String(80), nullable=False)
    district = db.Column(db.String(80), nullable=False)
    city = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class _NamedOption(db.Model):
    """One row per dropdown choice. Edit the rows directly in the database, the app only reads them."""

    __abstract__ = True

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default="1")

    @classmethod
    def active_names(cls) -> list:
        rows = cls.query.filter_by(is_active=True).order_by(cls.sort_order, cls.name).all()
        return [r.name for r in rows]


class Service(_NamedOption):
    __tablename__ = "services"


class LeadSource(_NamedOption):
    __tablename__ = "lead_sources"


class SiteCategory(_NamedOption):
    __tablename__ = "site_categories"


class SiteCategoryRequest(db.Model):
    """A site category someone typed in that isn't on the list yet. It only becomes a real category once the
    admin approves it on the Me tab; the admin can instead point it at an existing one, in which case every
    survey and client that used the typed name is changed to that one."""

    __tablename__ = "site_category_requests"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), nullable=False, index=True)
    requested_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    status = db.Column(db.String(12), nullable=False, default="pending", server_default="pending", index=True)
    target = db.Column(db.String(60), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    requested_by = db.relationship("User")


class Module(db.Model):
    """A service listed in the sidebar (Leads, later attendance, manpower, ...). Edited in the database.
    in_nav=False is for a permission gate that isn't one of those tiles - Users & roles and Employee
    management live under their own "Manage" section on the Me hub instead (see _me_links.html), not mixed
    in with Clients/Projects/etc.; check_module still works on them exactly the same way."""

    __tablename__ = "modules"

    key = db.Column(db.String(30), primary_key=True)
    name = db.Column(db.String(60), nullable=False)
    icon = db.Column(db.String(30), nullable=False, default="grid", server_default="grid")
    path = db.Column(db.String(120), nullable=False)
    sort_order = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default="1")
    admin_only = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    in_nav = db.Column(db.Boolean, nullable=False, default=True, server_default="1")


class Setting(db.Model):
    """Single-value app settings (currency, country_code), one row each. Edited in the database."""

    __tablename__ = "settings"

    key = db.Column(db.String(50), primary_key=True)
    value = db.Column(db.Text, nullable=False, default="")

    @staticmethod
    def all() -> dict:
        stored = {s.key: s.value for s in Setting.query.all()}
        return {k: stored.get(k, default) for k, default in DEFAULT_SETTINGS.items()}


def settings_for_client() -> dict:
    s = Setting.all()
    return {
        "currency": s["currency"],
        "country_code": s["country_code"],
        "services": Service.active_names(),
        "sources": LeadSource.active_names(),
        "site_categories": SiteCategory.active_names(),
    }


class Attendance(db.Model):
    """One check-in/check-out session. Someone can check in and out more than once in a day (a lunch
    break, a second site) - so there can be more than one row per person per work_date, each one session;
    grouped back into a day's sessions for display (see app/attendance.py and the history view). At most
    one of a person's rows for a given day has no check_out_at yet - that's the session they're currently
    in, if any (see check_in below, which refuses a second one while one is still open). project_id is who
    they worked for that session and is optional, for office staff with no site to pick.

    Needs sign-off before it counts (kohal, 2026-10-16): the admin, Company Director, that project's
    manager, or a site supervisor currently checked into that exact project can approve it; office/marketing
    work (no project) needs the admin or Company Director specifically, since there's no project to approve
    against (see auth.can_approve_attendance). The check-in/check-out itself is never blocked by this -
    `status='pending'` only excludes a record from day/week counts and summaries until approved, same as a
    pending MaterialMovement is excluded from stock; see _recompute_material's sibling reasoning. Rejected,
    permanently, the same way. Every existing record, from before this existed, is 'approved'."""

    __tablename__ = "attendance"

    id = db.Column(db.Integer, primary_key=True)
    user_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="CASCADE"), nullable=False, index=True)
    work_date = db.Column(db.Date, nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    check_in_at = db.Column(db.DateTime, nullable=False)
    check_in_lat = db.Column(db.Float, nullable=True)
    check_in_lng = db.Column(db.Float, nullable=True)
    check_out_at = db.Column(db.DateTime, nullable=True)
    notes = db.Column(db.String(400), nullable=False, default="", server_default="")
    # With no project: "" is office work, "marketing" is marketing work.
    work_kind = db.Column(db.String(20), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    # Approval (see the class docstring) - pending | approved | rejected.
    status = db.Column(db.String(10), nullable=False, default="approved", server_default="approved")
    approved_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)
    # When the person themselves has seen a rejection, so the popup (app/static/js/common.js) only shows it
    # once (kohal, 2026-10-20: "a popup as soon as attendance was rejected so that user knows" - the session
    # stayed open with no sign of this at all otherwise, see the Attendance page's own rejected-session
    # banner for the other half of that fix). Meaningless unless status == 'rejected'.
    rejection_seen_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", foreign_keys=[user_code])
    project = db.relationship("Project")
    approved_by = db.relationship("User", foreign_keys=[approved_by_code])

    @property
    def hours(self):
        if not self.check_out_at:
            return None
        return round((self.check_out_at - self.check_in_at).total_seconds() / 3600, 1)

    @property
    def check_in_map_url(self):
        if self.check_in_lat is None or self.check_in_lng is None:
            return None
        return f"https://maps.google.com/?q={self.check_in_lat},{self.check_in_lng}"

    def to_dict(self) -> dict:
        return {
            "id": self.id, "user_code": self.user_code, "user_name": self.user.name if self.user else None,
            "work_date": self.work_date.isoformat(), "project_id": self.project_id,
            "project_title": self.project.title if self.project else None,
            "project_code": self.project.code if self.project else None,
            "work_kind": self.work_kind,
            # What they were working on, in words: the project, or marketing / office work.
            "work_label": self.project.title if self.project else ("Marketing work" if self.work_kind == "marketing" else "Office work"),
            "check_in_at": _iso(self.check_in_at), "check_out_at": _iso(self.check_out_at),
            "check_in_lat": self.check_in_lat, "check_in_lng": self.check_in_lng,
            "check_in_map_url": self.check_in_map_url,
            "notes": self.notes, "hours": self.hours,
            "status": self.status,
            "approved_by_name": self.approved_by.name if self.approved_by else None,
            "approved_at": _iso(self.approved_at),
        }


class AbsenceRequest(db.Model):
    """A daily-wage worker telling the office they won't be in on a future day, from the check-in tab
    itself (kohal, 2026-10-19: "For absent provide option within check in tab ... Absent should be inform 1
    day before") - a heads-up that waits for the admin or a project manager to see and act on, same shape as
    a pending Attendance record, but it's never turned into one: there's nothing to check in or out of if
    they never show up. Not tied to any one project - they're saying they won't be in at all that day, not
    which site they're skipping."""

    __tablename__ = "absence_requests"
    __table_args__ = (db.UniqueConstraint("user_code", "for_date", name="uq_absence_requests_user_date"),)

    id = db.Column(db.Integer, primary_key=True)
    user_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="CASCADE"), nullable=False, index=True)
    for_date = db.Column(db.Date, nullable=False, index=True)
    reason = db.Column(db.String(200), nullable=False, default="", server_default="")
    # pending | approved | rejected - same vocabulary as Attendance.status.
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    decided_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    decided_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", foreign_keys=[user_code])
    decided_by = db.relationship("User", foreign_keys=[decided_by_code])

    def to_dict(self) -> dict:
        return {
            "id": self.id, "user_code": self.user_code, "user_name": self.user.name if self.user else None,
            "for_date": self.for_date.isoformat(), "reason": self.reason, "status": self.status,
            "created_at": _iso(self.created_at),
            "decided_by_name": self.decided_by.name if self.decided_by else None,
            "decided_at": _iso(self.decided_at),
        }


class LeaveRequest(db.Model):
    """A salaried employee asking for sick or casual leave (kohal, 2026-11-08: "there are 6 sick leaves and 12 casual leaves for
    salaried employees ... during attendance, there should be a tab of applying for any kind of leave and the request should goto
    admin, once approved, it should be deducted and employee should be considered on that leave"). Leave builds up monthly over an
    April-March year; see app/leaves.py. `days` is the working days asked for (Sundays are already paid days off, so never
    counted). On approval, `deducted_days` come off the balance; any days beyond the balance are the admin's call - paid anyway
    (`extra_paid_days`) or unpaid (`unpaid_days`, cut from the salary like an absence)."""

    __tablename__ = "leave_requests"

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)                                   # sick | casual
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    days = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(300), nullable=False, default="", server_default="")
    # pending | approved | rejected | cancelled (withdrawn by the employee while still pending)
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")
    deducted_days = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    extra_paid_days = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    unpaid_days = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    decision_note = db.Column(db.String(300), nullable=False, default="", server_default="")
    requested_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    decided_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    decided_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    worker = db.relationship("Worker", backref=db.backref("leave_requests", cascade="all, delete-orphan", lazy=True))
    decided_by = db.relationship("User", foreign_keys=[decided_by_code])

    def to_dict(self) -> dict:
        return {
            "id": self.id, "worker_id": self.worker_id, "worker_name": self.worker.name if self.worker else None,
            "kind": self.kind, "start_date": self.start_date.isoformat(), "end_date": self.end_date.isoformat(), "days": self.days,
            "reason": self.reason, "status": self.status, "deducted_days": self.deducted_days,
            "extra_paid_days": self.extra_paid_days, "unpaid_days": self.unpaid_days, "decision_note": self.decision_note,
            "decided_by_name": self.decided_by.name if self.decided_by else None, "decided_at": _iso(self.decided_at),
            "created_at": _iso(self.created_at),
        }


class WorkAssignment(db.Model):
    """Next-day work scheduling (kohal, 2026-10-19): a project manager, the accountant, or the admin
    allots a worker's work for a given day - against a project ('field'), or a location ('office') for
    office staff - and it waits for the admin specifically to approve before the assigned worker sees it on
    their own Me hub (never Company Director or anyone else who stands in for "admin" elsewhere in this
    app - see auth.can_approve_work_assignment). The admin's own entries are approved immediately, same
    self-approval shortcut as Attendance's own check-in. Whoever's assigned needs a login (worker_code) to
    actually see the alert - someone tracked only via the WhatsApp group has nothing to see it on."""

    __tablename__ = "work_assignments"

    id = db.Column(db.Integer, primary_key=True)
    for_date = db.Column(db.Date, nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)                     # field | office
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True)
    location = db.Column(db.String(120), nullable=False, default="", server_default="")
    task = db.Column(db.String(300), nullable=False, default="", server_default="")
    # pending | approved | rejected - same vocabulary as Attendance.status.
    status = db.Column(db.String(10), nullable=False, default="pending", server_default="pending")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    approved_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)

    worker = db.relationship("Worker")
    project = db.relationship("Project")
    created_by = db.relationship("User", foreign_keys=[created_by_code])
    approved_by = db.relationship("User", foreign_keys=[approved_by_code])

    def to_dict(self) -> dict:
        return {
            "id": self.id, "for_date": self.for_date.isoformat(), "kind": self.kind,
            "worker_id": self.worker_id, "worker_name": self.worker.name if self.worker else None,
            "project_id": self.project_id, "project_title": self.project.title if self.project else None,
            "location": self.location, "task": self.task, "status": self.status,
            "created_by_name": self.created_by.name if self.created_by else None,
            "created_at": _iso(self.created_at),
            "approved_by_name": self.approved_by.name if self.approved_by else None,
            "approved_at": _iso(self.approved_at),
        }


class Announcement(db.Model):
    """A message from the admin to a chosen set of employees (kohal, 2026-10-19: "rename work plan to work
    plan and announcements... choose the employees... and a message to send them. the selected users should
    get a pop up as soon as they open the app and a cut option to remove the popup") - sent immediately on
    creation, no approval step (unlike a WorkAssignment, this is purely informational, nothing to sign off
    on). Who actually got it, and who's dismissed it, lives on AnnouncementRecipient - one row per chosen
    employee, not just a list on this row, so "seen it" can be tracked per person."""

    __tablename__ = "announcements"

    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.String(500), nullable=False)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    created_by = db.relationship("User", foreign_keys=[created_by_code])
    recipients = db.relationship(
        "AnnouncementRecipient", back_populates="announcement", cascade="all, delete-orphan",
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id, "message": self.message,
            "created_by_name": self.created_by.name if self.created_by else None,
            "created_at": _iso(self.created_at),
            "recipient_count": len(self.recipients),
            "dismissed_count": sum(1 for r in self.recipients if r.dismissed_at is not None),
        }


class AnnouncementRecipient(db.Model):
    """One chosen employee's own copy of an Announcement - only ever created for a Worker with a login
    (user_code), since there's no app for someone tracked only via WhatsApp to open and see this in. Stays
    on record once dismissed (dismissed_at set), rather than being deleted, so "how many have seen it" means
    something on the announcement's own history."""

    __tablename__ = "announcement_recipients"
    __table_args__ = (db.UniqueConstraint("announcement_id", "user_code", name="uq_announcement_recipients_user"),)

    id = db.Column(db.Integer, primary_key=True)
    announcement_id = db.Column(db.Integer, db.ForeignKey("announcements.id", ondelete="CASCADE"), nullable=False, index=True)
    user_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="CASCADE"), nullable=False, index=True)
    dismissed_at = db.Column(db.DateTime, nullable=True)

    announcement = db.relationship("Announcement", back_populates="recipients")
    user = db.relationship("User")


class PlannerMeeting(db.Model):
    """The admin's meeting planner (kohal, 2026-11-16: "a meeting planner and scheduler (auto and manual scheduler) for admin to plan the day and
    meetings for future") - one row per meeting with the fields of his meeting sheet: the date it was logged, client name, address, contact no,
    purpose, place, date and time of the meeting, the remark or feedback afterwards, and the next scheduled plan. Admin only (see app/planner.py).
    The time may be left empty - the auto scheduler then fits it into a free slot of its day. A "next plan" with a date becomes a follow-up meeting
    of its own (follow_up_of_id points back at the meeting it came from). A meeting is never deleted, only marked cancelled."""

    __tablename__ = "planner_meetings"

    id = db.Column(db.Integer, primary_key=True)
    # client_meeting | call (kohal, 2026-11-16: "client meeting, site visit, call to make, work to do" - the first two are meetings, the last two tasks)
    kind = db.Column(db.String(20), nullable=False, default="client_meeting", server_default="client_meeting")
    # Where its tile sits in the day (kohal, 2026-11-16: "a tile system which can be dragged and moved up or down") - one order shared with the day's tasks.
    position = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    logged_on = db.Column(db.Date, nullable=False)                                   # the sheet's "Date" - the day it was entered
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id", ondelete="SET NULL"), nullable=True)
    client_name = db.Column(db.String(160), nullable=False)
    address = db.Column(EncryptedText, nullable=False, default="", server_default="")
    contact_no = db.Column(EncryptedText, nullable=False, default="", server_default="")
    purpose = db.Column(db.String(300), nullable=False, default="", server_default="")
    place = db.Column(db.String(200), nullable=False, default="", server_default="")
    meeting_date = db.Column(db.Date, nullable=False, index=True)
    meeting_time = db.Column(db.Time, nullable=True)                                 # None = not placed yet, the auto scheduler can place it
    duration_min = db.Column(db.Integer, nullable=False, default=60, server_default="60")           # no longer asked for (kohal, 2026-11-16: "remove how long")
    status = db.Column(db.String(10), nullable=False, default="planned", server_default="planned")     # planned | done | cancelled
    remark = db.Column(db.Text, nullable=False, default="", server_default="")        # remark or feedback of the meeting
    next_plan = db.Column(db.String(500), nullable=False, default="", server_default="")
    next_date = db.Column(db.Date, nullable=True)
    follow_up_of_id = db.Column(db.Integer, db.ForeignKey("planner_meetings.id", ondelete="SET NULL"), nullable=True)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    client = db.relationship("Client")

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "position": self.position, "logged_on": self.logged_on.isoformat(), "client_id": self.client_id, "client_name": self.client_name,
            "address": self.address, "contact_no": self.contact_no, "purpose": self.purpose, "place": self.place,
            "meeting_date": self.meeting_date.isoformat(), "meeting_time": self.meeting_time.strftime("%H:%M") if self.meeting_time else None,
            "status": self.status, "remark": self.remark,
            "next_plan": self.next_plan, "next_date": self.next_date.isoformat() if self.next_date else None,
            "follow_up_of_id": self.follow_up_of_id,
        }


class PlannerTask(db.Model):
    """A simple to-do on the admin's planner day (call someone, check something) - untimed until the auto scheduler or the admin gives it a time."""

    __tablename__ = "planner_tasks"

    id = db.Column(db.Integer, primary_key=True)
    task_date = db.Column(db.Date, nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False, default="site_visit", server_default="site_visit")      # site_visit | work
    position = db.Column(db.Integer, nullable=False, default=0, server_default="0")                         # see PlannerMeeting.position
    title = db.Column(db.String(300), nullable=False)
    task_time = db.Column(db.Time, nullable=True)
    duration_min = db.Column(db.Integer, nullable=False, default=30, server_default="30")           # no longer asked for, see PlannerMeeting
    done = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "position": self.position, "task_date": self.task_date.isoformat(), "title": self.title,
                "task_time": self.task_time.strftime("%H:%M") if self.task_time else None, "done": self.done}


class Worker(db.Model):
    """A field worker or office staff member who does not sign in to the app - tracked instead from the
    WhatsApp group they mark their attendance in. Separate from User: becomes a User only if ever given
    a login.
    category (manpower/staff) still decides who the Leads module offers as a surveyor or "enquired by"
    (see app/api.py - only "staff" shows up there) - that's a real, separate meaning from role_key, which
    is just the Employee management page's own grouping label, the same roles table Users & roles uses
    (minus 'admin'), and grants no sign-in or permission."""

    __tablename__ = "workers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(20), nullable=False, default="manpower", server_default="manpower")   # manpower | staff
    role_key = db.Column(db.String(30), db.ForeignKey("roles.key"), nullable=True)
    source = db.Column(db.String(30), nullable=False, default="whatsapp", server_default="whatsapp")
    first_seen = db.Column(db.Date, nullable=True)
    last_seen = db.Column(db.Date, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    # The User (sign-in account) this row stands in for, if any - every non-admin User gets a matching
    # Worker row made for them automatically, once they've actually signed in for the first time (see
    # auth.sync_worker_for_user), so they show up wherever Workers do (Enquired by, surveyor...) without
    # being added twice. Not the other way around: plenty of Workers have no User at all.
    user_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True, unique=True, index=True)

    # HR details - optional, filled in by the admin from Employee management; blank for anyone who's only
    # ever come in through the WhatsApp attendance import.
    age = db.Column(db.Integer, nullable=True)
    qualification = db.Column(db.String(160), nullable=False, default="", server_default="")
    experience = db.Column(db.String(200), nullable=False, default="", server_default="")
    skills = db.Column(db.String(400), nullable=False, default="", server_default="")
    phone = db.Column(EncryptedText, nullable=True)
    upi_id = db.Column(EncryptedText, nullable=True)           # optional - lets "Pay with PhonePe" open filled in
    joining_date = db.Column(db.Date, nullable=True)
    employment_type = db.Column(db.String(20), nullable=False, default="", server_default="")   # regular | daily_wages
    wage_amount = db.Column(db.Numeric(14, 2), nullable=True)                  # salary (regular) or daily rate (daily_wages)
    # House rent / petrol (kohal, 2026-11-08) - a fixed monthly amount on top of a salary, as on the monthly payment sheet.
    allowance_amount = db.Column(db.Numeric(14, 2), nullable=True)
    # Whether this person is on the ₹200/day fooding wallet - the same checkbox for everyone (kohal,
    # 2026-10-18), not just daily-wage workers; see fooding_eligible below, which everywhere else actually
    # checks (it's just this column, but named for what it means rather than how it's stored).
    fooding_opt_in = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    # Petrol payment (kohal, 2026-10-27): when on, every check-in and check-out needs an odometer photo and
    # reading - see PetrolEntry and app/petrol.py.
    petrol_enabled = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    pf_number = db.Column(EncryptedText, nullable=True)
    esic_number = db.Column(EncryptedText, nullable=True)
    reference = db.Column(db.String(200), nullable=False, default="", server_default="")

    role = db.relationship("Role")
    linked_user = db.relationship("User")
    attendance = db.relationship(
        "WorkerAttendance", back_populates="worker", cascade="all, delete-orphan",
        order_by="WorkerAttendance.work_date.desc()",
    )
    payments = db.relationship(
        "WorkerPayment", back_populates="worker", cascade="all, delete-orphan",
        order_by="WorkerPayment.position, WorkerPayment.id",
    )
    # Salary advances given to this person (see SalaryAdvance) - what is taken back from their pay each month.
    advances = db.relationship(
        "SalaryAdvance", back_populates="worker", cascade="all, delete-orphan",
        order_by="SalaryAdvance.given_date, SalaryAdvance.id",
    )
    # Salary slips released to this person (see SalarySlip).
    slips = db.relationship("SalarySlip", back_populates="worker", cascade="all, delete-orphan")
    # Holidays this person was picked for (see HolidayWorker) - daily-wage / contractor staff only; a salaried employee gets every holiday.
    holiday_links = db.relationship("HolidayWorker", back_populates="worker", cascade="all, delete-orphan")
    # Allowances the admin has added to this person's pay (see PayAllowance).
    pay_allowances = db.relationship(
        "PayAllowance", back_populates="worker", cascade="all, delete-orphan",
        order_by="PayAllowance.period_start, PayAllowance.id",
    )
    # Deductions the admin has put against this person's pay (see PayDeduction).
    pay_deductions = db.relationship(
        "PayDeduction", back_populates="worker", cascade="all, delete-orphan",
        order_by="PayDeduction.period_start, PayDeduction.id",
    )
    # Commission this person has earned, across every project (see ProjectExpense) - not this worker's own
    # "owned" rows the way payments/attendance are (no cascade on delete: a removed worker's past commission
    # stays on the project's own record, just with worker_id cleared - see ProjectExpense.worker_id).
    commissions = db.relationship(
        "ProjectExpense", back_populates="worker", order_by="ProjectExpense.entry_date.desc()",
    )
    # One fooding wallet per daily-wage worker (kohal, 2026-10-18) - see FoodingAccount's own docstring.
    # Owned by this row (cascades with it), unlike commissions above which just references it.
    fooding_account = db.relationship(
        "FoodingAccount", back_populates="worker", uselist=False, cascade="all, delete-orphan",
    )
    # One cash-purchase wallet per worker (kohal, 2026-10-21) - see CashAccount's own docstring. Owned by
    # this row too, same reasoning as fooding_account above.
    cash_account = db.relationship(
        "CashAccount", back_populates="worker", uselist=False, cascade="all, delete-orphan",
    )
    # An employee's own asks for cash (kohal, 2026-10-21) - see CashRequest's own docstring. Owned by this
    # row too, same reasoning as cash_account above.
    cash_requests = db.relationship(
        "CashRequest", back_populates="worker", cascade="all, delete-orphan",
        order_by="CashRequest.created_at.desc()",
    )

    @property
    def paid_amount(self):
        """What's actually been paid - entries with a paid_date, not every entry in the log (a future/
        planned one can sit there unpaid)."""
        return sum((p.amount for p in self.payments if p.paid_date is not None), Decimal(0))

    @property
    def commission_total(self):
        """How much commission this person has earned in total, across every project (kohal, 2026-10-18:
        "a bifurcation of how much total commission has been earned by this person") - shown in Employee
        management for the Project manager Chandrapur role; see ProjectExpense."""
        return sum((c.amount for c in self.commissions if c.kind == "commission"), Decimal(0))

    @property
    def fooding_eligible(self) -> bool:
        """Whether this person belongs on the fooding wallet - just the opt-in checkbox (kohal, 2026-10-18:
        "this fooding check should be available for all employees. should be automatically on for daily
        wages and off for others. their might be plans to remove the fooding option completely") - the
        checkbox is the one source of truth, not employment_type, precisely so that removing fooding later
        only means removing this one field, not also untangling it from employment_type. "Automatically on
        for daily wages" is a default the Edit form sets when that's picked (see people.js), not a rule
        enforced here - the admin can still switch it off for a specific daily-wage person, or on for
        anyone else."""
        return self.fooding_opt_in

    def to_dict(self, detail: bool = False) -> dict:
        data = {
            "id": self.id, "name": self.name, "category": self.category, "source": self.source,
            "role_key": self.role_key, "role_name": self.role.name if self.role else None,
            "first_seen": self.first_seen.isoformat() if self.first_seen else None,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
        }
        if detail:
            acct = self.fooding_account
            data.update({
                "age": self.age, "qualification": self.qualification, "experience": self.experience,
                "skills": self.skills, "phone": self.phone, "upi_id": self.upi_id or "",
                "joining_date": self.joining_date.isoformat() if self.joining_date else None,
                "employment_type": self.employment_type,
                "wage_amount": float(self.wage_amount) if self.wage_amount is not None else None,
                "allowance_amount": float(self.allowance_amount) if self.allowance_amount is not None else None,
                "fooding_opt_in": self.fooding_opt_in, "petrol_enabled": self.petrol_enabled,
                "fooding_start_balance": float(acct.opening_amount) if acct is not None and acct.opening_amount is not None else None,
                "fooding_start_date": acct.opening_date.isoformat() if acct is not None and acct.opening_date else None,
                "pf_number": self.pf_number, "esic_number": self.esic_number, "reference": self.reference,
                "paid_amount": float(self.paid_amount),
                "payments": [p.to_dict() for p in self.payments],
                "commission_total": float(self.commission_total),
                "commissions": [c.to_dict() for c in self.commissions if c.kind == "commission"],
            })
        return data


class WorkerAttendance(db.Model):
    """One day's attendance for a worker, read from the WhatsApp group's messages for that day: when they
    first messaged (check-in), and their last message that said "Exit" or similar (check-out), each with a
    location if one was shared right around that time. Someone else's message can be the source instead of
    the worker's own - a colleague saying "X is on leave" (status "absent") or naming X alongside their own
    present/exit message (X gets the same times and location) - see note for who actually said it.
    project_id is a best guess from the site name in that message, when one matched a project we know about.
    At most one row per worker per day."""

    __tablename__ = "worker_attendance"

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    work_date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(10), nullable=False, default="present", server_default="present")   # present | absent
    check_in_at = db.Column(db.DateTime, nullable=True)
    check_in_lat = db.Column(db.Float, nullable=True)
    check_in_lng = db.Column(db.Float, nullable=True)
    check_out_at = db.Column(db.DateTime, nullable=True)
    check_out_lat = db.Column(db.Float, nullable=True)
    check_out_lng = db.Column(db.Float, nullable=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    note = db.Column(db.String(300), nullable=False, default="", server_default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    worker = db.relationship("Worker", back_populates="attendance")
    project = db.relationship("Project")

    __table_args__ = (db.UniqueConstraint("worker_id", "work_date", name="uq_worker_attendance_worker_date"),)

    @property
    def hours(self):
        if not self.check_in_at or not self.check_out_at:
            return None
        return round((self.check_out_at - self.check_in_at).total_seconds() / 3600, 1)

    @staticmethod
    def _map_url(lat, lng):
        return f"https://maps.google.com/?q={lat},{lng}" if lat is not None and lng is not None else None

    def to_dict(self) -> dict:
        return {
            "id": self.id, "worker_id": self.worker_id, "work_date": self.work_date.isoformat(),
            "status": self.status,
            "check_in_at": _iso(self.check_in_at), "check_out_at": _iso(self.check_out_at),
            "check_in_map_url": self._map_url(self.check_in_lat, self.check_in_lng),
            "check_out_map_url": self._map_url(self.check_out_lat, self.check_out_lng),
            "project_id": self.project_id, "project_title": self.project.title if self.project else None,
            "project_code": self.project.code if self.project else None,
            "note": self.note, "hours": self.hours,
        }


class SalaryAdvance(db.Model):
    """Money given to an employee ahead of pay (kohal, 2026-11-06: "advance salary ... full or part ... the deduction can be selected in
    parts across future salaries"): `amount` paid out of `payment_account` on `given_date`, taken back in `months` equal parts - the
    first from the month starting `first_month` - off whatever the employee is due (see app/advances.py for the split and how Payroll
    uses it). The advance itself is not a WorkerPayment: it is money out the day it is given, while a WorkerPayment is a payment of
    what has been earned. Never edited or deleted once given."""

    __tablename__ = "salary_advances"

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    months = db.Column(db.Integer, nullable=False)                      # how many equal parts it is taken back in (months or pay periods, see `unit`)
    first_month = db.Column(db.Date, nullable=False)                    # the first of the month - or, for a fortnight advance, the 1st/16th - the first part comes off
    # "month" for a salaried employee (a part comes off each month's salary), "fortnight" for a daily-wage/contractor employee (a part
    # comes off each 2-week pay period; kohal, 2026-11-09). Advances given before this existed are all "month".
    unit = db.Column(db.String(10), nullable=False, default="month", server_default="month")
    given_date = db.Column(db.Date, nullable=False)
    payment_account = db.Column(db.String(40), nullable=False, default="", server_default="")
    note = db.Column(db.String(300), nullable=False, default="", server_default="")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    worker = db.relationship("Worker", back_populates="advances")
    created_by = db.relationship("User", foreign_keys=[created_by_code])


class PayAllowance(db.Model):
    """An amount the admin adds to one person's pay (kohal, 2026-11-11: "add allowance as well ... a note ... to specify which allowance it
    is"): travel, mobile, a bonus - `note` says which. The mirror of PayDeduction: one pay period only (`period_start` is the first of the
    month for a salaried employee, the 1st or 16th for a daily-wage / contractor one), no money moves, so it is not in Accounts, and the
    admin can remove one given by mistake. See app/allowances.py."""

    __tablename__ = "pay_allowances"

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    period_start = db.Column(db.Date, nullable=False)
    note = db.Column(db.String(300), nullable=False, default="", server_default="")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    worker = db.relationship("Worker", back_populates="pay_allowances")
    created_by = db.relationship("User", foreign_keys=[created_by_code])


class SalarySlip(db.Model):
    """A salary slip the admin released to one employee (kohal, 2026-11-10: "Release salary ... show the same payroll sheet to the employee"):
    their row of the payment sheet for one month (`kind` "salaried") or one 2-week pay period ("daily"), kept as JSON in `data` as it was when
    released so the slip does not shift if attendance or an advance changes later. See app/slips.py."""

    __tablename__ = "salary_slips"
    __table_args__ = (db.UniqueConstraint("worker_id", "kind", "period_start", name="uq_salary_slip_period"),)

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)                       # "salaried" or "daily"
    period_start = db.Column(db.Date, nullable=False)                     # the first of the month, or the 1st / 16th of the pay period
    label = db.Column(db.String(40), nullable=False, default="", server_default="")
    data = db.Column(db.Text, nullable=False)
    released_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    released_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)

    worker = db.relationship("Worker", back_populates="slips")


class Holiday(db.Model):
    """A day the admin declared a holiday (kohal, 2026-11-10): a paid day off for every salaried employee, and for the daily-wage /
    contractor employees picked in `links`. See app/holidays.py."""

    __tablename__ = "holidays"

    id = db.Column(db.Integer, primary_key=True)
    holiday_date = db.Column(db.Date, nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    links = db.relationship("HolidayWorker", back_populates="holiday", cascade="all, delete-orphan")
    created_by = db.relationship("User", foreign_keys=[created_by_code])


class HolidayWorker(db.Model):
    """One daily-wage / contractor employee a holiday is paid for."""

    __tablename__ = "holiday_workers"

    id = db.Column(db.Integer, primary_key=True)
    holiday_id = db.Column(db.Integer, db.ForeignKey("holidays.id", ondelete="CASCADE"), nullable=False, index=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)

    holiday = db.relationship("Holiday", back_populates="links")
    worker = db.relationship("Worker", back_populates="holiday_links")


class PayDeduction(db.Model):
    """An amount the admin takes off one person's pay (kohal, 2026-11-09: a "Give deduction" section below Give advance - "this
    deduction should be taken into consideration when calculating salary for salaried or daily wages"): a fine, damage, anything.
    It comes off one pay period only - `period_start` is the first of the month for a salaried employee, the 1st or 16th for a
    daily-wage/contractor one. No money moves (unlike an advance), so it is not in Accounts; the admin can remove one given by mistake."""

    __tablename__ = "pay_deductions"

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    period_start = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(300), nullable=False, default="", server_default="")
    created_by_code = db.Column(db.String(4), db.ForeignKey("users.code", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    worker = db.relationship("Worker", back_populates="pay_deductions")
    created_by = db.relationship("User", foreign_keys=[created_by_code])


class WorkerPayment(db.Model):
    """One entry in a worker's salary/wages log - the same shape as ProjectPayment, just not tied to a
    milestone: usually one entry per pay period (a month's salary, a week's daily wages, ...)."""

    __tablename__ = "worker_payments"

    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.Integer, db.ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    label = db.Column(db.String(120), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False, default=0, server_default="0")
    due_date = db.Column(db.Date, nullable=True)
    position = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    mode = db.Column(db.String(40), nullable=False, default="", server_default="")
    paid_date = db.Column(db.Date, nullable=True)
    comments = db.Column(db.Text, nullable=False, default="", server_default="")
    # Which half-month pay period (1st-15th or 16th-end) this covers, as that period's own first day - null
    # for a payment not tied to one (a salaried employee's, whose earnings aren't split this way, or an
    # older entry from before this existed). kohal, 2026-10-20: "Daily wages should have two slots in
    # month 1 to 15 And 16 to 30 or 31" - see app/payroll.py's own docstring for the full picture; this is
    # what lets Payroll's Overview match a payment to the slot it was actually for.
    period_start = db.Column(db.Date, nullable=True)
    # When the payment was entered as paid (naive UTC), for the time on Accounts - see keep_recorded_at.
    recorded_at = db.Column(db.DateTime, nullable=True)

    worker = db.relationship("Worker", back_populates="payments")

    def to_dict(self) -> dict:
        return {
            "label": self.label, "amount": float(self.amount),
            "due_date": self.due_date.isoformat() if self.due_date else None,
            "mode": self.mode,
            "paid_date": self.paid_date.isoformat() if self.paid_date else None,
            "comments": self.comments,
            "period_start": self.period_start.isoformat() if self.period_start else None,
        }
