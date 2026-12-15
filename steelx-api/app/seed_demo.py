"""Demo data for the System Admin module (development/test only).

Realistic companies, warehouses, 90 days of rates, requirements, quotes, deals, orders, payments,
disputes, documents (real PDF/PNG files), credit, commission, privacy records and job history.
Deterministic: the same data every run.
"""
import random
import struct
import zlib
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.item_spec import defaults_for
from app.models import (
    ActorType, LoginChannel, LoginMethod, MfaFactor, MfaStatus, Organisation, OrgStatus, OrgType, Role, User, UserRole,
    UserStatus,
)
from app.models_admin import (
    Announcement, Cancellation, CommissionRule, ConsentRecord, CreditProfile, Deal, DealApproval, Dispute,
    DisputeMessage, InboxItem, JobRun, LedgerEntry, LegalHold, MasterRecord, MasterVersion, NbfcCriteria,
    NotificationLog, NotificationTemplate, Order, OrgItem, Payment, PrivacyRequest, ProductChange, Quote, RateHistory,
    Requirement, SignupReview, StockLine, ViewAsSession, Warehouse, WarehouseUser,
)
from app.security import encrypt, hash_password, keyed_hash, new_totp_secret, utcnow

R = random.Random(7)
NOW = utcnow()


def ago(days=0, hours=0, minutes=0) -> datetime:
    return NOW - timedelta(days=days, hours=hours, minutes=minutes)


# ---------------------------------------------------------------- tiny real files for documents

def pdf_bytes(title: str, lines: list[str]) -> bytes:
    text = "BT /F1 18 Tf 60 760 Td (" + title.replace("(", "[").replace(")", "]") + ") Tj ET "
    y = 720
    for ln in lines:
        text += f"BT /F1 11 Tf 60 {y} Td (" + ln.replace("(", "[").replace(")", "]") + ") Tj ET "
        y -= 18
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(text)} >>\nstream\n{text}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def png_bytes(w=320, h=200, rgb=(216, 181, 102)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w if (y // 20) % 2 == 0 else b"\x00" + bytes((40, 42, 48)) * w for y in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


# ---------------------------------------------------------------- masters

DOC_TYPES = [
    ("gst_certificate", "GST registration certificate", "both", True, False),
    ("pan_card", "PAN card", "both", True, False),
    ("incorporation", "Certificate of incorporation / partnership deed", "both", True, False),
    ("bank_proof", "Bank statement or cancelled cheque", "both", True, False),
    ("trade_licence", "Trade licence", "stockist", False, True),
    ("rbi_certificate", "RBI certificate of registration", "nbfc", True, False),
    ("bank_statement_6m", "Bank statement (last 6 months)", "buyer", False, False),
    ("itr_2y", "Income-tax returns (last 2 years)", "buyer", False, False),
]
CATEGORIES = [
    ("hr_coil", "HR coil / sheet", ["Grade", "Thickness (mm)", "Width (mm)", "Length", "Mill"], ["Coil", "Sheet"]),
    ("tmt", "TMT bar", ["Grade", "Diameter (mm)", "Length (m)", "Brand"], ["Bar"]),
    ("plate", "Plate", ["Grade", "Thickness (mm)", "Width (mm)", "Length (mm)", "Mill certificate"], ["Plate"]),
    ("structural", "Structural (angle, channel, beam)", ["Section", "Size", "Grade", "Length (m)"], ["Angle", "Channel", "Beam"]),
    ("pipes", "Pipes & tubes", ["Type", "Outer diameter", "Wall thickness (mm)", "Length (m)"], ["Pipe", "Tube"]),
    ("cr", "CR coil / sheet", ["Grade", "Thickness (mm)", "Width (mm)"], ["Coil", "Sheet"]),
    ("merchant", "Merchant bars (flat, square, round)", ["Size", "Grade", "Length (m)"], ["Flat", "Square", "Round"]),
    ("bright", "Bright bars", ["Size", "Grade", "Length (m)"], ["Round", "Square", "Flat"]),
]
ITEMS = [  # code, name, category, product, grade, size, form, base rate ₹/MT
    ("hr_coil_2", "HR Coil 2.0 mm E250", "hr_coil", "HR Coil", "IS 2062 E250", "2.0 mm", "Coil", 54200),
    ("hr_coil_3", "HR Coil 3.0 mm E250", "hr_coil", "HR Coil", "IS 2062 E250", "3.0 mm", "Coil", 53600),
    ("hr_sheet_5", "HR Sheet 5 mm E250", "hr_coil", "HR Sheet", "IS 2062 E250", "5 mm", "Sheet", 55100),
    ("tmt_8", "TMT Bar 8 mm Fe 500D", "tmt", "TMT Bar", "Fe 500D", "8 mm", "Bar", 58900),
    ("tmt_12", "TMT Bar 12 mm Fe 550D", "tmt", "TMT Bar", "Fe 550D", "12 mm", "Bar", 57400),
    ("tmt_16", "TMT Bar 16 mm Fe 500D", "tmt", "TMT Bar", "Fe 500D", "16 mm", "Bar", 56800),
    ("plate_10", "MS Plate 10 mm E250", "plate", "MS Plate", "IS 2062 E250", "10 mm", "Plate", 59300),
    ("plate_20", "MS Plate 20 mm E350", "plate", "MS Plate", "IS 2062 E350", "20 mm", "Plate", 62800),
    ("angle_50", "MS Angle 50×50×5", "structural", "MS Angle", "E250", "50×50×5", "Angle", 57900),
    ("ismb_200", "ISMB 200 Beam", "structural", "ISMB Beam", "E250", "200", "Beam", 60400),
    ("channel_100", "MS Channel 100×50", "structural", "MS Channel", "E250", "100×50", "Channel", 58600),
    ("erw_2in", "ERW Pipe 2 inch", "pipes", "ERW Pipe", "IS 1239", "2 inch, 3.2 mm", "Pipe", 64500),
]
# Master data only (no demo stock), so the catalogue covers all categories without changing the demo trades.
EXTRA_ITEMS = [
    ("cr_sheet_1", "CR Sheet 1.0 mm CR2", "cr", "CR Sheet", "IS 513 CR2", "1.0 mm", "Sheet", 0),
    ("cr_coil_08", "CR Coil 0.8 mm CR4", "cr", "CR Coil", "IS 513 CR4", "0.8 mm", "Coil", 0),
    ("flat_50x6", "MS Flat 50×6", "merchant", "MS Flat", "IS 2062 E250", "50×6", "Flat", 0),
    ("round_20", "MS Round 20 mm", "merchant", "MS Round", "IS 2062 E250", "20 mm", "Round", 0),
    ("square_25", "MS Square 25 mm", "merchant", "MS Square", "IS 2062 E250", "25 mm", "Square", 0),
    ("bright_round_20", "Bright Round 20 mm EN8", "bright", "Bright Round", "EN 8", "20 mm", "Round", 0),
]
MANUFACTURERS = [  # code, name, short name
    ("jsw", "JSW Steel", "JSW"), ("tata", "Tata Steel", "Tata"), ("sail", "Steel Authority of India", "SAIL"),
    ("amns", "ArcelorMittal Nippon Steel India", "AM/NS"), ("jspl", "Jindal Steel & Power", "JSPL"),
    ("rinl", "Rashtriya Ispat Nigam (Vizag Steel)", "Vizag"), ("kamdhenu", "Kamdhenu", "Kamdhenu"),
    ("local", "Other / secondary mill", "Other"),
]
REASONS = {
    "signup_rejection": ["GSTIN cancelled or not found", "Name doesn't match GST records", "Duplicate company", "Documents unreadable", "Not a steel business"],
    "document_rejection": ["Unreadable document", "Name mismatch", "Expired document", "Wrong document type", "Incomplete pages"],
    "dispute_type": ["Partial quantity", "Damaged goods", "Wrong item or grade", "Late delivery", "Other"],
    "cancellation": ["Buyer requirement changed", "Stock no longer available", "Price disagreement", "Credit not available"],
    "deal_rejection": ["Price too low", "Quantity not available", "Delivery terms not acceptable", "Buyer credit concern"],
    "product_rejection": ["Rate looks wrong", "Quantity not confirmed", "Wrong brand or item", "Not stocked at this warehouse"],
}
BUSINESS_TYPES = ["Proprietorship", "Partnership", "LLP", "Private limited", "Public limited"]
STATES = [("27", "Maharashtra"), ("24", "Gujarat"), ("29", "Karnataka"), ("19", "West Bengal"), ("33", "Tamil Nadu"),
          ("07", "Delhi"), ("36", "Telangana"), ("09", "Uttar Pradesh"), ("08", "Rajasthan"), ("23", "Madhya Pradesh")]
NBFC_FIELDS = [("states", "States", "list", ""), ("items", "Items financed", "list", ""), ("business_types", "Business types", "list", ""),
               ("min_business_age", "Minimum business age", "number", "years"), ("min_turnover", "Minimum turnover", "number", "₹ crore"),
               ("loan_size", "Loan size", "range", "₹ lakh"), ("tenure", "Tenure", "range", "months"),
               ("interest", "Interest range", "range", "% a year"), ("min_cibil", "Minimum CIBIL", "number", ""),
               ("gst_filing_regular", "Regular GST filing required", "bool", "")]


def _master(db, kind, code, name, data, sort=0, by=None):
    m = db.execute(select(MasterRecord).where(MasterRecord.kind == kind, MasterRecord.code == code)).scalar()
    if m:
        return m
    m = MasterRecord(kind=kind, code=code, name=name, data=data, sort=sort, updated_by=by)
    db.add(m)
    db.flush()
    db.add(MasterVersion(record_id=m.id, version=1, name=name, data=data, status="active", changed_by=by, reason="Initial master data"))
    return m


def seed_masters(db: Session, by=None) -> dict:
    for i, (code, name, who, mand, exp) in enumerate(DOC_TYPES):
        _master(db, "document_type", code, name, {"who": who, "mandatory": mand, "expires": exp}, i, by)
    for i, (code, name, fields, forms) in enumerate(CATEGORIES):
        _master(db, "category", code, name, {"fields": fields, "forms": forms}, i, by)
    for i, f in enumerate(["Coil", "Sheet", "Bar", "Plate", "Angle", "Channel", "Beam", "Pipe", "Tube", "Flat", "Square", "Round"]):
        _master(db, "form", f.lower(), f, {}, i, by)
    for i, u in enumerate(["MT", "Kg", "Pieces", "Bundles"]):
        _master(db, "unit", u.lower(), u, {}, i, by)
    items = {}
    for i, (code, name, cat, prod, grade, size, form, _) in enumerate(ITEMS + EXTRA_ITEMS):
        m = _master(db, "item", code, name, {"category": cat, "product": prod, "grade": grade, "size": size,
                                             "form": form, "unit": "MT", **defaults_for(cat, code)}, i, by)
        if i < len(ITEMS):
            items[code] = m
    for i, (code, name, short) in enumerate(MANUFACTURERS):
        _master(db, "manufacturer", code, name, {"short": short}, i, by)
    for lst, labels in REASONS.items():
        for i, label in enumerate(labels):
            _master(db, "reason", f"{lst}__{i}", label, {"list": lst}, i, by)
    for i, b in enumerate(BUSINESS_TYPES):
        _master(db, "business_type", b.lower().replace(" ", "_"), b, {}, i, by)
    for i, (code, name) in enumerate(STATES):
        _master(db, "state", name.lower().replace(" ", "_"), name, {"gst_code": code}, i, by)
    for i, (key, label, typ, unit) in enumerate(NBFC_FIELDS):
        _master(db, "nbfc_criteria_field", key, label, {"type": typ, "unit": unit}, i, by)
    return items


TEMPLATES = [
    ("signup_approved", "whatsapp", None, "Good news, {{name}}! {{company}} is approved on Steel Exchange. You can start trading now."),
    ("signup_approved", "sms", None, "Steel Exchange: {{company}} is approved. Sign in to start trading."),
    ("signup_approved", "email", "{{company}} is approved on Steel Exchange", "Hello {{name}},\n\n{{company}} is now approved. You can list stock, ask for prices and trade."),
    ("signup_rejected", "whatsapp", None, "Your Steel Exchange sign-up for {{company}} needs changes: {{reason}}. Open the app to fix and resubmit."),
    ("document_expiring", "whatsapp", None, "{{document}} for {{company}} expires in {{days}} days. Upload the renewed copy to keep trading."),
    ("requirement_posted", "push", "New requirement: {{item}}", "{{buyer}} needs {{qty}} MT of {{item}} delivered to {{city}}."),
    ("quote_received", "push", "Quote for {{item}}", "{{stockist}} quoted ₹{{rate}}/MT."),
    ("deal_approval", "push", "Deal {{deal_no}} needs your approval", "{{item}}, ₹{{value}}. Approve or reject in the app."),
    ("deal_approval_reminder", "whatsapp", None, "Reminder: deal {{deal_no}} is still waiting for your approval on Steel Exchange."),
    ("order_on_hold", "push", "Order {{order_no}} on hold", "The NBFC held this order: {{reason}}."),
    ("payment_received", "whatsapp", None, "Payment of ₹{{amount}} received for order {{order_no}}. You can dispatch now."),
    ("dispatched", "push", "Order {{order_no}} dispatched", "Vehicle {{vehicle}}, LR {{lr_no}}."),
    ("delivery_window_ending", "push", "Accept delivery for {{order_no}}", "{{hours}} hours left. After that, delivery is accepted automatically."),
    ("dispute_decided", "email", "Dispute {{dispute_no}} decided", "Steel Exchange decided: {{decision}}."),
    ("stock_update_reminder", "push", "Update today's stock", "Update quantity and rates before {{cutoff}} or your lines are hidden from buyers."),
    ("emi_due", "sms", None, "Steel Exchange: EMI of ₹{{amount}} for order {{order_no}} is due on {{date}}."),
    ("announcement", "in_app", "{{title}}", "{{body}}"),
]


# ---------------------------------------------------------------- companies

def _gstin(state_code: str, pan: str, n: int = 1) -> str:
    return f"{state_code}{pan}{n}Z{'ABCDEFGHJK'[sum(map(ord, pan)) % 10]}"


def _role(db, code):
    return db.execute(select(Role).where(Role.code == code)).scalar()


def _ensure_user(db, org, name, role_code, *, phone=None, email=None, status=UserStatus.active, channel=LoginChannel.web,
                 last_login_days=None, mfa=False):
    u = db.execute(select(User).where((User.phone == phone) if phone else (User.email == email))).scalar()
    if u:
        return u
    u = User(org_id=org.id, full_name=name, phone=phone, email=email, status=status, login_channel=channel,
             login_method=LoginMethod.otp if phone and not email else LoginMethod.password_mfa,
             password_hash=hash_password("SteelX@Demo2026") if email and status == UserStatus.active else None,
             last_login_at=ago(days=last_login_days, hours=R.randint(0, 9)) if last_login_days is not None else None)
    db.add(u)
    db.flush()
    db.add(UserRole(user_id=u.id, role_id=_role(db, role_code).id, reason="demo seed"))
    if mfa and status == UserStatus.active:
        db.add(MfaFactor(user_id=u.id, secret_encrypted=encrypt(new_totp_secret()), status=MfaStatus.active, confirmed_at=ago(30)))
    return u


def _enrich(db, code, legal, otype, status, city, state, state_code, pan, btype, *, trade=None, source="self",
            submitted_days=60, address=None, pin="400001", gst_status="Active", gst_name=None, rbi=None, category=None):
    o = db.execute(select(Organisation).where(Organisation.code == code)).scalar()
    if not o:
        o = Organisation(code=code, legal_name=legal, org_type=otype, status=status, city=city)
        db.add(o)
    g = _gstin(state_code, pan)
    o.legal_name, o.trade_name, o.city, o.state, o.business_type, o.source = legal, trade, city, state, btype, source
    o.gstin_enc, o.gstin_hash, o.gstin_last4 = encrypt(g), keyed_hash(g), g[-4:]
    o.pan_enc, o.pan_hash, o.pan_last4 = encrypt(pan), keyed_hash(pan), pan[-4:]
    o.registered_address = address or f"{R.randint(10, 300)}, Steel Market Road, {city}, {state}"
    o.pin, o.submitted_at, o.rbi_reg_no, o.main_category = pin, ago(submitted_days), rbi, category
    o.gst_data = {"source": "test", "gstin": g, "status": gst_status, "legal_name": gst_name or legal, "trade_name": trade or legal,
                  "registration_date": f"20{R.randint(10, 22)}-0{R.randint(1, 9)}-1{R.randint(0, 9)}", "state": state,
                  "constitution": btype, "principal_place": o.registered_address,
                  "additional_places": [f"Godown {R.randint(1, 9)}, {city} MIDC, {state}"], "filing_regular": True}
    o.pan_data = {"source": "test", "pan": pan, "type": btype, "status": "Valid", "name": legal,
                  "people": [{"name": n, "role": r} for n, r in R.sample([("Rakesh Shah", "Director"), ("Meena Shah", "Director"),
                                                                           ("Anil Kulkarni", "Partner"), ("Sunita Rao", "Proprietor")], 2)]}
    if status == OrgStatus.active:
        o.approved_at = ago(max(submitted_days - 2, 0))
    db.flush()
    return o


def _doc(db, org, doc_type, status, version_count=1, expiry=None, nbfc=None, queue="new", days=40, by=None):
    from app.routers.admin_config import store_document

    title = dict((d[0], d[1]) for d in DOC_TYPES)[doc_type]
    d = None
    for v in range(version_count):
        data = pdf_bytes(title, [f"Company: {org.legal_name}", f"Version {v + 1}", "Steel Exchange demo document",
                                 f"Issued: {(date.today() - timedelta(days=days)).isoformat()}"]) if doc_type != "pan_card" else png_bytes()
        d = store_document(db, org.id, doc_type, data, f"{doc_type}_v{v + 1}.{'png' if doc_type == 'pan_card' else 'pdf'}", by, expiry, nbfc)
    d.status, d.queue, d.expiry_date = status, queue if status == "pending" else d.queue, expiry
    if status in ("approved", "rejected", "expired"):
        d.reviewed_at = ago(days - 1)
    d.created_at = d.updated_at = ago(days)
    return d


def _spec(item) -> dict:
    d = item.data or {}
    return {"item": item.name, "product": d.get("product"), "grade": d.get("grade"), "size": d.get("size"), "form": d.get("form")}


def _stock_line(db, R, S, k, w, code, brand, base, city_adj, users_of, lines, items):
    """One brand-wise stock line with 90 days of rate history."""
    rate = base[code] * city_adj[w.city] * R.uniform(0.985, 1.015) * (1.0 if brand.code in ("tata", "jsw") else 0.99)
    qty = R.choice([18, 25, 40, 60, 85, 120, 150, 210])
    stale = (k == "kolkata") or R.random() < 0.15
    hist = []
    for d in range(89, -1, -1):
        if stale and d == 0:
            break
        rate *= 1 + R.gauss(0.0004, 0.006)
        if d == 0 and R.random() < 0.12:
            rate *= R.choice([1.1, 0.9])  # a few unusual moves today
        qty = max(5, qty + R.randint(-12, 14))
        hist.append((ago(d, hours=R.randint(1, 4)), round(rate, -1), qty))
    last_at, last_rate, last_qty = hist[-1]
    status = "sold_out" if R.random() < 0.05 else "live"
    if k == "surya":
        status = "hidden_cutoff"
    sl = StockLine(org_id=S[k].id, warehouse_id=w.id, item_id=items[code].id, brand_id=brand.id, qty_mt=last_qty, rate=last_rate,
                   show_price=R.random() < 0.55, status=status, updated_at=last_at, updated_by=R.choice(users_of[k]),
                   rate_updated_at=last_at, qty_confirmed_at=last_at, held_mt=0)
    db.add(sl)
    db.flush()
    for at, r_, q_ in hist:
        db.add(RateHistory(stock_line_id=sl.id, org_id=S[k].id, warehouse_id=w.id, item_id=sl.item_id, brand_id=brand.id, city=w.city,
                           state=w.state, rate=r_, qty_mt=q_, show_price=sl.show_price, recorded_at=at, recorded_by=sl.updated_by,
                           how="manual"))
    lines.append((k, w, code, sl))


def seed_demo_admin(db: Session) -> list[str]:
    R.seed(7)  # same demo data every time, whatever ran before in this process
    items = seed_masters(db)
    plat = db.execute(select(Organisation).where(Organisation.code == "PLAT")).scalar()
    admin = db.execute(select(User).where(User.email == "admin@steelx.dev")).scalar()
    admin.last_login_at = ago(0, 1)
    admin2 = _ensure_user(db, plat, "Vikas Nair", "super_admin", email="admin2@steelx.dev", last_login_days=1, mfa=True)
    officer = db.execute(select(User).where(User.email == "officer@steelx.dev")).scalar()
    officer.last_login_at = ago(0, 3)
    limited = _ensure_user(db, plat, "Sneha Kapoor", "verification_officer", email="officer2@steelx.dev", last_login_days=4, mfa=True)
    from app.models import OverrideEffect, Scope, UserPermissionOverride

    for code in ("admin.officer.create", "admin.documents.manage"):  # a limited officer for the rights-ceiling demo
        db.add(UserPermissionOverride(user_id=limited.id, permission_code=code, effect=OverrideEffect.revoke, scope=Scope.all,
                                      granted_by=admin.id, reason="Demo: limited officer"))

    # ---- NBFCs
    shakti = _enrich(db, "NBFC-SHAKTI", "Shakti Finserv Private Limited", OrgType.nbfc, OrgStatus.active, "Mumbai", "Maharashtra", "27",
                     "AAECS4471K", "Private limited", trade="Shakti Finserv", source="admin", submitted_days=120, rbi="N-13.02345")
    shakti.nbfc_category = "NBFC-ICC (Base layer)"
    bharat = _enrich(db, "NBFC-0002", "Bharat Credit Capital Limited", OrgType.nbfc, OrgStatus.active, "Ahmedabad", "Gujarat", "24",
                     "AAFCB2207M", "Public limited", trade="Bharat Credit", source="admin", submitted_days=90, rbi="N-01.00812")
    bharat.nbfc_category = "NBFC-ICC (Middle layer)"
    _ensure_user(db, bharat, "Imran Qureshi", "nbfc_user", email="nbfc2@steelx.dev", last_login_days=2, mfa=True)
    for n, crit in ((shakti, {"states": ["Maharashtra", "Gujarat"], "items": [], "business_types": ["Private limited", "Partnership", "Proprietorship"],
                              "min_business_age": 2, "min_turnover": 5, "loan_size": [5, 200], "tenure": [3, 12], "interest": [13, 18],
                              "min_cibil": 700, "gst_filing_regular": True}),
                    (bharat, {"states": ["Gujarat", "Tamil Nadu", "Karnataka"], "items": [str(items["tmt_12"].id), str(items["plate_10"].id)],
                              "business_types": [], "min_business_age": 3, "min_turnover": 10, "loan_size": [10, 500], "tenure": [6, 24],
                              "interest": [12, 16], "min_cibil": 720, "gst_filing_regular": True})):
        if not db.get(NbfcCriteria, n.id):
            db.add(NbfcCriteria(nbfc_org_id=n.id, data=crit))

    # ---- stockists
    S = {}
    S["mahalaxmi"] = _enrich(db, "STK-MAHALAXMI", "Mahalaxmi Steels Private Limited", OrgType.stockist, OrgStatus.active, "Mumbai", "Maharashtra", "27",
                             "AAHCM5512Q", "Private limited", trade="Mahalaxmi Steels", submitted_days=150, pin="400009", category="hr_coil")
    S["gujarat"] = _enrich(db, "STK-0002", "Gujarat Ispat Traders", OrgType.stockist, OrgStatus.active, "Ahmedabad", "Gujarat", "24",
                           "AAKFG7733B", "Partnership", submitted_days=130, pin="380015", category="tmt")
    S["deccan"] = _enrich(db, "STK-0003", "Deccan Metals LLP", OrgType.stockist, OrgStatus.active, "Pune", "Maharashtra", "27",
                          "AAMFD1044H", "LLP", trade="Deccan Metals", submitted_days=110, pin="411018", category="plate")
    S["balaji"] = _enrich(db, "STK-0004", "Shree Balaji Steel Company", OrgType.stockist, OrgStatus.active, "Bengaluru", "Karnataka", "29",
                          "ABHPB8821C", "Proprietorship", trade="Shree Balaji Steel", submitted_days=95, pin="560058", category="structural")
    S["kolkata"] = _enrich(db, "STK-0005", "Kolkata Iron House Private Limited", OrgType.stockist, OrgStatus.active, "Kolkata", "West Bengal", "19",
                           "AACCK3390D", "Private limited", trade="Kolkata Iron House", submitted_days=80, pin="700001", category="pipes")
    S["surya"] = _enrich(db, "STK-SURYA", "Surya Metals", OrgType.stockist, OrgStatus.suspended, "Thane", "Maharashtra", "27",
                         "AAPFS6610E", "Partnership", submitted_days=140, pin="400601")
    S["surya"].status_reason = "Repeated failure to dispatch after NBFC payment"
    # ---- buyers
    B = {}
    B["patel"] = _enrich(db, "BUY-PATEL", "Patel Structural Works Private Limited", OrgType.buyer, OrgStatus.active, "Ahmedabad", "Gujarat", "24",
                         "AAICP4402F", "Private limited", trade="Patel Structural Works", submitted_days=120, pin="382445")
    B["konkan"] = _enrich(db, "BUY-0002", "Konkan Fabricators", OrgType.buyer, OrgStatus.active, "Mumbai", "Maharashtra", "27",
                          "AALFK9015G", "Partnership", submitted_days=100, pin="400072")
    B["nashik"] = _enrich(db, "BUY-0003", "Nashik Engineering Works", OrgType.buyer, OrgStatus.active, "Nashik", "Maharashtra", "27",
                          "AQWPN5520H", "Proprietorship", submitted_days=70, pin="422010")
    B["chennai"] = _enrich(db, "BUY-0004", "Chennai Infra Builders Private Limited", OrgType.buyer, OrgStatus.active, "Chennai", "Tamil Nadu", "33",
                           "AADCC7781J", "Private limited", trade="Chennai Infra Builders", submitted_days=60, pin="600032")
    B["om"] = _enrich(db, "BUY-OMFAB", "Om Fabricators", OrgType.buyer, OrgStatus.pending_verification, "Pune", "Maharashtra", "27",
                      "ABZPO3318K", "Proprietorship", submitted_days=1, pin="411026")
    for key, nb in (("patel", shakti), ("konkan", shakti), ("nashik", shakti), ("chennai", bharat), ("om", shakti)):
        B[key].linked_nbfc_id = nb.id
    # pending / rejected sign-ups
    raigad = _enrich(db, "STK-0006", "Raigad Steel Corporation", OrgType.stockist, OrgStatus.pending_verification, "Panvel", "Maharashtra", "27",
                     "AAGFR2255L", "Partnership", source="admin", submitted_days=0, pin="410206", category="tmt")
    vapi = _enrich(db, "STK-0007", "Vapi Pipe Traders", OrgType.stockist, OrgStatus.pending_verification, "Vapi", "Gujarat", "24",
                   "ABMPV6644M", "Proprietorship", submitted_days=3, pin="396191", gst_status="Cancelled", category="pipes")
    ankur = _enrich(db, "BUY-0006", "Ankur Steels and Fabrication", OrgType.buyer, OrgStatus.rejected, "Indore", "Madhya Pradesh", "23",
                    "AANFA8871N", "Partnership", submitted_days=9, pin="452001", gst_name="Ankur Fabrication Works")
    ankur.status_reason = "Name doesn't match GST records"
    surat = _enrich(db, "BUY-0007", "Surat Roofing Solutions LLP", OrgType.buyer, OrgStatus.pending_verification, "Surat", "Gujarat", "24",
                    "AAPFS1199P", "LLP", submitted_days=2, pin="395003", gst_name="Surat Roofing Solution LLP")

    # ---- users
    _ensure_user(db, S["gujarat"], "Harshad Mehta", "stockist_owner", phone="+919800000011", channel=LoginChannel.both, last_login_days=0)
    gadmin = _ensure_user(db, S["gujarat"], "Bhavin Soni", "stockist_admin", phone="+919800000012", last_login_days=0)
    _ensure_user(db, S["deccan"], "Prakash Joshi", "stockist_owner", phone="+919800000013", channel=LoginChannel.both, last_login_days=1)
    dadmin = _ensure_user(db, S["deccan"], "Kiran More", "stockist_admin", phone="+919800000014", last_login_days=0)
    _ensure_user(db, S["balaji"], "Venkatesh Rao", "stockist_owner", phone="+919800000015", channel=LoginChannel.both, last_login_days=2)
    _ensure_user(db, S["kolkata"], "Subhash Ghosh", "stockist_owner", phone="+919800000016", channel=LoginChannel.both, last_login_days=41)
    _ensure_user(db, S["kolkata"], "Arijit Das", "stockist_admin", phone="+919800000017", status=UserStatus.invited)
    _ensure_user(db, B["konkan"], "Farida Khan", "buyer_owner", phone="+919800000021", channel=LoginChannel.both, last_login_days=0)
    _ensure_user(db, B["konkan"], "Sagar Naik", "purchase_manager", phone="+919800000022", last_login_days=3)
    _ensure_user(db, B["nashik"], "Mahesh Deshmukh", "buyer_owner", phone="+919800000023", channel=LoginChannel.both, last_login_days=6)
    _ensure_user(db, B["chennai"], "Lakshmi Narayanan", "buyer_owner", phone="+919800000024", channel=LoginChannel.both, last_login_days=1)
    _ensure_user(db, B["chennai"], "Karthik Subramanian", "purchase_manager", phone="+919800000025", last_login_days=None)
    _ensure_user(db, raigad, "Sameer Patil", "stockist_owner", phone="+919800000031", status=UserStatus.invited, channel=LoginChannel.both)
    _ensure_user(db, vapi, "Nitin Shah", "stockist_owner", phone="+919800000032", channel=LoginChannel.both, last_login_days=3)
    _ensure_user(db, ankur, "Ankur Jain", "buyer_owner", phone="+919800000033", channel=LoginChannel.both, last_login_days=9)
    _ensure_user(db, surat, "Dhaval Patel", "buyer_owner", phone="+919800000034", channel=LoginChannel.both, last_login_days=2)
    owner_m = db.execute(select(User).where(User.phone == "+919800000001")).scalar()
    admin_m = db.execute(select(User).where(User.phone == "+919800000002")).scalar()
    for ph, days in (("+919800000001", 0), ("+919800000002", 0), ("+919800000003", 0), ("+919800000004", 1), ("+919800000005", 1)):
        u = db.execute(select(User).where(User.phone == ph)).scalar()
        u.last_login_at = ago(days, 2)

    # ---- warehouses
    W = {}
    wh_specs = {"mahalaxmi": [("Kalamboli yard", "Navi Mumbai", "Maharashtra"), ("Taloja godown", "Navi Mumbai", "Maharashtra"),
                              ("Vapi depot", "Vapi", "Gujarat")],
                "gujarat": [("Naroda yard", "Ahmedabad", "Gujarat"), ("Rajkot depot", "Rajkot", "Gujarat")],
                "deccan": [("Chakan yard", "Pune", "Maharashtra")], "balaji": [("Peenya yard", "Bengaluru", "Karnataka")],
                "kolkata": [("Howrah yard", "Kolkata", "West Bengal")], "surya": [("Bhiwandi godown", "Thane", "Maharashtra")]}
    state_codes = dict((n, c) for c, n in STATES)
    for key, specs in wh_specs.items():
        org = S[key]
        pan = None
        for n, (name, city, st) in enumerate(specs, 1):
            w = db.execute(select(Warehouse).where(Warehouse.org_id == org.id, Warehouse.name == name)).scalar()
            if not w:
                from app.security import decrypt
                pan = decrypt(org.pan_enc)
                g = _gstin(state_codes[st], pan, n)
                w = Warehouse(org_id=org.id, name=name, city=city, state=st, address=f"Survey {R.randint(10, 99)}, {name}, {city}",
                              gstin_enc=encrypt(g), gstin_last4=g[-4:])
                db.add(w)
                db.flush()
            W.setdefault(key, []).append(w)
    for wh in W["mahalaxmi"][:2]:
        db.merge(WarehouseUser(warehouse_id=wh.id, user_id=admin_m.id))
    db.merge(WarehouseUser(warehouse_id=W["gujarat"][0].id, user_id=gadmin.id))
    db.merge(WarehouseUser(warehouse_id=W["deccan"][0].id, user_id=dadmin.id))

    # ---- items dealt
    deal_items = {"mahalaxmi": ["hr_coil_2", "hr_coil_3", "hr_sheet_5", "plate_10", "tmt_12"],
                  "gujarat": ["tmt_8", "tmt_12", "tmt_16", "angle_50"], "deccan": ["plate_10", "plate_20", "hr_sheet_5", "ismb_200"],
                  "balaji": ["angle_50", "ismb_200", "channel_100", "tmt_16"], "kolkata": ["erw_2in", "channel_100", "tmt_12"],
                  "surya": ["tmt_8", "hr_coil_2"]}
    buy_items = {"patel": ["ismb_200", "angle_50", "plate_10", "channel_100"], "konkan": ["hr_coil_2", "hr_sheet_5", "plate_10"],
                 "nashik": ["tmt_12", "tmt_16", "erw_2in"], "chennai": ["tmt_12", "plate_20", "ismb_200"], "om": ["angle_50", "channel_100"]}
    for k, codes in list(deal_items.items()) + list(buy_items.items()):
        org = S.get(k) or B.get(k)
        for c in codes:
            db.merge(OrgItem(org_id=org.id, item_id=items[c].id))
    for c in ("tmt_12", "tmt_8"):
        db.merge(OrgItem(org_id=raigad.id, item_id=items[c].id))

    # ---- stock lines with 90 days of rates
    base = {code: rate for code, *_, rate in ITEMS}
    city_adj = {"Navi Mumbai": 1.0, "Vapi": 0.99, "Ahmedabad": 0.985, "Rajkot": 0.99, "Pune": 1.005, "Bengaluru": 1.02,
                "Kolkata": 0.975, "Thane": 1.0}
    users_of = {k: [u.id for u in db.execute(select(User).where(User.org_id == (S[k]).id)).scalars()] for k in S}
    lines = []
    brands = {m.code: m for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "manufacturer")).scalars()}
    brand_pool = ["jsw", "tata", "sail", "amns", "jspl", "rinl"]
    for k, whs in W.items():
        for w in whs:
            for code in deal_items[k]:
                if R.random() < 0.25 and len(whs) > 1:
                    continue
                picks = R.sample(brand_pool, 2 if (k in ("mahalaxmi", "gujarat") and R.random() < 0.45) else 1)
                for bcode in picks:
                    _stock_line(db, R, S, k, w, code, brands[bcode], base, city_adj, users_of, lines, items)
    # pending product changes from stockist admins
    for (k, w, code, sl), by in zip([x for x in lines if x[0] in ("mahalaxmi", "gujarat", "deccan")][:4], [admin_m, gadmin, dadmin, admin_m]):
        db.add(ProductChange(org_id=S[k].id, warehouse_id=w.id, item_id=sl.item_id, submitted_by=by.id, kind="update",
                             stock_line_id=sl.id, brand_id=sl.brand_id,
                             change={"rate": [float(sl.rate), float(sl.rate) + R.choice([-400, 300, 650])], "qty_mt": [float(sl.qty_mt), float(sl.qty_mt) + 20]},
                             submitted_at=ago(0, R.randint(2, 30))))

    # ---- requirements, quotes, deals, orders
    buyers = [B["patel"], B["konkan"], B["nashik"], B["chennai"]]
    stockists = [S[k] for k in ("mahalaxmi", "gujarat", "deccan", "balaji", "kolkata")]
    users_b = {b.id: db.execute(select(User).where(User.org_id == b.id)).scalars().first() for b in buyers}
    deals_made = []
    for n in range(1, 31):
        b = buyers[n % 4]
        code = R.choice(buy_items[[k for k, v in B.items() if v.id == b.id][0]])
        created = ago(R.randint(0, 40), R.randint(0, 20))
        direct = n % 5 == 0
        target = R.choice(stockists) if direct else None
        req = Requirement(ref=f"REQ-{n:04d}", enquiry_no=f"ENQ-{1100 + n}", line_no=1, spec=_spec(items[code]),
                          services_wanted=[] if n % 2 else ["transport"], manufacturer_rule={"mode": "any", "brands": []},
                          address=f"{b.city}, {b.state}", buyer_org_id=b.id, kind="direct" if direct else "post", target_org_id=target.id if target else None,
                          item_id=items[code].id, qty_mt=R.choice([10, 15, 25, 40, 60]), city=b.city, state=b.state,
                          required_by=(created + timedelta(days=R.randint(5, 20))).date(), open_until=created + timedelta(days=3),
                          status="open", notified_count=1 if direct else R.randint(3, 9), created_by=users_b[b.id].id, created_at=created)
        db.add(req)
        db.flush()
        if n in (3, 11, 27):  # open requirements nobody has quoted on yet
            req.created_at, req.open_until = ago(0, n), ago(0, n) + timedelta(days=3)
            continue
        if created > ago(0, 6) and n % 2:
            if req.open_until < NOW:
                req.status = "expired"
            continue  # unanswered
        quoting = [target] if direct else R.sample(stockists, R.randint(1, 3))
        best = None
        for s in quoting:
            rate = round(base[code] * R.uniform(0.98, 1.03), -1)
            t = created + timedelta(minutes=R.randint(12, 300))
            db.add(Quote(requirement_id=req.id, stockist_org_id=s.id, buyer_org_id=b.id, side="stockist", action="quote", rate=rate,
                         qty_mt=req.qty_mt, terms="Ex-warehouse, 3 days", valid_until=t + timedelta(hours=24), created_at=t))
            if R.random() < 0.6:
                db.add(Quote(requirement_id=req.id, stockist_org_id=s.id, buyer_org_id=b.id, side="buyer", action="counter",
                             rate=rate - 300, qty_mt=req.qty_mt, created_at=t + timedelta(minutes=40)))
                db.add(Quote(requirement_id=req.id, stockist_org_id=s.id, buyer_org_id=b.id, side="stockist", action="counter",
                             rate=rate - 150, qty_mt=req.qty_mt, created_at=t + timedelta(minutes=95)))
                rate -= 150
            if not best or rate < best[1]:
                best = (s, rate, t + timedelta(minutes=120))
        if req.open_until < NOW or n % 3 == 0:
            s, rate, t = best
            db.add(Quote(requirement_id=req.id, stockist_org_id=s.id, buyer_org_id=b.id, side="buyer", action="accept", rate=rate,
                         qty_mt=req.qty_mt, created_at=t))
            req.status = "converted"
            deals_made.append((req, s, b, code, rate, t))
        elif req.open_until < NOW:
            req.status = "expired"
    # a few "buy at shown price" deals
    for i in range(3):
        k, w, code, sl = R.choice([x for x in lines if x[3].show_price and x[3].status == "live"])
        b = buyers[i]
        deals_made.append((None, S[k], b, code, float(sl.rate), ago(i * 2 + 1, 3)))

    shapes = ["accepted", "closed", "paid_failed", "dispatched", "delivered", "on_hold", "confirmed", "waiting_nbfc", "paid",
              "disputed", "disputed2", "cancelled", "awaiting", "awaiting_old", "awaiting_old2", "rejected", "accepted", "closed",
              "paid_late", "awaiting"]
    orders_made = []
    for n, ((req, s, b, code, rate, t), shape) in enumerate(zip(deals_made, shapes), 1):
        qty = float(req.qty_mt) if req else float(R.choice([10, 20, 30]))
        if shape.startswith("awaiting"):
            t = ago(0, 3) if shape == "awaiting" else ago(1 if shape == "awaiting_old" else 2, 4)
        val = round(qty * rate, 2)
        snap = {"item": items[code].name, "item_spec": items[code].data, "qty_mt": qty, "rate": rate, "value": val,
                "stockist": {"name": s.legal_name, "gstin_last4": s.gstin_last4, "city": s.city},
                "buyer": {"name": b.legal_name, "gstin_last4": b.gstin_last4, "city": b.city},
                "delivery": f"{b.city}, {b.state}", "terms": "Ex-warehouse, 3 days", "taxes": "GST 18% extra (O9 pending)"}
        d = Deal(deal_no=f"DEAL-{n:04d}", requirement_id=req.id if req else None, stockist_org_id=s.id, buyer_org_id=b.id,
                 item_id=items[code].id, qty_mt=qty, rate=rate, value=val, source="negotiation" if req else "shown_price",
                 snapshot=snap, agreed_at=t)
        db.add(d)
        db.flush()
        owner_s = db.execute(select(User).join(UserRole).join(Role).where(User.org_id == s.id, Role.code == "stockist_owner")).scalar()
        owner_b = db.execute(select(User).join(UserRole).join(Role).where(User.org_id == b.id, Role.code == "buyer_owner")).scalar()
        if shape.startswith("awaiting"):
            if shape != "awaiting":
                d.stockist_decision = "approved"
                db.add(DealApproval(deal_id=d.id, side="stockist", decision="approved", by_user=owner_s.id if owner_s else None,
                                    role_snapshot="Stockist owner", at=t + timedelta(hours=1)))
                d.reminders_sent, d.last_reminder_at = 2, ago(0, 8)
                if shape == "awaiting_old2":
                    d.escalated_at = ago(0, 5)
            continue
        if shape == "rejected":
            d.stockist_decision, d.buyer_decision, d.status, d.decided_at = "approved", "rejected", "rejected", t + timedelta(hours=5)
            db.add(DealApproval(deal_id=d.id, side="buyer", decision="rejected", by_user=owner_b.id if owner_b else None,
                                role_snapshot="Buyer owner", reason="Price too low", at=d.decided_at))
            continue
        d.stockist_decision = d.buyer_decision = "approved"
        d.status, d.decided_at = "approved", t + timedelta(hours=R.randint(1, 8))
        for side, u, role in (("stockist", owner_s, "Stockist owner"), ("buyer", owner_b, "Buyer owner")):
            db.add(DealApproval(deal_id=d.id, side=side, decision="approved", by_user=u.id if u else None, role_snapshot=role, at=d.decided_at))
        o = Order(order_no=f"ORD-26-{n:04d}", deal_id=d.id, stockist_org_id=s.id, buyer_org_id=b.id, nbfc_org_id=b.linked_nbfc_id,
                  value=val, status="waiting_nbfc", created_at=d.decided_at)
        db.add(o)
        db.flush()
        orders_made.append((o, shape, d))
        step = d.decided_at
        flow = {"waiting_nbfc": 0, "on_hold": 0, "confirmed": 1, "paid": 2, "paid_failed": 1, "paid_late": 1, "dispatched": 3,
                "delivered": 4, "accepted": 5, "closed": 6, "disputed": 5, "disputed2": 5, "cancelled": 1}[shape]
        if shape == "on_hold":
            o.status, o.hold_reason = "on_hold", "Over the buyer's available credit limit"
        if flow >= 1:
            step += timedelta(hours=R.randint(2, 10))
            o.confirmed_at, o.status = step, "confirmed"
        if shape == "paid_failed":
            for a in (1, 2):
                db.add(Payment(order_id=o.id, attempt=a, amount=val, status="failed", error="Beneficiary bank timeout" if a == 1 else "IMPS limit exceeded",
                               due_at=step + timedelta(hours=24), at=step + timedelta(hours=a * 3)))
        if shape == "paid_late":
            db.add(Payment(order_id=o.id, attempt=1, amount=val, status="pending", due_at=ago(0, 6), at=step))
        if flow >= 2:
            step += timedelta(hours=R.randint(3, 20))
            db.add(Payment(order_id=o.id, attempt=1, amount=val, status="success", reference=f"UTR{R.randint(10**9, 10**10 - 1)}",
                           due_at=step, at=step))
            db.add(LedgerEntry(order_id=o.id, org_id=s.id, entry="nbfc_disbursement", direction="cr", amount=val,
                               note="NBFC paid the stockist in full", at=step))
            o.paid_at, o.status = step, "paid"
        if flow >= 3:
            step += timedelta(hours=R.randint(4, 30))
            o.dispatched_at, o.status = step, "dispatched"
            o.dispatch = {"vehicle": f"MH{R.randint(10, 48)} AB {R.randint(1000, 9999)}", "lr_no": f"LR{R.randint(10000, 99999)}",
                          "qty_mt": qty, "photos": 3, "weighbridge_slip": True}
        if flow >= 4:
            step += timedelta(hours=R.randint(10, 40))
            o.delivered_at, o.status = step, "delivered"
            o.delivery_window_ends = step + timedelta(hours=48)
        if flow >= 5:
            step += timedelta(hours=R.randint(5, 40))
            o.accepted_at, o.status = step, "accepted"
        if flow >= 6:
            o.closed_at, o.status = step + timedelta(days=2), "closed"
        if shape in ("disputed", "disputed2"):
            o.status, o.accepted_at = "disputed", None
        if shape == "cancelled":
            o.status = "cancelled"
            db.add(Cancellation(order_id=o.id, requested_side="buyer", reason="Buyer requirement changed", stockist_agreed=True,
                                buyer_agreed=True, status="done", at=step + timedelta(hours=2)))
    # disputes
    disputed = [x for x in orders_made if x[1] in ("disputed", "disputed2")] + [x for x in orders_made if x[1] == "closed"][:1]
    for n, ((o, shape, d), kind, status) in enumerate(zip(disputed, ["damaged", "partial", "wrong_item"], ["open", "info_requested", "decided"]), 1):
        b_user = db.execute(select(User).where(User.org_id == o.buyer_org_id)).scalars().first()
        x = Dispute(dispute_no=f"DSP-{n:04d}", order_id=o.id, kind=kind, status=status, raised_by=b_user.id,
                    raised_at=(o.delivered_at or ago(3)) + timedelta(hours=6),
                    description={"damaged": "Six coils arrived with edge damage and rust spots.",
                                 "partial": "Weighbridge shows 2.4 MT less than invoiced.",
                                 "wrong_item": "Received E250 instead of E350 plates."}[kind])
        db.add(x)
        db.flush()
        db.add(DisputeMessage(dispute_id=x.id, side="buyer", by_user=b_user.id, body=x.description,
                              evidence=[{"name": "delivery_photo_1.jpg", "kind": "photo"}, {"name": "weighbridge_slip.pdf", "kind": "document"}],
                              at=x.raised_at))
        s_user = db.execute(select(User).where(User.org_id == o.stockist_org_id)).scalars().first()
        db.add(DisputeMessage(dispute_id=x.id, side="stockist", by_user=s_user.id if s_user else None,
                              body="Material was loaded in good condition; loading photos attached.",
                              evidence=[{"name": "loading_photo.jpg", "kind": "photo"}], at=x.raised_at + timedelta(hours=5)))
        if status == "info_requested":
            db.add(DisputeMessage(dispute_id=x.id, side="admin", by_user=admin.id, body="[To buyer] Please share the weighbridge slip from your site.",
                                  at=x.raised_at + timedelta(hours=9)))
        if status == "decided":
            x.decision, x.decision_reason, x.decided_by, x.decided_at = "credit", "Stockist to issue a credit note for 1.2 MT.", admin.id, x.raised_at + timedelta(days=1)
        x.raised_at = x.raised_at if status != "open" else ago(4)

    # credit profiles
    for key, nb, lim, used, emi in (("patel", shakti, 15000000, 9400000, "On time"), ("konkan", shakti, 8000000, 7600000, "On time"),
                                    ("nashik", shakti, 5000000, 1200000, "1 EMI late"), ("chennai", bharat, 20000000, 6100000, "On time")):
        db.add(CreditProfile(buyer_org_id=B[key].id, nbfc_org_id=nb.id, status="approved", limit_amount=lim, used_amount=used, emi_status=emi))
    db.add(CreditProfile(buyer_org_id=B["om"].id, nbfc_org_id=shakti.id, status="pending", limit_amount=0, used_amount=0))

    # documents
    for org in list(S.values()) + list(B.values()) + [shakti, bharat]:
        if org.status in (OrgStatus.active, OrgStatus.suspended):
            types = ["gst_certificate", "pan_card", "incorporation", "bank_proof"] + (["rbi_certificate"] if org.org_type == OrgType.nbfc else [])
            for t in types:
                _doc(db, org, t, "approved", days=R.randint(40, 120), by=None)
    _doc(db, S["gujarat"], "trade_licence", "approved", expiry=date.today() + timedelta(days=12), days=300)
    _doc(db, S["mahalaxmi"], "trade_licence", "approved", expiry=date.today() + timedelta(days=200), days=160)
    _doc(db, S["kolkata"], "trade_licence", "expired", expiry=date.today() - timedelta(days=3), days=370)
    _doc(db, S["deccan"], "trade_licence", "approved", expiry=date.today() + timedelta(days=26), days=330)
    _doc(db, B["patel"], "bank_statement_6m", "pending", nbfc=shakti.id, days=2)
    _doc(db, B["nashik"], "itr_2y", "pending", nbfc=shakti.id, days=1)
    for t in ("gst_certificate", "pan_card", "incorporation"):
        _doc(db, B["om"], t, "pending", days=1)
    _doc(db, B["om"], "bank_proof", "pending", version_count=2, queue="reuploaded", days=0)
    for t in ("gst_certificate", "pan_card", "incorporation", "bank_proof"):
        _doc(db, raigad, t, "pending", days=0)
        _doc(db, surat, t, "approved" if t != "bank_proof" else "pending", days=2)
    for t in ("gst_certificate", "pan_card"):
        _doc(db, vapi, t, "pending", days=3)
    _doc(db, ankur, "gst_certificate", "rejected", days=9)

    # sign-up history
    for org, rounds in ((B["om"], [("submitted", None, 1)]), (raigad, [("submitted", "Added by admin", 0)]),
                        (vapi, [("submitted", None, 3)]), (surat, [("submitted", None, 2), ("more_info", "Upload the LLP agreement", 1)]),
                        (ankur, [("submitted", None, 9), ("more_info", "GST name differs from the name entered", 7),
                                 ("resubmitted", None, 5), ("rejected", "Name doesn't match GST records", 4)])):
        for action, note, days in rounds:
            db.add(SignupReview(org_id=org.id, round=1 + sum(1 for a, _, _ in rounds if a == "resubmitted" and False), action=action,
                                reason=note if action == "rejected" else None, note=note, at=ago(days),
                                by_user=officer.id if action in ("more_info", "rejected") else None))
    for org in [o for o in list(S.values()) + list(B.values()) if o.status == OrgStatus.active]:
        db.add(SignupReview(org_id=org.id, action="submitted", at=org.submitted_at))
        db.add(SignupReview(org_id=org.id, action="approved", by_user=officer.id, at=org.approved_at))

    # commission rule (draft until C1–C6 are decided) + accrual
    if not db.execute(select(CommissionRule)).scalar():
        db.add(CommissionRule(name="Draft rule (until C1–C6 are decided)", payer="stockist", rate_type="percent", rate=0.25,
                              trigger="order_confirmed", collection="invoice_monthly", refund_on_cancel=True, refund_on_return=True,
                              gst_invoice=True, gst_rate=18, effective_from=ago(180), reason="Placeholder so commission can be tested",
                              created_by=admin.id))
        db.flush()
    from app.jobs import commission_accrue

    commission_accrue(db)

    # notification templates, log, announcement
    for ev, ch, title, body in TEMPLATES:
        if not db.execute(select(NotificationTemplate).where(NotificationTemplate.event == ev, NotificationTemplate.channel == ch)).scalar():
            db.add(NotificationTemplate(event=ev, channel=ch, title=title, body=body, history=[], updated_by=admin.id))
    a = Announcement(audience="stockists", title="New daily cutoff from Monday", body="Stock lines must be updated by 11:00 every day.",
                     channels=["in_app", "whatsapp"], recipients=9, sent_by=admin.id, sent_at=ago(5))
    db.add(a)
    db.flush()
    for u in db.execute(select(User).join(Organisation).where(Organisation.org_type == OrgType.stockist, User.status == UserStatus.active)).scalars():
        db.add(NotificationLog(event="announcement", channel="in_app", to_user=u.id, to_org=u.org_id, status="delivered", announcement_id=a.id, at=ago(5)))
        db.add(NotificationLog(event="announcement", channel="whatsapp", to_user=u.id, to_org=u.org_id, status="failed",
                               detail="Provider not connected yet (decision N7)", announcement_id=a.id, at=ago(5)))

    # privacy
    for u in db.execute(select(User).join(Organisation).where(Organisation.org_type.in_([OrgType.stockist, OrgType.buyer]))).scalars():
        for purpose, ver in (("terms", "v1.2"), ("privacy_policy", "v1.1"), ("nbfc_lead_sharing", "v1.0")):
            if purpose == "nbfc_lead_sharing" and u.org.org_type != OrgType.buyer:
                continue
            db.add(ConsentRecord(user_id=u.id, org_id=u.org_id, purpose=purpose, text_version=ver,
                                 given_at=u.org.submitted_at or ago(30), channel="app" if u.login_channel != LoginChannel.web else "web"))
    sagar = db.execute(select(User).where(User.phone == "+919800000022")).scalar()
    karthik = db.execute(select(User).where(User.phone == "+919800000025")).scalar()
    db.add(PrivacyRequest(ref="PR-0001", user_id=sagar.id, org_id=sagar.org_id, kind="access", details="Wants a copy of the data held about him.",
                          status="in_progress", due_at=ago(-20), created_at=ago(10),
                          history=[{"status": "received", "by": "Aarti Menon", "at": ago(10).isoformat(), "note": "Email to support"},
                                   {"status": "in_progress", "by": "Aarti Menon", "at": ago(8).isoformat(), "note": "Export being prepared"}]))
    db.add(PrivacyRequest(ref="PR-0002", user_id=karthik.id, org_id=karthik.org_id, kind="delete", details="Left the company; asks for deletion.",
                          status="received", due_at=ago(-28), created_at=ago(2),
                          history=[{"status": "received", "by": "Vikas Nair", "at": ago(2).isoformat(), "note": "Phone call"}]))
    db.add(LegalHold(entity_type="organisation", entity_id=S["surya"].id, reason="Pending dispute with an NBFC over undelivered stock",
                     placed_by=admin.id, placed_at=ago(20)))

    # job history
    for job, status, days, err, res in (("stock_cutoff", "succeeded", 0, None, {"hidden": 6}), ("quote_expiry", "succeeded", 0, None, {"expired": 2}),
                                        ("approver_reminders", "succeeded", 0, None, {"reminded": 3, "escalated": 1}),
                                        ("doc_expiry", "succeeded", 1, None, {"reminded": 2, "expired": 1}),
                                        ("delivery_auto_accept", "failed", 0, "OperationalError: could not obtain lock on orders (timeout)", None),
                                        ("commission_accrue", "succeeded", 1, None, {"earned": 9, "reversed": 1})):
        db.add(JobRun(job=job, status=status, trigger="schedule", result=res, error=err, started_at=ago(days, 2),
                      finished_at=ago(days, 2) + timedelta(seconds=3)))

    # a finished support view and some inbox items
    kavita = db.execute(select(User).where(User.phone == "+919800000003")).scalar()
    db.add(ViewAsSession(admin_user_id=admin.id, target_user_id=kavita.id, reason="Buyer couldn't see her credit limit (ticket #212)",
                         started_at=ago(3), expires_at=ago(3) + timedelta(minutes=30), ended_at=ago(3) + timedelta(minutes=18),
                         pages=[{"path": "/api/v1/me", "at": ago(3).isoformat()}, {"path": "/api/v1/auth/sessions", "at": ago(3).isoformat()}]))
    for u in (admin, admin2):
        db.add(InboxItem(user_id=u.id, kind="access_change", title="Access changed",
                         body="Aarti Menon gave Neha Kulkarni \"Approve products\" until 31 Dec. Reason: owner on leave.", created_at=ago(1)))

    # audit trail for the demo history (chain stays valid: events are appended in order)
    for e_action, actor, meta, days in (("signup.approve", officer, {"note": "All checks passed"}, 20),
                                        ("document.approve", officer, {"type": "gst_certificate"}, 18),
                                        ("access.change", admin, {"summary": "Neha Kulkarni: grant product.approve until 2026-12-31"}, 1),
                                        ("support.view_start", admin, {"summary": "Support view of Kavita Shah"}, 3),
                                        ("org.suspend", admin, {"org": "Surya Metals"}, 20)):
        audit.record(db, e_action, actor_user_id=actor.id, actor_org_id=actor.org_id, meta=meta, occurred_at=ago(days),
                     reason=meta.get("summary") or meta.get("note"))
    _seed_mahalaxmi_trade(db, S, B, W, items, lines, owner_m, admin_m)
    _seed_patel_buyer(db, S, B, items, lines)
    audit.record(db, "system.seed_demo", actor_type=ActorType.system_job, meta={"module": "system admin"})
    db.flush()
    return [
        "  Second Super admin . admin2@steelx.dev   (approves money / privileged access changes)",
        "  Limited officer .... officer2@steelx.dev (can't create officers; documents view only)",
        "  Second NBFC ........ nbfc2@steelx.dev",
        "  More company logins: stockists 98000 00011–17, buyers 98000 00021–25, pending sign-ups 98000 00031–34",
    ]


def _seed_mahalaxmi_trade(db: Session, S, B, W, items, lines, owner_m, admin_m) -> None:
    """Deterministic trading data for the demo stockist (Mahalaxmi Steels: owner 98000 00001, admin 98000 00002)
    so every stockist screen has real cases: open enquiries, a counter-offer to answer, deals to approve,
    orders to confirm and dispatch, a partial dispatch, a cancellation request and an open dispute."""
    from app import storage
    from app.models_admin import Dispatch, WarehouseService
    from app.stockist_common import breakup

    R = random.Random(2041)
    m = S["mahalaxmi"]
    kal, tal, vapi = W["mahalaxmi"]
    brands = {x.code: x for x in db.execute(select(MasterRecord).where(MasterRecord.kind == "manufacturer")).scalars()}
    for w, svc in ((kal, {"loading": ("free", None), "transport": ("per_mt", 450), "unloading": ("on_request", None)}),
                   (tal, {"loading": ("per_mt", 120), "transport": ("per_mt", 500), "unloading": ("not_offered", None)}),
                   (vapi, {"loading": ("free", None), "transport": ("not_offered", None), "unloading": ("not_offered", None)})):
        for k, (mode, rate) in svc.items():
            db.merge(WarehouseService(warehouse_id=w.id, service=k, mode=mode, rate=rate, updated_by=owner_m.id))

    def line(w, code, bcode=None):
        found = [sl for (k, ww, c, sl) in lines if k == "mahalaxmi" and ww.id == w.id and c == code and (bcode is None or sl.brand_id == brands[bcode].id)]
        if found:
            return found[0]
        sl = StockLine(org_id=m.id, warehouse_id=w.id, item_id=items[code].id, brand_id=brands[bcode or "jsw"].id, qty_mt=80,
                       rate=round(dict((c, r) for c, *_, r in ITEMS)[code] * 1.01, -1), show_price=True, status="live",
                       updated_at=ago(0, 2), updated_by=owner_m.id, rate_updated_at=ago(0, 2), qty_confirmed_at=ago(0, 2), held_mt=0)
        db.add(sl)
        db.flush()
        db.add(RateHistory(stock_line_id=sl.id, org_id=m.id, warehouse_id=w.id, item_id=sl.item_id, brand_id=sl.brand_id, city=w.city,
                           state=w.state, rate=sl.rate, qty_mt=sl.qty_mt, show_price=True, recorded_at=ago(0, 2), recorded_by=owner_m.id, how="new"))
        lines.append(("mahalaxmi", w, code, sl))
        return sl

    def hold(sl, qty):
        sl.qty_mt = max(float(sl.qty_mt), float(sl.held_mt or 0) + qty + 5)
        sl.held_mt = float(sl.held_mt or 0) + qty
        if sl.status == "sold_out":
            sl.status = "live"

    buyer_user = {k: db.execute(select(User).where(User.org_id == b.id)).scalars().first() for k, b in B.items()}
    n = [0]

    def req(key, code, qty, *, enq, line_no=1, direct=False, services=(), rule=None, hours_left=48, note=None, created_h=5):
        n[0] += 1
        b = B[key]
        r = Requirement(ref=f"REQ-M{n[0]:03d}", enquiry_no=enq, line_no=line_no, buyer_org_id=b.id, kind="direct" if direct else "post",
                        target_org_id=m.id if direct else None, item_id=items[code].id, qty_mt=qty, city=b.city, state=b.state,
                        required_by=(utcnow() + timedelta(days=10)).date(), open_until=utcnow() + timedelta(hours=hours_left),
                        status="open", notified_count=1 if direct else 6, created_by=buyer_user[key].id if buyer_user[key] else None,
                        created_at=ago(0, created_h), spec=_spec(items[code]), services_wanted=list(services),
                        manufacturer_rule=rule or {"mode": "any", "brands": []}, address=f"Site office, {b.city}, {b.state}", note=note)
        db.add(r)
        db.flush()
        return r

    def bid(rule_mode, *codes):
        return {"mode": rule_mode, "brands": [str(brands[c].id) for c in codes]}

    # ---- open enquiries (no quote from us yet)
    req("konkan", "hr_coil_2", 40, enq="ENQ-2041", services=("transport",), rule=bid("preferred", "jsw"), note="Mill test certificate needed.")
    req("konkan", "plate_10", 25, enq="ENQ-2041", line_no=2, services=("transport", "unloading"), rule=bid("exclude", "local"))
    req("patel", "hr_sheet_5", 15, enq="ENQ-2042", rule=bid("only", "jsw", "tata"), hours_left=20)
    req("chennai", "tmt_12", 30, enq="ENQ-2043", direct=True, services=("transport",), hours_left=6, created_h=2)

    # ---- negotiations
    def q(r, side, action, rate, qty, at, *, w=None, brand=None, valid_h=24, services=None):
        db.add(Quote(requirement_id=r.id, stockist_org_id=m.id, buyer_org_id=r.buyer_org_id, side=side, action=action, rate=rate, qty_mt=qty,
                     warehouse_id=w.id if w else None, brand_id=brands[brand].id if brand else None, services=services,
                     valid_until=at + timedelta(hours=valid_h) if side == "stockist" else None,
                     created_by=owner_m.id if side == "stockist" else (buyer_user[[k for k, b in B.items() if b.id == r.buyer_org_id][0]].id),
                     created_at=at))
    r1 = req("nashik", "hr_coil_3", 60, enq="ENQ-2038", created_h=20)
    q(r1, "stockist", "quote", 53900, 60, ago(0, 18), w=kal, brand="jsw", services={})
    q(r1, "buyer", "counter", 53300, 60, ago(0, 3))                      # our turn
    r2 = req("konkan", "plate_10", 20, enq="ENQ-2036", services=("transport",), created_h=9)
    q(r2, "stockist", "quote", 59600, 20, ago(0, 4), w=tal, brand="sail", valid_h=12, services={"transport": {"mode": "per_mt", "rate": 500}})
    r3 = req("patel", "hr_coil_2", 25, enq="ENQ-2031", hours_left=30, created_h=40)
    q(r3, "stockist", "quote", 54600, 25, ago(1, 14), w=kal, brand="tata", valid_h=12, services={})  # expired: we may quote again

    # ---- deals waiting for the Stockist owner
    def deal(no, key, code, qty, rate, w, bcode, *, source="negotiation", buyer_ok=False, services=None, agreed_h=3, r=None):
        b = B[key]
        sl = line(w, code, bcode)
        hold(sl, qty)
        snap = {"item": items[code].name, "item_spec": items[code].data, "qty_mt": qty, "rate": rate, "value": round(qty * rate, 2),
                "stockist": {"name": m.legal_name, "city": m.city}, "buyer": {"name": b.legal_name, "city": b.city},
                "delivery": f"{b.city}, {b.state}", "enquiry": f"{r.enquiry_no} · item {r.line_no}" if r else None}
        d = Deal(deal_no=no, requirement_id=r.id if r else None, stockist_org_id=m.id, buyer_org_id=b.id, item_id=items[code].id, qty_mt=qty,
                 rate=rate, value=round(qty * rate, 2), source=source, snapshot=snap, agreed_at=ago(0, agreed_h), warehouse_id=w.id,
                 brand_id=sl.brand_id, stock_line_id=sl.id, held_mt=qty, services=services or {},
                 buyer_decision="approved" if buyer_ok else "pending")
        db.add(d)
        db.flush()
        if buyer_ok:
            db.add(DealApproval(deal_id=d.id, side="buyer", decision="approved", by_user=buyer_user[key].id, role_snapshot="Buyer owner",
                                at=ago(0, agreed_h - 1 if agreed_h > 1 else 0)))
        return d

    r4 = req("chennai", "hr_coil_3", 35, enq="ENQ-2029", services=("transport",), created_h=30)
    r4.status = "converted"
    q(r4, "stockist", "quote", 53700, 35, ago(1, 2), w=kal, brand="jsw", services={"transport": {"mode": "per_mt", "rate": 450}})
    q(r4, "buyer", "accept", 53700, 35, ago(0, 6))
    deal("DEAL-M001", "chennai", "hr_coil_3", 35, 53700, kal, "jsw", buyer_ok=True, services={"transport": {"mode": "per_mt", "rate": 450}}, agreed_h=6, r=r4)
    deal("DEAL-M002", "konkan", "plate_10", 12, 59900, tal, "sail", source="shown_price", agreed_h=2)

    # ---- orders
    shakti_id = B["patel"].linked_nbfc_id

    def order(no, key, code, qty, rate, w, bcode, status, *, confirmed=False, sent=0.0, services=None, days=2):
        d = deal(no.replace("ORD", "DEAL"), key, code, qty, rate, w, bcode, buyer_ok=True, services=services, agreed_h=days * 24 + 5)
        d.stockist_decision, d.status, d.decided_at = "approved", "approved", ago(days, 2)
        db.add(DealApproval(deal_id=d.id, side="stockist", decision="approved", by_user=owner_m.id, role_snapshot="Stockist owner", at=d.decided_at))
        bk = breakup(db, rate, qty, services or {})
        o = Order(order_no=no, deal_id=d.id, stockist_org_id=m.id, buyer_org_id=B[key].id, nbfc_org_id=B[key].linked_nbfc_id or shakti_id,
                  value=bk["total"], status=status, created_at=ago(days, 1))
        db.add(o)
        db.flush()
        if status not in ("waiting_nbfc", "on_hold"):
            o.confirmed_at = ago(days, 0)
        if status in ("paid", "dispatched", "delivered", "disputed", "accepted"):
            o.paid_at = ago(max(days - 1, 0), 6)
            db.add(Payment(order_id=o.id, attempt=1, amount=bk["total"], status="success", reference=f"UTR{R.randint(10**9, 10**10 - 1)}",
                           due_at=o.paid_at, at=o.paid_at))
            db.add(LedgerEntry(order_id=o.id, org_id=m.id, entry="nbfc_disbursement", direction="cr", amount=bk["total"],
                               note="NBFC paid the stockist in full", at=o.paid_at))
        if confirmed or status in ("dispatched", "delivered", "disputed", "accepted"):
            o.payment_confirmed_at, o.payment_confirmed_by = ago(max(days - 1, 0), 4), admin_m.id
        seq = 0
        for part in ([sent] if 0 < sent < qty else ([qty] if status in ("dispatched", "delivered", "disputed", "accepted") else [])):
            seq += 1
            key_p, mime_p, sha_p = storage.put(png_bytes(320, 200, (120, 130, 140)))
            key_w, mime_w, sha_w = storage.put(pdf_bytes("Weighbridge slip", [f"Order {no}", f"Net weight {part:g} MT"]))
            db.add(Dispatch(order_id=o.id, seq=seq, qty_mt=part, vehicle_no=f"MH46AB{R.randint(1000, 9999)}", lr_no=f"LR{R.randint(10000, 99999)}",
                            transporter="Shree Ganesh Roadlines", photos=[{"key": key_p, "mime": mime_p, "sha256": sha_p, "name": "loading_1.png"}],
                            weighbridge={"key": key_w, "mime": mime_w, "sha256": sha_w, "name": "weighbridge.pdf"}, by_user=admin_m.id,
                            at=ago(max(days - 1, 0), 2)))
            sl = db.get(StockLine, d.stock_line_id)
            sl.qty_mt = float(sl.qty_mt) - part
            sl.held_mt = float(sl.held_mt) - part
            d.held_mt = float(d.held_mt) - part
        if status in ("dispatched", "delivered", "disputed", "accepted"):
            o.dispatched_at = ago(max(days - 1, 0), 2)
        if status in ("delivered", "disputed", "accepted"):
            o.delivered_at, o.delivery_window_ends = ago(0, 20), ago(0, 20) + timedelta(hours=48)
        return o, d

    order("ORD-26-M101", "patel", "hr_coil_2", 30, 54300, kal, None, "paid", days=1)                                   # confirm payment
    order("ORD-26-M102", "konkan", "plate_10", 40, 59400, tal, None, "paid", confirmed=True,
          services={"transport": {"mode": "per_mt", "rate": 500}})                                                     # dispatch (Neha's warehouse)
    order("ORD-26-M103", "nashik", "hr_coil_3", 50, 53500, kal, None, "paid", confirmed=True, sent=20, days=3)          # partly dispatched
    o4, _ = order("ORD-26-M104", "patel", "hr_sheet_5", 18, 55600, kal, None, "waiting_nbfc", days=1)                 # buyer asks to cancel
    db.add(Cancellation(order_id=o4.id, requested_side="buyer", reason="Buyer requirement changed", buyer_agreed=True, at=ago(0, 5)))
    order("ORD-26-M105", "chennai", "tmt_12", 22, 57600, vapi, None, "paid", confirmed=True)                           # Vapi: not Neha's
    order("ORD-26-M106", "konkan", "hr_coil_2", 16, 54100, kal, None, "delivered", days=4)
    o7, d7 = order("ORD-26-M107", "nashik", "plate_10", 28, 59200, kal, None, "disputed", days=5)
    x = Dispute(dispute_no="DSP-M001", order_id=o7.id, kind="damaged", status="open", raised_by=buyer_user["nashik"].id, raised_at=ago(0, 8),
                description="Four plates arrived with deep scratches and edge dents. Photos attached.")
    db.add(x)
    db.flush()
    db.add(DisputeMessage(dispute_id=x.id, side="buyer", by_user=buyer_user["nashik"].id, body=x.description,
                          evidence=[{"name": "plates_damage_1.jpg", "kind": "photo"}, {"name": "plates_damage_2.jpg", "kind": "photo"}], at=ago(0, 8)))

    # ---- a new item waiting for the owner (from the Stockist admin)
    db.add(ProductChange(org_id=m.id, warehouse_id=tal.id, item_id=items["tmt_12"].id, brand_id=brands["kamdhenu"].id, kind="new_line",
                         change={"qty_mt": 45, "rate": 57100, "show_price": False}, submitted_by=admin_m.id, submitted_at=ago(0, 4)))
    for code in ("hr_coil_2", "hr_coil_3", "hr_sheet_5", "plate_10", "tmt_12"):
        db.merge(OrgItem(org_id=m.id, item_id=items[code].id))
    db.add(InboxItem(user_id=owner_m.id, kind="quote_received", title="New enquiry: HR Coil 2.0 mm, 40 MT",
                     body="Konkan Fabricators · ENQ-2041", link="/stockist/enquiries", created_at=ago(0, 5)))


def _seed_patel_buyer(db: Session, S, B, items, lines) -> None:
    """Deterministic buyer data for Patel Structural Works (Buyer owner 98000 00003, Purchase manager 98000 00004):
    delivery addresses, a submitted 2-item enquiry with several offers (one to answer, one we countered), a draft,
    a deal from the Purchase manager waiting for the owner, orders on credit hold, on the way, delivered and accepted
    with EMIs, NBFC document requests and consent. Also links every older requirement to an enquiry record."""
    from app.models_admin import (ConsentRecord, Dispatch, EmiInstallment, Enquiry, Order, Payment, Quote, StockLine,
                                  Warehouse, WarehouseService)
    from app import storage
    from app.stockist_common import breakup

    R = random.Random(5101)
    brands = {x.code: x for x in db.execute(select(MasterRecord).where(MasterRecord.kind == "manufacturer")).scalars()}
    patel = B["patel"]
    kavita = db.execute(select(User).where(User.phone == "+919800000003")).scalar()
    rohan = db.execute(select(User).where(User.phone == "+919800000004")).scalar()
    addr = {}
    for key, places in {"patel": [("Changodar site", "Plot 18, Changodar GIDC, Ahmedabad", "Ahmedabad", "Gujarat"),
                                  ("Sanand works", "Survey 112, Sanand-Viramgam Road, Sanand", "Sanand", "Gujarat")],
                        "konkan": [("Turbhe workshop", "W-44, TTC MIDC, Turbhe, Navi Mumbai", "Navi Mumbai", "Maharashtra")],
                        "nashik": [("Ambad unit", "F-12, MIDC Ambad, Nashik", "Nashik", "Maharashtra")],
                        "chennai": [("Oragadam site", "Plot 7, SIPCOT Oragadam, Chennai", "Chennai", "Tamil Nadu")]}.items():
        for name, a, city, st in places:
            w = db.execute(select(Warehouse).where(Warehouse.org_id == B[key].id, Warehouse.name == name)).scalar()
            if not w:
                w = Warehouse(org_id=B[key].id, name=name, address=a, city=city, state=st)
                db.add(w)
                db.flush()
            addr.setdefault(key, []).append(w)
    site = addr["patel"][0]

    def line_of(k, code):
        for kk, w, c, sl in lines:
            if kk == k and c == code and sl.status == "live":
                return w, sl
        w = db.execute(select(Warehouse).where(Warehouse.org_id == S[k].id)).scalars().first()
        sl = db.execute(select(StockLine).where(StockLine.warehouse_id == w.id, StockLine.item_id == items[code].id)).scalars().first()
        if sl:  # reuse a sold-out or hidden line: bring it back with fresh stock
            sl.status, sl.qty_mt, sl.show_price, sl.qty_confirmed_at = "live", max(float(sl.qty_mt), float(sl.held_mt or 0) + 90), True, ago(0, 2)
            lines.append((k, w, code, sl))
            return w, sl
        sl = StockLine(org_id=S[k].id, warehouse_id=w.id, item_id=items[code].id, brand_id=brands["sail"].id, qty_mt=90, rate=60000,
                       show_price=True, status="live", updated_at=ago(0, 2), rate_updated_at=ago(0, 2), qty_confirmed_at=ago(0, 2), held_mt=0)
        db.add(sl)
        db.flush()
        lines.append((k, w, code, sl))
        return w, sl

    for k, w_services in (("deccan", {"transport": ("per_mt", 650), "loading": ("free", None)}),
                          ("balaji", {"transport": ("per_mt", 900), "loading": ("per_mt", 100)}),
                          ("gujarat", {"transport": ("per_mt", 300), "loading": ("free", None), "unloading": ("per_mt", 120)})):
        for w in db.execute(select(Warehouse).where(Warehouse.org_id == S[k].id)).scalars():
            for svc, (mode, rate) in w_services.items():
                db.merge(WarehouseService(warehouse_id=w.id, service=svc, mode=mode, rate=rate))

    # ---- submitted enquiry, two items, several offers
    now = utcnow()
    e = Enquiry(enquiry_no="ENQ-5101", buyer_org_id=patel.id, kind="post", status="submitted", delivery_warehouse_id=site.id,
                address=site.address, city=site.city, state=site.state, required_by=(now + timedelta(days=12)).date(), open_hours=96,
                services_wanted=["transport"], lines=[], created_by=rohan.id, created_at=ago(1, 4), submitted_at=ago(1, 3), submitted_by=rohan.id)
    db.add(e)
    db.flush()

    def req(code, qty, n, rule=None):
        it = items[code]
        r = Requirement(ref=f"REQ-P{n:03d}", enquiry_id=e.id, enquiry_no=e.enquiry_no, line_no=n, buyer_org_id=patel.id, kind="post", item_id=it.id,
                        qty_mt=qty, qty_unit="MT", city=site.city, state=site.state, required_by=e.required_by, open_until=ago(1, 3) + timedelta(hours=96),
                        status="open", notified_count=3, created_by=rohan.id, created_at=ago(1, 3), spec=_spec(it) | {"qty": qty, "unit": "MT"},
                        services_wanted=["transport"], manufacturer_rule=rule or {"mode": "any", "brands": []}, address=site.address)
        db.add(r)
        db.flush()
        return r

    r1 = req("ismb_200", 50, 1, {"mode": "exclude", "brands": [str(brands["local"].id)]})
    r2 = req("angle_50", 20, 2)

    def offer(r, k, rate, qty, hours_ago, services, valid_h=24, side="stockist", action="quote"):
        w, sl = line_of(k, next(c for c, i in items.items() if i.id == r.item_id))
        db.add(Quote(requirement_id=r.id, stockist_org_id=S[k].id, buyer_org_id=patel.id, side=side, action=action, rate=rate, qty_mt=qty,
                     warehouse_id=w.id, brand_id=sl.brand_id, stock_line_id=sl.id, services=services if side == "stockist" else None,
                     valid_until=ago(0, hours_ago) + timedelta(hours=valid_h) if side == "stockist" else None,
                     created_by=None, created_at=ago(0, hours_ago)))
        db.flush()

    offer(r1, "deccan", 61800, 50, 20, {"transport": {"mode": "per_mt", "rate": 650}, "loading": {"mode": "free", "rate": None}}, valid_h=40)
    offer(r1, "balaji", 61200, 50, 18, {"transport": {"mode": "per_mt", "rate": 900}}, valid_h=40)
    offer(r1, "balaji", 60600, 50, 6, None, side="buyer", action="counter")             # we countered Balaji: their turn
    offer(r2, "gujarat", 57400, 20, 3, {"transport": {"mode": "per_mt", "rate": 300}, "loading": {"mode": "free", "rate": None}}, valid_h=30)

    # ---- a draft
    db.add(Enquiry(enquiry_no="ENQ-5102", buyer_org_id=patel.id, kind="post", status="draft", delivery_warehouse_id=addr["patel"][1].id,
                   address=addr["patel"][1].address, city=addr["patel"][1].city, state=addr["patel"][1].state,
                   required_by=(now + timedelta(days=20)).date(), open_hours=72, services_wanted=[], created_by=kavita.id, created_at=ago(0, 2),
                   lines=[{"item_id": str(items["channel_100"].id), "qty": 18, "unit": "MT", "grade": None, "rule_mode": "any", "brand_ids": [], "note": None}]))

    # ---- a deal by the Purchase manager waiting for the owner (bought at Balaji's shown price)
    w, sl = line_of("balaji", "channel_100")
    sl.show_price = True
    sl.held_mt = float(sl.held_mt or 0) + 12
    sl.qty_mt = max(float(sl.qty_mt), float(sl.held_mt) + 20)
    db.add(Deal(deal_no="DEAL-P001", stockist_org_id=S["balaji"].id, buyer_org_id=patel.id, item_id=items["channel_100"].id, qty_mt=12,
                rate=sl.rate, value=round(12 * float(sl.rate), 2), source="shown_price", agreed_at=ago(0, 5), warehouse_id=w.id,
                brand_id=sl.brand_id, stock_line_id=sl.id, held_mt=12, services={},
                snapshot={"item": items["channel_100"].name, "qty_mt": 12, "rate": float(sl.rate), "stockist": {"name": S["balaji"].legal_name},
                          "warehouse": w.name, "delivery": site.address}))

    # ---- orders
    def order(no, k, code, qty, rate, status, days, services=None, emis=False):
        w, sl = line_of(k, code)
        d = Deal(deal_no=no.replace("ORD", "DEAL"), stockist_org_id=S[k].id, buyer_org_id=patel.id, item_id=items[code].id, qty_mt=qty, rate=rate,
                 value=round(qty * rate, 2), source="negotiation", agreed_at=ago(days + 1), decided_at=ago(days), status="approved",
                 stockist_decision="approved", buyer_decision="approved", warehouse_id=w.id, brand_id=sl.brand_id, stock_line_id=sl.id,
                 held_mt=qty if status in ("on_hold", "waiting_nbfc") else 0, services=services or {},
                 snapshot={"item": items[code].name, "qty_mt": qty, "rate": rate, "stockist": {"name": S[k].legal_name}, "warehouse": w.name,
                           "delivery": site.address})
        if d.held_mt:
            sl.held_mt = float(sl.held_mt or 0) + qty
            sl.qty_mt = max(float(sl.qty_mt), float(sl.held_mt) + 10)
        db.add(d)
        db.flush()
        total = breakup(db, rate, qty, services or {})["total"]
        o = Order(order_no=no, deal_id=d.id, stockist_org_id=S[k].id, buyer_org_id=patel.id, nbfc_org_id=patel.linked_nbfc_id, value=total,
                  qty_mt=qty, status=status, created_at=ago(days))
        if status == "on_hold":
            o.hold_reason = "Order is above the available credit limit"
        db.add(o)
        db.flush()
        if status in ("dispatched", "delivered", "accepted"):
            o.confirmed_at, o.paid_at, o.payment_confirmed_at = ago(days, 2), ago(days, 1), ago(days, 1)
            db.add(Payment(order_id=o.id, attempt=1, amount=total, status="success", reference=f"UTR{R.randint(10**9, 10**10 - 1)}", due_at=o.paid_at, at=o.paid_at))
            kp, mp, hp = storage.put(png_bytes(320, 200, (110, 120, 130)))
            kw, mw, hw = storage.put(pdf_bytes("Weighbridge slip", [f"Order {no}", f"Net {qty:g} MT"]))
            db.add(Dispatch(order_id=o.id, seq=1, qty_mt=qty, vehicle_no=f"GJ01AB{R.randint(1000, 9999)}", lr_no=f"LR{R.randint(10000, 99999)}",
                            transporter="Shree Balaji Carriers", photos=[{"key": kp, "mime": mp, "sha256": hp, "name": "loading.png"}],
                            weighbridge={"key": kw, "mime": mw, "sha256": hw, "name": "weighbridge.pdf"}, at=ago(max(days - 1, 0), 3)))
            o.dispatched_at = ago(max(days - 1, 0), 3)
        if status in ("delivered", "accepted"):
            o.delivered_at = ago(0, 10) if status == "delivered" else ago(days - 2)
            o.delivery_window_ends = o.delivered_at + timedelta(hours=48)
        if status == "accepted":
            o.accepted_at = ago(days - 3)
            for i in range(1, 7):
                due = (o.accepted_at + timedelta(days=30 * i)).date()
                db.add(EmiInstallment(order_id=o.id, buyer_org_id=patel.id, nbfc_org_id=patel.linked_nbfc_id, seq=i, due_date=due,
                                      amount=round(total * 1.018 / 6, 2), principal=round(total / 6, 2), interest=round(total * 0.018 / 6, 2),
                                      status="paid" if due < date.today() else "due",
                                      paid_at=datetime.combine(due, datetime.min.time()).replace(tzinfo=o.accepted_at.tzinfo) if due < date.today() else None))
        return o

    order("ORD-26-P201", "deccan", "plate_10", 30, 59800, "on_hold", 1)
    order("ORD-26-P202", "balaji", "ismb_200", 25, 61500, "dispatched", 3, {"transport": {"mode": "per_mt", "rate": 900}})
    order("ORD-26-P203", "gujarat", "angle_50", 18, 57200, "delivered", 4)
    order("ORD-26-P204", "deccan", "ismb_200", 40, 61000, "accepted", 75, {"transport": {"mode": "per_mt", "rate": 650}}, emis=True)

    # ---- credit: consent, a document to upload again
    db.add(ConsentRecord(user_id=kavita.id, org_id=patel.id, purpose="nbfc_lead_sharing", text_version="nbfc-1.0", given_at=ago(40)))
    d = _doc(db, patel, "itr_2y", "reupload", nbfc=patel.linked_nbfc_id, days=3)
    d.reason, d.note = "Unclear copy", "Please upload a clearer scan of both years' ITR acknowledgements."
    db.flush()
    _backfill_enquiries(db)


def _backfill_enquiries(db: Session) -> None:
    """Older requirements (seeded before enquiries existed) get an enquiry record so buyers see them grouped."""
    from app.models_admin import Enquiry

    groups = {}
    for r in db.execute(select(Requirement).where(Requirement.enquiry_id.is_(None)).order_by(Requirement.created_at)).scalars():
        groups.setdefault((r.buyer_org_id, r.enquiry_no or f"ENQ-R{r.ref[-4:]}"), []).append(r)
    for (org, no), rs in groups.items():
        if db.execute(select(Enquiry).where(Enquiry.enquiry_no == no)).scalar():
            no = f"{no}-{str(org)[:4].upper()}"
        f0 = rs[0]
        e = Enquiry(enquiry_no=no, buyer_org_id=org, kind=f0.kind, target_org_id=f0.target_org_id,
                    status="submitted" if any(x.status == "open" for x in rs) else "closed", address=f0.address, city=f0.city, state=f0.state,
                    required_by=f0.required_by, services_wanted=f0.services_wanted or [], lines=[], created_by=f0.created_by,
                    created_at=f0.created_at, submitted_at=f0.created_at, submitted_by=f0.created_by)
        db.add(e)
        db.flush()
        for x in rs:
            x.enquiry_id, x.enquiry_no = e.id, no
