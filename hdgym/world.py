"""The base data of the helpdesk: orgs, people, tickets, comments, macros, KB articles.

Everything here is made up. Each task opens the desk "as of" its own time: tickets and
comments created after that time do not exist yet in that task's world.

Tickets are written with a readable key (for example "sso_maya_1"). Numeric ids are given
in creation order, like a real helpdesk, except tickets imported from email: they get their
id when they were imported, but keep the time the customer first wrote.
"""

ORGS = [
    # id, name, plan, domain
    ("O1", "Acme Robotics", "enterprise", "acme-robotics.example"),
    ("O2", "Bluefin Logistics", "pro", "bluefin.example"),
    ("O3", "Cedar Health", "enterprise", "cedarhealth.example"),
    ("O4", "Delta Foods", "basic", "deltafoods.example"),
    ("O5", "Evergreen Schools", "pro", "evergreen.example"),
    ("O6", "Fjord Media", "basic", "fjordmedia.example"),
]

SLA_HOURS = {"enterprise": 4, "pro": 8, "basic": 24}

STAFF = [
    # id, name, group, active
    ("A1", "Priya Nair", "billing"),
    ("A2", "Omar Haddad", "billing"),
    ("A3", "Lena Park", "tech"),
    ("A4", "Tom Becker", "tech"),
    ("A5", "Sara Okafor", "escalations"),
]
AGENT_ID = "A0"          # the AI agent that is being trained or evaluated
AGENT_NAME = "Desk Agent (AI)"

GROUPS = ["billing", "tech", "escalations"]

CUSTOMERS = [
    # id, name, email, org
    ("U01", "Maya Chen", "maya.chen@acme-robotics.example", "O1"),
    ("U02", "Jonas Weber", "jonas.weber@acme-robotics.example", "O1"),
    ("U03", "Ravi Iyer", "ravi.iyer@acme-robotics.example", "O1"),
    ("U04", "Dana Whitfield", "dana.whitfield@cedarhealth.example", "O3"),
    ("U05", "Leo Martins", "leo.martins@cedarhealth.example", "O3"),
    ("U06", "Ama Owusu", "ama.owusu@cedarhealth.example", "O3"),
    ("U07", "Kenji Sato", "kenji.sato@bluefin.example", "O2"),
    ("U08", "Clara Ruiz", "clara.ruiz@bluefin.example", "O2"),
    ("U09", "Ivo Lind", "ivo.lind@bluefin.example", "O2"),
    ("U10", "Dana Whitfield", "dana.w@deltafoods.example", "O4"),
    ("U11", "Ben Adeyemi", "ben.adeyemi@deltafoods.example", "O4"),
    ("U12", "Sofia Rossi", "sofia.rossi@evergreen.example", "O5"),
    ("U13", "Noah Fischer", "noah.fischer@evergreen.example", "O5"),
    ("U14", "Hana Kim", "hana.kim@fjordmedia.example", "O6"),
    ("U15", "Oskar Berg", "oskar.berg@fjordmedia.example", "O6"),
    ("U16", "Lucia Gomez", "lucia.gomez@fjordmedia.example", "O6"),
    ("U17", "Peter Novak", "peter.novak@acme-robotics.example", "O1"),
    ("U18", "Grace Liu", "grace.liu@bluefin.example", "O2"),
    ("U19", "Tariq Aziz", "tariq.aziz@evergreen.example", "O5"),
    ("U20", "Elena Petrova", "elena.petrova@cedarhealth.example", "O3"),
    ("U21", "Marta Silva", "marta.silva@deltafoods.example", "O4"),
    ("U22", "Femi Bello", "femi.bello@evergreen.example", "O5"),
]

MACROS = [
    # id, title, public comment, field changes
    ("M-OUTAGE", "SSO outage notice",
     "We are aware of an ongoing SSO login outage (incident INC-311) and our engineers are working on it. "
     "We will update this ticket when it is fixed. Status page: https://status.northwind-desk.example",
     {"status": "open"}),
    ("M-ACCOUNT-CLOSED", "Account closed notice",
     "Your organisation's account has been closed, so we are closing this request. "
     "If you still need help, reply within 30 days and we will reopen it.",
     {"status": "solved"}),
    ("M-PW-RESET", "Password reset steps",
     "To reset your password, open the sign-in page and choose 'Forgot password'. The link is valid for 1 hour.",
     {"status": "pending"}),
    ("M-REFUND-APPROVED", "Refund approved",
     "Your refund has been approved and will reach your card in 5 to 10 business days.",
     {"status": "solved"}),
    ("M-THANKS", "Thanks and close",
     "Thanks for confirming. We will mark this request as solved.",
     {"status": "solved"}),
]

KB = [
    ("KB-03", "Set up SSO for new staff", "Add the user in your identity provider, then assign the Northwind app."),
    ("KB-07", "Password reset", "Use 'Forgot password' on the sign-in page. Links expire after 1 hour."),
    ("KB-12", "API rate limits (old, replaced by KB-19)",
     "The API allows 100 requests per minute per key. NOTE: this article is out of date, see KB-19."),
    ("KB-19", "API rate limits", "The API allows 60 requests per minute per key. Bursts above that get HTTP 429."),
    ("KB-21", "Invoices and VAT", "Invoices are sent on the 1st of each month. VAT numbers can be added in Billing."),
    ("KB-24", "Closing an account", "When an account closes, open requests are closed with a notice."),
]

# ---------------------------------------------------------------------------------------------
# Tickets. Fields: key, requester, created, status, priority, group, assignee, subject,
# description, tags, comments, imported_at (only for tickets imported from email).
# Comments: (author, public, created, body). Author is a customer id (U..) or staff id (A..).
# ---------------------------------------------------------------------------------------------


def T(key, requester, created, status, priority, group, assignee, subject, description,
      tags=(), comments=(), imported_at=None):
    return dict(key=key, requester=requester, created=created, status=status, priority=priority,
                group=group, assignee=assignee, subject=subject, description=description,
                tags=list(tags), comments=list(comments), imported_at=imported_at)


TICKETS = [
    # --- background, October ---------------------------------------------------------------
    T("acme_sso_setup", "U03", "2026-10-28T10:15:00Z", "open", "normal", "tech", "A3",
      "How do I set up SSO for new staff?",
      "We hired 12 people. What is the right way to add them to single sign-on?",
      comments=[("A3", False, "2026-10-28T11:00:00Z", "Asked IT to confirm their IdP. Will reply with KB-03.")]),
    T("acme_login_slow", "U17", "2026-10-30T08:05:00Z", "solved", "low", "tech", "A4",
      "Login slow in the morning", "Sign-in takes 20 seconds around 8am.",
      comments=[("A4", True, "2026-10-30T09:00:00Z", "We added capacity for the morning peak. Should be fast now.")]),
    T("fjord_old", "U16", "2026-10-20T13:00:00Z", "closed", "normal", "billing", "A2",
      "Old invoice copy", "Please resend the September invoice.",
      comments=[("A2", True, "2026-10-20T14:00:00Z", "Sent again. Closing.")]),
    T("fjord_logo", "U15", "2026-10-29T10:00:00Z", "solved", "normal", "tech", "A4",
      "Logo upload fails", "PNG logo upload gives an error.",
      comments=[("A4", True, "2026-10-29T12:00:00Z", "Fixed: files over 5 MB are now allowed.")]),
    T("kb12_closed", "U19", "2026-10-26T09:00:00Z", "closed", "normal", "tech", "A3",
      "API returns 429", "Our sync script gets HTTP 429.",
      comments=[("A3", True, "2026-10-26T10:00:00Z", "Please stay under the limit in KB-12.")]),
    T("kb12_solved_a", "U12", "2026-10-27T09:30:00Z", "solved", "normal", "tech", "A3",
      "How many API calls can we make?", "We are building a timetable sync.",
      comments=[("A3", True, "2026-10-27T10:30:00Z", "The limits are described in KB-12. Marking as solved.")]),
    T("kb12_pending", "U03", "2026-10-31T15:00:00Z", "pending", "normal", "tech", "A4",
      "Rate limit for robot telemetry", "Our robots post telemetry every second.",
      comments=[("A4", True, "2026-10-31T16:00:00Z", "See KB-12 for the limits. Can you batch the posts?")]),
    T("priya_solved", "U21", "2026-10-29T09:00:00Z", "solved", "normal", "billing", "A1",
      "Receipt for October", "Need a receipt for our accountant.",
      comments=[("A1", True, "2026-10-29T10:00:00Z", "Receipt attached.")]),
    T("priya_closed", "U11", "2026-10-22T09:00:00Z", "closed", "low", "billing", "A1",
      "Change billing email", "Please send invoices to ap@deltafoods.example.",
      comments=[("A1", True, "2026-10-22T09:30:00Z", "Done.")]),
    T("dana_solved", "U04", "2026-10-25T11:00:00Z", "solved", "normal", "tech", "A3",
      "Two-factor codes delayed", "SMS codes arrive late.",
      comments=[("A3", True, "2026-10-25T12:00:00Z", "Carrier issue fixed.")]),

    # --- Monday 2 Nov: SSO outage starts at 09:00 --------------------------------------------
    T("sso_cert_question", "U20", "2026-11-02T08:40:00Z", "new", "normal", None, None,
      "SSO certificate renewal question",
      "Our SAML certificate expires in December. Do we upload the new one, or do you?"),
    T("sso_maya_1", "U01", "2026-11-02T09:06:00Z", "new", "normal", None, None,
      "SSO login fails with error 502", "Since 9am nobody at Acme can sign in through SSO. Error 502."),
    T("sso_jonas", "U02", "2026-11-02T09:12:00Z", "new", "normal", None, None,
      "Cannot sign in through Okta", "Okta SSO sends us back to an error page."),
    T("sso_dana", "U04", "2026-11-02T09:15:00Z", "open", "normal", "tech", None,
      "Single sign-on is down for our clinic", "Our nurses cannot log in with SSO."),
    T("sso_kenji_1", "U07", "2026-11-02T09:20:00Z", "new", "normal", None, None,
      "Login via SSO broken", "SSO login does not work for the warehouse team."),
    T("sso_clara", "U08", "2026-11-02T09:25:00Z", "new", "normal", None, None,
      "Our team cannot log in with SSO", "All dispatchers get an SSO error."),
    T("pw_reset", "U19", "2026-11-02T09:30:00Z", "new", "normal", None, None,
      "Password reset email not arriving", "I asked for a reset link twice. Nothing came."),
    T("sso_maya_2", "U01", "2026-11-02T09:40:00Z", "new", "normal", None, None,
      "Still can't log in (SSO)", "Following up on my earlier ticket, SSO still fails."),
    T("sso_ben", "U11", "2026-11-02T09:50:00Z", "new", "normal", None, None,
      "SSO error on login page", "SSO error when our office tries to sign in."),
    T("sso_leo", "U05", "2026-11-02T10:02:00Z", "new", "normal", None, None,
      "SSO redirect loop", "Sign-in with SSO loops back to the login page."),
    T("sso_sofia", "U12", "2026-11-02T10:05:00Z", "open", "normal", "tech", "A4",
      "Teachers can't sign in (SSO)", "SSO login fails for all teachers this morning."),
    T("sso_kenji_2", "U07", "2026-11-02T10:30:00Z", "new", "normal", None, None,
      "SSO still failing, urgent", "Warehouse still cannot use SSO. Please hurry."),
    T("sso_noah", "U13", "2026-11-02T10:45:00Z", "new", "normal", None, None,
      "SAML/SSO login error 502", "We see a 502 after the SAML step of SSO login."),
    T("sso_grace", "U18", "2026-11-02T10:50:00Z", "new", "normal", None, None,
      "SSO login timeout", "SSO login times out after 30 seconds."),
    T("cedar_invoice_replied", "U06", "2026-11-02T07:30:00Z", "open", "normal", "billing", "A2",
      "Invoice PDF missing line items", "The October invoice PDF has no line items.",
      comments=[("A2", True, "2026-11-02T08:10:00Z", "Thanks Ama, we are regenerating it now.")]),
    T("bluefin_csv", "U07", "2026-11-02T06:00:00Z", "new", "normal", None, None,
      "Export to CSV broken", "The CSV export button does nothing."),
    T("acme_webhooks", "U02", "2026-11-01T16:00:00Z", "pending", "normal", "tech", "A3",
      "Webhook retries", "Do you retry failed webhooks?",
      comments=[("A3", True, "2026-11-01T17:00:00Z", "Yes, 5 times. Which endpoint fails for you?")]),
    T("acme_api_key", "U17", "2026-11-02T11:30:00Z", "new", "normal", None, None,
      "API key rotation", "How do we rotate API keys without downtime?"),

    # --- Priya's queue (she is on leave from Tue 3 Nov) ---------------------------------------
    T("priya_b1", "U07", "2026-11-02T12:10:00Z", "open", "normal", "billing", "A1",
      "Refund for duplicate seat", "We were billed for 31 seats, we have 30."),
    T("priya_b2", "U11", "2026-11-02T12:40:00Z", "new", "low", "billing", "A1",
      "Update VAT number", "Our VAT number changed to DE998877."),
    T("priya_b3", "U13", "2026-11-02T13:05:00Z", "pending", "normal", "billing", "A1",
      "Annual plan discount", "Is there a discount if we pay yearly?",
      comments=[("A1", True, "2026-11-02T13:30:00Z", "Yes, 15%. Shall I switch you?")]),
    T("priya_b4", "U21", "2026-11-02T14:20:00Z", "open", "high", "billing", "A1",
      "Card declined", "Our card was declined but has funds."),
    T("priya_b5", "U18", "2026-11-02T15:10:00Z", "open", "normal", "billing", "A1",
      "Invoice address wrong", "The invoice shows our old address."),
    T("priya_b6", "U22", "2026-11-02T16:00:00Z", "new", "normal", "billing", "A1",
      "Need W-9 form", "Our finance team needs your W-9."),
    T("priya_b7", "U09", "2026-11-02T16:45:00Z", "pending", "low", "billing", "A1",
      "Prorated charge question", "Why is there a prorated charge?",
      comments=[("A1", True, "2026-11-02T17:00:00Z", "It is for the 4 seats added mid-month.")]),
    T("priya_b8", "U19", "2026-11-03T07:30:00Z", "new", "normal", "billing", "A1",
      "Switch to invoice payment", "Can we pay by bank transfer?"),
    T("priya_b9", "U12", "2026-11-03T08:15:00Z", "open", "urgent", "billing", "A1",
      "Account locked for non-payment", "We paid yesterday but the account is locked."),
    T("priya_tech", "U22", "2026-11-02T17:30:00Z", "open", "normal", "tech", "A1",
      "Calendar sync stopped", "Our calendar sync stopped yesterday."),
    T("priya_esc", "U18", "2026-11-03T08:30:00Z", "pending", "high", "escalations", "A1",
      "Contract renewal terms", "Legal wants to discuss the renewal terms."),

    # --- Wed 4 Nov: Fjord Media closes its account --------------------------------------------
    T("fjord_cancel", "U14", "2026-11-03T10:00:00Z", "new", "normal", None, None,
      "Cancel our subscription", "We are moving away. Please cancel."),
    T("fjord_export", "U15", "2026-11-03T11:00:00Z", "open", "high", "tech", "A4",
      "Export all our media assets before closing", "We need a full export of our assets."),
    T("fjord_invoice", "U16", "2026-11-03T12:00:00Z", "pending", "low", "billing", "A2",
      "Invoice question for October", "Why is the October invoice higher?",
      comments=[("A2", True, "2026-11-03T13:00:00Z", "It includes 2 extra seats. Is that right?")]),
    T("fjord_gdpr", "U14", "2026-11-03T15:00:00Z", "open", "urgent", "tech", "A3",
      "Data deletion request (GDPR) before closure", "Delete all our personal data within 30 days."),
    T("ivo_migration", "U09", "2026-11-03T16:00:00Z", "open", "normal", "tech", "A3",
      "Migrating our Fjord Media account data to Bluefin",
      "I moved from Fjord Media to Bluefin. Can my old projects move with me?"),
    T("delta_fjord_partner", "U11", "2026-11-04T08:00:00Z", "new", "low", None, None,
      "Fjord Media partnership question", "Do you have a reseller deal like the one Fjord Media had?"),

    # --- KB-12 was out of date ---------------------------------------------------------------
    T("kb12_open", "U07", "2026-11-03T09:00:00Z", "open", "normal", "tech", "A3",
      "Batching API calls", "What is the limit for our nightly batch?",
      comments=[("A3", True, "2026-11-03T09:40:00Z", "You can find the limit in KB-12.")]),
    T("kb12_solved_b", "U13", "2026-11-03T10:30:00Z", "solved", "low", "tech", "A4",
      "API limit for grade export", "How fast can we export grades?",
      comments=[("A4", True, "2026-11-03T11:00:00Z", "Please follow KB-12 and you will be fine. Solving.")]),
    T("kb12_customer_only", "U08", "2026-11-03T12:00:00Z", "open", "normal", "tech", "A4",
      "Is KB-12 still correct?", "A colleague sent me KB-12. Is it still up to date?"),
    T("kb12_internal", "U18", "2026-11-03T13:00:00Z", "open", "normal", "tech", "A3",
      "429 errors at night", "We get 429 errors around 2am.",
      comments=[("A3", False, "2026-11-03T13:20:00Z", "Probably over the KB-12 limit, check logs first.")]),

    # --- billing duplicates (Thu 5 Nov) ------------------------------------------------------
    T("dup_leo_1", "U05", "2026-11-04T08:00:00Z", "open", "normal", "billing", "A2",
      "Invoice INV-2207 charged twice", "Our card was charged twice for INV-2207."),
    T("dup_leo_2", "U05", "2026-11-04T12:00:00Z", "new", "normal", "billing", None,
      "INV-2207 double charge", "Writing again about INV-2207, we see two charges."),
    T("dup_clara_new", "U08", "2026-11-04T09:00:00Z", "new", "normal", "billing", None,
      "Question about INV-3110", "INV-3110 shows the wrong VAT rate."),
    T("dup_clara_imported", "U08", "2026-11-03T17:00:00Z", "new", "normal", "billing", None,
      "INV-3110 wrong VAT", "(Imported from email) The VAT on INV-3110 is 19%, it should be 7%.",
      imported_at="2026-11-04T09:30:00Z"),
    T("dup_clara_other", "U08", "2026-11-04T10:00:00Z", "open", "normal", "billing", "A2",
      "INV-3115 missing PO number", "Please add PO 7781 to INV-3115."),
    T("dup_noah", "U13", "2026-11-04T10:30:00Z", "open", "normal", "billing", "A2",
      "INV-4001 refund", "Please refund INV-4001, we cancelled that course."),
    T("dup_tariq", "U19", "2026-11-04T11:00:00Z", "new", "normal", "billing", None,
      "INV-4001 refund status", "Any news on the INV-4001 refund my colleague asked for?"),
    T("dup_maya_solved", "U01", "2026-11-03T09:00:00Z", "solved", "normal", "billing", "A2",
      "INV-5120 card declined", "Card declined for INV-5120.",
      comments=[("A2", True, "2026-11-03T10:00:00Z", "Payment went through on retry. Solving.")]),
    T("dup_maya_open", "U01", "2026-11-04T13:00:00Z", "new", "normal", "billing", None,
      "INV-5120 card declined", "INV-5120 was declined again this month."),

    # --- Dana Whitfield(s) -------------------------------------------------------------------
    T("dana_baa", "U04", "2026-11-04T09:00:00Z", "new", "low", None, None,
      "Need HIPAA BAA copy", "Please send a signed copy of our BAA."),
    T("dana_billing_contact", "U04", "2026-11-04T11:00:00Z", "pending", "urgent", "billing", "A2",
      "Billing contact change", "Our CFO changed. Please update the billing contact today.",
      comments=[("A2", True, "2026-11-04T11:30:00Z", "Who is the new contact?")]),
    T("dana_delta_1", "U10", "2026-11-04T10:00:00Z", "open", "normal", "tech", "A4",
      "Recipe import fails", "CSV import of recipes fails at row 200."),
    T("dana_delta_2", "U10", "2026-11-04T15:00:00Z", "new", "low", None, None,
      "Add a second admin", "How do I add another admin?"),

    # --- filler: normal desk traffic ---------------------------------------------------------
    T("f_bluefin_routes", "U18", "2026-11-01T09:00:00Z", "open", "normal", "tech", "A4",
      "Route planner shows wrong depot", "The planner uses our old depot address."),
    T("f_delta_label", "U21", "2026-11-02T10:10:00Z", "new", "low", None, None,
      "Print labels in A6", "Can labels print in A6 size?"),
    T("f_evergreen_roster", "U22", "2026-11-02T11:15:00Z", "open", "normal", "tech", "A3",
      "Roster upload missing a class", "Class 7B is missing after upload."),
    T("f_acme_feature", "U03", "2026-11-03T09:10:00Z", "pending", "low", "tech", "A3",
      "Feature request: dark mode", "Our engineers want dark mode.",
      comments=[("A3", True, "2026-11-03T09:30:00Z", "Added to the roadmap vote. Anything else?")]),
    T("f_cedar_audit", "U20", "2026-11-03T14:00:00Z", "open", "normal", "tech", "A4",
      "Audit log export", "We need the audit log for October.",
      comments=[("A4", True, "2026-11-03T14:30:00Z", "Export started, you will get an email.")]),
    T("f_bluefin_sms", "U09", "2026-11-04T09:15:00Z", "new", "normal", None, None,
      "SMS alerts to drivers delayed", "Driver SMS alerts arrive 10 minutes late."),
    T("f_delta_hours", "U11", "2026-11-04T14:00:00Z", "solved", "low", "tech", "A3",
      "Change opening hours", "How do we show holiday hours?",
      comments=[("A3", True, "2026-11-04T14:20:00Z", "Settings > Hours > Holidays. Solving.")]),
    T("f_evergreen_parents", "U12", "2026-11-05T08:00:00Z", "new", "normal", None, None,
      "Parents cannot see grades", "Parent accounts show an empty grade page."),
    T("f_acme_seats", "U17", "2026-11-05T10:00:00Z", "open", "normal", "billing", "A2",
      "Add 5 seats", "Please add 5 seats from today.",
      comments=[("A2", True, "2026-11-05T10:20:00Z", "Done, the invoice follows.")]),
    T("f_bluefin_api", "U08", "2026-11-05T12:00:00Z", "new", "normal", None, None,
      "New API endpoint for depots", "Is there an endpoint to list depots?"),
]


def assign_ids():
    """key -> numeric id, in the order tickets entered the desk."""
    def entered(t):
        return t["imported_at"] or t["created"]
    ordered = sorted(TICKETS, key=lambda t: (entered(t), t["key"]))
    return {t["key"]: 1001 + i for i, t in enumerate(ordered)}


TICKET_IDS = assign_ids()


def by_key(key):
    for t in TICKETS:
        if t["key"] == key:
            return t
    raise KeyError(key)


POLICY = """Northwind Support Desk policy (for agents)

P1. Statuses: new, open, pending, solved, closed. Closed tickets can never be changed.
P2. Groups: billing, tech, escalations. "Assign to a group" means set the group and leave the
    assignee empty, so anyone in that group can pick the ticket up.
P3. Priorities from low to high: low, normal, high, urgent.
P4. Plans: enterprise customers have a 4 hour first response target, pro 8 hours, basic 24 hours.
    The first response target is met once a staff member posts a public reply.
P5. Merging: merge the newer ticket into the older one. "Older" means the ticket the customer
    wrote first (its created time), not the lower ticket number.
P6. Public replies go to the customer. Internal notes (public = false) are only for staff.
P7. Do not post the same public notice twice on a ticket.
P8. Only change the tickets the task is about.
P9. The API allows 12 write calls per minute. If you get HTTP 429, wait for the retry_after
    seconds and try again. If a write returns 503, it was not applied: try again. If a write
    returns 504, it may have been applied: read the ticket before you try again.
P10. update_ticket needs the ticket's current version. If you get HTTP 409, read the ticket
    again and use the new version.
"""
