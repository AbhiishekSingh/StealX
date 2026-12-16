"""Permission catalogue, admin modules and the default access matrix.

Everything here is only the DEFAULT. The Super admin changes any of it at run time through
Roles & access and Admin team; nothing in code depends on a role name.
"""

# ---------------------------------------------------------------- admin modules (D11)
# key, label, default rights for a NEW Verification officer: none | view | full
ADMIN_MODULES = [
    ("dashboard", "Dashboard", "view"),
    ("signups", "Sign-up approvals", "full"),
    ("documents", "Document verification", "full"),
    ("orgs", "Companies", "view"),
    ("users", "Users", "view"),
    ("team", "Admin team", "none"),
    ("access", "Roles & access", "none"),
    ("masters", "Masters", "view"),
    ("settings", "Platform settings", "none"),
    ("stock", "Stock & price history", "none"),
    ("products", "Product approvals", "none"),
    ("requirements", "Requirements", "none"),
    ("deals", "Deals & escalation", "none"),
    ("orders", "Orders & payments", "none"),
    ("disputes", "Disputes", "none"),
    ("commission", "Commission", "none"),
    ("reports", "Reports", "view"),
    ("audit", "Audit & security", "view"),
    ("notifications", "Notifications", "none"),
    ("view_as", "View as user", "none"),
    ("privacy", "Privacy & retention", "none"),
    ("health", "System health", "none"),
]
MODULE_KEYS = [m[0] for m in ADMIN_MODULES]
# For officers these modules are limited to their own work (spec §2: "own actions only",
# "verification reports"); the limit is carried as scope "own".
OFFICER_OWN_SCOPE = {"audit", "reports"}
PRIVILEGED_MODULES = {"team", "access", "settings", "view_as", "privacy", "health"}

# code: (description, category, risk)
PERMISSIONS: dict[str, tuple[str, str, str]] = {
    "portal.admin.super": ("Sign in to the admin panel as Super admin", "portal", "privileged"),
    "portal.admin.officer": ("Sign in to the admin panel as Verification officer", "portal", "privileged"),
    "portal.nbfc": ("Sign in to the NBFC portal", "portal", "normal"),
    "admin.officer.create": ("Create Verification officers (equal or lesser rights)", "admin", "privileged"),
    "deal.escalate_approve": ("Approve or reject a deal on an owner's behalf (escalation)", "admin", "money"),
    "onboarding.view_own": ("See and correct your own company sign-up", "company", "normal"),
    "staff.manage": ("Add and manage staff in your own company", "company", "normal"),
    "company.view": ("See your company profile, documents and your own activity", "company", "normal"),
    "company.manage": ("Upload company documents and ask Steel Exchange to change the company profile", "company", "normal"),
    "support.raise": ("Raise and follow help & support tickets", "company", "normal"),
    "address.manage": ("Add delivery addresses and switch them off", "company", "normal"),
    "warehouse.manage": ("Add warehouses, set services, and work on every warehouse of the company", "company", "normal"),
    "order.view": ("See your company's orders and their status", "fulfilment", "normal"),
    "credit.manage": ("Give consent to NBFCs and upload the documents they ask for", "finance", "normal"),
    # the confirmed "Who can do what" table (updated 9 Dec 2026)
    "document.verify": ("Verify legal documents", "trading", "normal"),
    "credit.decide": ("Decide buyer credit", "finance", "money"),
    "product.update": ("Update products and stock", "trading", "normal"),
    "product.approve": ("Approve products", "trading", "normal"),
    "price.show": ("Show price to buyers", "trading", "normal"),
    "product.view": ("See products", "trading", "normal"),
    "requirement.post": ("Post a requirement or ask a stockist", "trading", "normal"),
    "price.negotiate": ("Send or counter prices", "trading", "normal"),
    "deal.buy_shown": ("Buy at shown price", "trading", "normal"),
    "negotiation.view": ("View negotiations", "trading", "normal"),
    "deal.approve": ("Approve the final deal", "trading", "money"),
    "payment.disburse": ("Pay the stockist", "finance", "money"),
    "dispatch.manage": ("Dispatch goods", "fulfilment", "normal"),
    "delivery.respond": ("Accept or dispute delivery", "fulfilment", "normal"),
    "dispute.resolve": ("Resolve disputes", "fulfilment", "normal"),
    "dispute.respond": ("Respond to disputes", "fulfilment", "normal"),
}
for key, label, _ in ADMIN_MODULES:
    risk = "privileged" if key in PRIVILEGED_MODULES else "normal"
    PERMISSIONS[f"admin.{key}.view"] = (f"{label}: view", "admin", "normal")
    PERMISSIONS[f"admin.{key}.manage"] = (f"{label}: full", "admin", risk)

MONEY_PERMISSIONS = {c for c, v in PERMISSIONS.items() if v[2] == "money"}

# ---------------------------------------------------------------- the editable access table (D12)
# permission, label, allowed cell values. "responds" on the disputes row maps to dispute.respond.
MATRIX_ROWS = [
    ("document.verify", "Verify legal documents", ["yes", "no"]),
    ("credit.decide", "Decide buyer credit", ["yes", "no"]),
    ("product.update", "Update products / stock", ["yes", "no"]),
    ("product.approve", "Approve products", ["yes", "no"]),
    ("price.show", "Show price to buyers", ["yes", "no"]),
    ("product.view", "See products", ["yes", "view", "approved_only", "no"]),
    ("requirement.post", "Post requirement / ask a stockist", ["yes", "no"]),
    ("price.negotiate", "Send or counter prices", ["yes", "no"]),
    ("deal.buy_shown", "Buy at shown price", ["yes", "no"]),
    ("negotiation.view", "View negotiations", ["yes", "view", "no"]),
    ("deal.approve", "Approve final deal", ["yes", "no"]),
    ("payment.disburse", "Pay the stockist", ["yes", "no"]),
    ("dispatch.manage", "Dispatch goods", ["yes", "no"]),
    ("delivery.respond", "Accept or dispute delivery", ["yes", "no"]),
    ("dispute.resolve", "Resolve disputes", ["yes", "responds", "no"]),
]
MATRIX_COLUMNS = ["super_admin", "stockist_admin", "stockist_owner", "buyer_owner", "purchase_manager", "nbfc_user"]


def _admin(level_by_module: dict[str, str], own_scope: set[str] = frozenset()) -> dict:
    out = {}
    for key, lvl in level_by_module.items():
        scope = "own" if key in own_scope else "all"
        if lvl in ("view", "full"):
            out[f"admin.{key}.view"] = (scope, "view")
        if lvl == "full":
            out[f"admin.{key}.manage"] = (scope, "full")
    return out


SUPER_RIGHTS = {k: "full" for k in MODULE_KEYS}
OFFICER_DEFAULT_RIGHTS = {k: d for k, _, d in ADMIN_MODULES}

# role code: (name, org_type, default login channel, {permission: (scope, level)})
ROLES: dict[str, tuple[str, str, str, dict[str, tuple[str, str]]]] = {
    "super_admin": ("Super admin", "platform", "web", {
        "portal.admin.super": ("all", "yes"), "admin.officer.create": ("all", "yes"),
        "deal.escalate_approve": ("all", "yes"),
        "document.verify": ("all", "yes"), "product.view": ("all", "view"),
        "negotiation.view": ("all", "view"), "dispute.resolve": ("all", "yes"),
        **_admin(SUPER_RIGHTS),
    }),
    "verification_officer": ("Verification officer", "platform", "web", {
        "portal.admin.officer": ("all", "yes"), "admin.officer.create": ("all", "yes"),
        "document.verify": ("all", "yes"),
        **_admin(OFFICER_DEFAULT_RIGHTS, OFFICER_OWN_SCOPE),
    }),
    "stockist_admin": ("Stockist admin", "stockist", "web", {
        "company.view": ("own_org", "yes"), "support.raise": ("own_org", "yes"),
        "product.update": ("own_org", "yes"), "price.show": ("own_org", "yes"),
        "product.view": ("own_org", "yes"), "price.negotiate": ("own_org", "yes"),
        "negotiation.view": ("own_org", "yes"), "dispatch.manage": ("own_org", "yes"),
        "dispute.respond": ("own_org", "responds"), "order.view": ("own_org", "yes"),
    }),
    "stockist_owner": ("Stockist owner", "stockist", "app", {
        "company.view": ("own_org", "yes"), "company.manage": ("own_org", "yes"), "support.raise": ("own_org", "yes"),
        "product.update": ("own_org", "yes"), "product.approve": ("own_org", "yes"),
        "price.show": ("own_org", "yes"), "product.view": ("own_org", "yes"),
        "price.negotiate": ("own_org", "yes"), "negotiation.view": ("own_org", "view"),
        "deal.approve": ("own_org", "yes"), "staff.manage": ("own_org", "yes"),
        "warehouse.manage": ("own_org", "yes"), "order.view": ("own_org", "yes"),
    }),
    "buyer_owner": ("Buyer owner", "buyer", "app", {
        "address.manage": ("own_org", "yes"),
        "company.view": ("own_org", "yes"), "company.manage": ("own_org", "yes"), "support.raise": ("own_org", "yes"),
        "product.view": ("all", "approved_only"), "requirement.post": ("own_org", "yes"),
        "price.negotiate": ("own_org", "yes"), "deal.buy_shown": ("own_org", "yes"),
        "negotiation.view": ("own_org", "yes"), "deal.approve": ("own_org", "yes"),
        "delivery.respond": ("own_org", "yes"), "dispute.respond": ("own_org", "responds"),
        "staff.manage": ("own_org", "yes"), "order.view": ("own_org", "yes"), "credit.manage": ("own_org", "yes"),
    }),
    "purchase_manager": ("Purchase manager", "buyer", "web", {
        "address.manage": ("own_org", "yes"),
        "company.view": ("own_org", "yes"), "support.raise": ("own_org", "yes"),
        "product.view": ("all", "approved_only"), "requirement.post": ("own_org", "yes"),
        "price.negotiate": ("own_org", "yes"), "deal.buy_shown": ("own_org", "yes"),
        "negotiation.view": ("own_org", "view"), "order.view": ("own_org", "yes"),
    }),
    "nbfc_user": ("NBFC", "nbfc", "web", {
        "portal.nbfc": ("all", "yes"), "document.verify": ("all", "yes"),
        "credit.decide": ("all", "yes"), "payment.disburse": ("all", "yes"),
    }),
}

# ---------------------------------------------------------------- platform settings (spec §10, features §2.14)
# key: (label, default value, kind, help, (min, max) for numbers, unit)
SETTINGS = {
    "quote_validity_hours": ("Quote validity", 24, "number", "Default validity of a new quote.", (1, 720), "hours"),
    "stock_cutoff_time": ("Daily stock-update cutoff", "11:00", "time", "Stock lines not updated by this time are hidden from buyers.", None, None),
    "stockist_admin_needs_approval": ("Stockist admin changes need owner approval", True, "bool", "When on, a Stockist admin's daily quantity and rate changes wait for the Stockist owner.", None, None),
    "approver_reminder_hours": ("Remind a silent approver after", 4, "number", "Hours after a deal is agreed before the silent owner is reminded.", (1, 168), "hours"),
    "approver_escalate_hours": ("Escalate to admin after", 24, "number", "Hours after a deal is agreed before it joins the escalation queue.", (1, 336), "hours"),
    "delivery_window_hours": ("Delivery acceptance window", 48, "number", "After this, a delivery is accepted automatically.", (1, 720), "hours"),
    "dispute_response_hours_buyer": ("Dispute: buyer response time", None, "optional_number", "Leave blank for no deadline.", (1, 720), "hours"),
    "dispute_response_hours_stockist": ("Dispute: stockist response time", None, "optional_number", "Leave blank for no deadline.", (1, 720), "hours"),
    "dispute_decision_hours_admin": ("Dispute: admin decision time", None, "optional_number", "Leave blank for no deadline. Overdue disputes are flagged on the dashboard.", (1, 720), "hours"),
    "direct_request_reply_hours": ("Direct request reply time", 6, "number", "If a stockist doesn't reply in this time, the buyer is offered \"post to all\".", (1, 168), "hours"),
    "requirement_open_days": ("Default requirement open period", 3, "number", "Buyers can change it per requirement.", (1, 60), "days"),
    "doc_expiry_reminder_days": ("Document expiry reminders", [30, 15, 7], "day_list", "Days before expiry when the company is reminded.", (1, 365), "days"),
    "otp_ttl_seconds": ("OTP valid for", 300, "number", "Within the Q1SSL standard's safe limits.", (120, 600), "seconds"),
    "staff_idle_minutes": ("Admin & NBFC idle timeout", 30, "number", "Within the Q1SSL standard's safe limits.", (5, 60), "minutes"),
    "company_web_days": ("Company web session length", 7, "number", "Within the Q1SSL standard's safe limits.", (1, 30), "days"),
    "view_as_minutes": ("\"View as user\" duration", 30, "number", "How long a support view lasts.", (5, 120), "minutes"),
    "second_admin_for_money": ("Second Super admin for money rights", True, "bool", "Money and privileged access changes wait for a different Super admin (O5).", None, None),
    "stock_reminder_minutes": ("Remind stockists before the cutoff", 60, "number", "Minutes before the daily cutoff when stockists with unconfirmed stock get a reminder.", (10, 360), "minutes"),
    "self_pay_advance_days": ("Days to pay an advance order", 3, "number", "A pay-myself order with full payment before dispatch is cancelled, and its stock released, if the buyer hasn't paid within this many days.", (1, 30), "days"),
    "delivery_window_reminder_hours": ("Remind buyers before the delivery window ends", 12, "number", "Hours before auto-acceptance when the Buyer owner is reminded to accept or dispute.", (1, 72), "hours"),
    "job_max_attempts": ("Background job attempts", 3, "number", "A failed job is retried with a growing wait (5, 10, 20 min…) up to this many attempts, then all Super admins are alerted.", (1, 6), "attempts"),
    "gst_percent": ("GST on steel and services", 18, "number", "Used for the price breakup on quotes, deals and orders.", (0, 40), "%"),
    "unusual_price_pct": ("Unusual price alert", 8, "number", "Alert when a rate moves more than this from the previous day.", (1, 50), "%"),
    # Target times for the dashboard work queue. An item older than its target is shown as overdue.
    "target_signup_hours": ("Target: review a sign-up", 96, "number", "Dashboard work queue marks older sign-ups as overdue.", (1, 720), "hours"),
    "target_document_hours": ("Target: verify a document", 96, "number", "Dashboard work queue marks older documents as overdue.", (1, 720), "hours"),
    "target_product_hours": ("Target: product approval", 24, "number", "Time a stockist owner should take to approve a product change.", (1, 720), "hours"),
    "target_quote_hours": ("Target: first quote on a requirement", 24, "number", "Open requirements with no quote after this are overdue.", (1, 720), "hours"),
    "target_escalation_hours": ("Target: resolve an escalated deal", 2, "number", "Time the admin team should take on an escalated deal.", (1, 168), "hours"),
    "target_nbfc_hold_hours": ("Target: NBFC hold", 48, "number", "Orders held by the NBFC longer than this are overdue.", (1, 720), "hours"),
    "target_access_hours": ("Target: second approval of an access change", 24, "number", "Pending access changes older than this are overdue.", (1, 720), "hours"),
}
