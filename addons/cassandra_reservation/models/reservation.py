from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round

SOURCES = [
    ("ta", "Travel agent"),
    ("ota", "OTA"),
    ("fit", "FIT (direct)"),
    ("corporate", "Corporate"),
    ("walkin", "Walk-in"),
]
APPROVAL_STATES = [("pending", "Pending"), ("approved", "Approved"), ("returned", "Returned")]

# Changing any of these after the booking was sent for approval is an amendment:
# the version goes up and both approvals start again (owner's rule, 2026-12-07).
AMENDABLE_FIELDS = {
    "source",
    "partner_id",
    "tour_no",
    "guest_name",
    "country_id",
    "arrival_date",
    "departure_date",
    "currency_id",
    "fx_rate",
    "rate_entry",
    "line_ids",
    "child_ids",
    "extra_beds",
    "room_ids",
    "credit_terms",
    "vat_status",
    "document_ids",
}


# Set only by the approval workflow, never typed or written directly.
WORKFLOW_FIELDS = {
    "state", "version", "version_user_id", "fom_state", "fom_user_id", "fom_date", "fom_auto",
    "acc_state", "acc_user_id", "acc_date", "return_reason",
}


class HotelReservation(models.Model):
    _name = "hms.reservation"
    _description = "Reservation"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "arrival_date desc, id desc"

    name = fields.Char("Reservation", readonly=True, copy=False, default="New", index=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("tentative", "Tentative"),
            ("confirmed", "Confirmed"),
            ("cancelled", "Cancelled"),
        ],
        default="draft",
        required=True,
        tracking=True,
        copy=False,
        help="Tentative: waiting for approvals. Confirmed: both approvals given.",
    )

    # ---------------------------------------------------------------- booking
    source = fields.Selection(SOURCES, required=True, tracking=True)
    partner_id = fields.Many2one(
        "res.partner",
        "Agent / company",
        tracking=True,
        index=True,
        domain="[('hms_partner_type', '=', source)]",
    )
    tour_no = fields.Char(
        "Tour No",
        tracking=True,
        copy=False,
        help="Agent tour number or OTA booking reference. Unique across live bookings.",
    )
    guest_name = fields.Char("Guest / group name", required=True, tracking=True)
    country_id = fields.Many2one("res.country", "Country", required=True, tracking=True)
    guest_email = fields.Char("E-mail")
    guest_phone = fields.Char("Phone")
    arrival_date = fields.Date("Arrival", required=True, tracking=True)
    departure_date = fields.Date("Departure", required=True, tracking=True)
    nights = fields.Integer(compute="_compute_nights", store=True)
    note = fields.Text("Notes")

    # ---------------------------------------------------------------- money
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company currency")
    currency_id = fields.Many2one(
        "res.currency",
        required=True,
        tracking=True,
        domain=[("name", "in", ["LKR", "USD", "EUR"])],
        default=lambda self: self.env.company.currency_id,
    )
    fx_rate = fields.Float(
        "Exchange rate",
        digits=(12, 4),
        tracking=True,
        help="LKR for 1 unit of the booking currency, recorded when the booking is made. "
        "The booking keeps its original currency.",
    )
    rate_entry = fields.Selection(
        [("gross", "Gross (incl. service charge and VAT)"), ("net", "Net")],
        "Rates typed as",
        default="gross",
        required=True,
        help="Gross: type the price the guest sees; the system backs out 10% SC and 18% VAT.",
    )
    vat_status = fields.Selection(
        [("standard", "Standard VAT"), ("exempt", "VAT exempt"), ("svat", "SVAT")],
        "VAT status",
        default="standard",
        required=True,
        tracking=True,
    )
    credit_terms = fields.Selection(
        [("prepaid", "Prepaid"), ("on_departure", "Pay on departure"), ("credit", "Agent credit")],
        default="on_departure",
        required=True,
        tracking=True,
    )

    line_ids = fields.One2many("hms.reservation.line", "reservation_id", "Night by night", copy=True)
    child_ids = fields.One2many("hms.reservation.child", "reservation_id", "Children", copy=True)
    child_count = fields.Integer("Number of children", compute="_compute_pax", store=True)
    adult_count = fields.Integer("Adults (max per night)", compute="_compute_pax", store=True)
    room_count = fields.Integer("Rooms (max per night)", compute="_compute_pax", store=True)
    extra_beds = fields.Integer("Extra beds per night", default=0)

    amount_rooms = fields.Monetary("Rooms", compute="_compute_amounts", store=True)
    amount_foc = fields.Monetary(
        "FoC allowance", compute="_compute_amounts", store=True,
        help="Free guests under the agent's FoC rule (e.g. the 16th guest), valued at one adult's share.",
    )
    foc_guests = fields.Integer("FoC guests (most per night)", compute="_compute_amounts", store=True)
    amount_children = fields.Monetary("Children charge", compute="_compute_amounts", store=True)
    amount_extra_beds = fields.Monetary("Extra beds", compute="_compute_amounts", store=True)
    amount_net = fields.Monetary("Net", compute="_compute_amounts", store=True)
    amount_sc = fields.Monetary("Service charge", compute="_compute_amounts", store=True)
    amount_vat = fields.Monetary("VAT", compute="_compute_amounts", store=True)
    amount_total = fields.Monetary("Total", compute="_compute_amounts", store=True)
    amount_total_lkr = fields.Monetary(
        "Total (LKR)", compute="_compute_amounts", store=True, currency_field="company_currency_id"
    )

    # ------------------------------------------------------------- vouchers
    document_ids = fields.One2many("hms.reservation.document", "reservation_id", "Documents / vouchers")
    has_voucher = fields.Boolean(compute="_compute_has_voucher")
    no_voucher = fields.Boolean(
        "Send without a voucher", copy=False, tracking=True,
        help="Exception: the booking goes for approval without a voucher. Your name and reason are recorded.",
    )
    no_voucher_reason = fields.Char("Reason for no voucher", copy=False, tracking=True)
    no_voucher_user_id = fields.Many2one("res.users", "No-voucher exception by", readonly=True, copy=False)
    change_request_ids = fields.One2many("hms.change.request", "reservation_id", "Change requests")
    pending_request_count = fields.Integer(compute="_compute_pending_request_count")

    # ---------------------------------------------------------------- rooms
    room_ids = fields.Many2many("hms.room", string="Rooms allocated", tracking=True)
    do_not_move = fields.Boolean(
        "DO NOT MOVE",
        compute="_compute_do_not_move",
        store=True,
        help="OTA and FIT guests booked a specific room: moving them needs the Front Office Manager.",
    )

    # ------------------------------------------------------------- approvals
    version = fields.Integer(default=0, readonly=True, copy=False, tracking=True)
    version_user_id = fields.Many2one(
        "res.users", "Version made by", readonly=True, copy=False,
        help="Who sent this version for approval. They cannot approve it.",
    )
    fom_state = fields.Selection(APPROVAL_STATES, "1 · Front Office Manager", default="pending", readonly=True, copy=False, tracking=True)
    fom_user_id = fields.Many2one("res.users", "FOM approved by", readonly=True, copy=False)
    fom_date = fields.Datetime("FOM approved on", readonly=True, copy=False)
    fom_auto = fields.Boolean("FOM stage automatic", readonly=True, copy=False,
                              help="The booking was made or amended by the Front Office Manager or GM.")
    acc_state = fields.Selection(APPROVAL_STATES, "2 · Accountant", default="pending", readonly=True, copy=False, tracking=True)
    acc_user_id = fields.Many2one("res.users", "Accountant approved by", readonly=True, copy=False)
    acc_date = fields.Datetime("Accountant approved on", readonly=True, copy=False)
    return_reason = fields.Text("Returned for correction", readonly=True, copy=False)
    is_approved = fields.Boolean("Fully approved", compute="_compute_is_approved", store=True)
    amendment_ids = fields.One2many("hms.reservation.amendment", "reservation_id", "Amendments", readonly=True)
    amendment_reason = fields.Char(
        "Reason for change", copy=False,
        help="Fill in when you change a booking that was already sent for approval.",
    )

    _tour_no_unique = models.UniqueIndex(
        "(tour_no) WHERE tour_no IS NOT NULL AND state != 'cancelled'",
        "This Tour No is already used by another booking.",
    )

    # =============================================================== computes
    @api.depends("arrival_date", "departure_date")
    def _compute_nights(self):
        for res in self:
            if res.arrival_date and res.departure_date:
                res.nights = max(0, (res.departure_date - res.arrival_date).days)
            else:
                res.nights = 0

    @api.depends("line_ids.adults", "line_ids.rooms", "line_ids.date", "child_ids")
    def _compute_pax(self):
        for res in self:
            adults, rooms = {}, {}
            for line in res.line_ids:
                adults[line.date] = adults.get(line.date, 0) + line.adults
                rooms[line.date] = rooms.get(line.date, 0) + line.rooms
            res.adult_count = max(adults.values(), default=0)
            res.room_count = max(rooms.values(), default=0)
            res.child_count = len(res.child_ids)

    @api.depends("source", "room_ids")
    def _compute_do_not_move(self):
        for res in self:
            res.do_not_move = res.source in ("ota", "fit") and bool(res.room_ids)

    @api.depends("document_ids.doc_type")
    def _compute_has_voucher(self):
        for res in self:
            res.has_voucher = any(d.doc_type in ("original", "amended") for d in res.document_ids)

    @api.depends("change_request_ids.state")
    def _compute_pending_request_count(self):
        for res in self:
            res.pending_request_count = len(res.change_request_ids.filtered(lambda r: r.state == "pending"))

    @api.depends("fom_state", "acc_state")
    def _compute_is_approved(self):
        for res in self:
            res.is_approved = res.fom_state == "approved" and res.acc_state == "approved"

    def _adult_share(self, day):
        """Average price of one adult on one night (net, booking currency)."""
        lines = self.line_ids.filtered(lambda l: l.date == day)
        adults = sum(lines.mapped("adults"))
        return sum(lines.mapped("amount")) / adults if adults else 0.0

    def _child_night_price(self, age, day):
        company = self.company_id
        if age <= company.hms_child_free_age:
            return 0.0
        share = self._adult_share(day)
        if age <= company.hms_child_half_age:
            return share * company.hms_child_share_pct / 100.0
        return share

    @api.depends(
        "line_ids.amount", "line_ids.date", "line_ids.adults", "child_ids.age", "extra_beds",
        "currency_id", "fx_rate", "vat_status", "company_id.hms_service_charge", "company_id.hms_vat",
        "company_id.hms_child_free_age", "company_id.hms_child_half_age", "company_id.hms_child_share_pct",
        "company_id.hms_extra_bed_rate", "source", "partner_id.hms_foc_every", "partner_id.hms_foc_free",
        "partner_id.hms_foc_cap",
    )
    def _compute_amounts(self):
        for res in self:
            cur = res.currency_id or res.company_id.currency_id
            nights = sorted(set(res.line_ids.mapped("date")))
            rooms = sum(res.line_ids.mapped("amount"))
            foc_value, foc_max = 0.0, 0
            if res.source == "ta" and res.partner_id:
                for day in nights:
                    adults = sum(res.line_ids.filtered(lambda l, d=day: l.date == d).mapped("adults"))
                    foc = res.partner_id._hms_foc_count(adults)
                    foc_max = max(foc_max, foc)
                    foc_value += foc * res._adult_share(day)
            children = sum(res._child_night_price(child.age, day) for child in res.child_ids for day in nights)
            bed_rate = res._from_company_currency(res.company_id.hms_extra_bed_rate)
            beds = res.extra_beds * len(nights) * bed_rate
            net = cur.round(rooms - foc_value + children + beds)
            sc = cur.round(net * res.company_id.hms_service_charge / 100.0)
            vat_pct = res.company_id.hms_vat if res.vat_status == "standard" else 0.0
            vat = cur.round((net + sc) * vat_pct / 100.0)
            res.amount_rooms = cur.round(rooms)
            res.amount_foc = -cur.round(foc_value)
            res.foc_guests = foc_max
            res.amount_children = cur.round(children)
            res.amount_extra_beds = cur.round(beds)
            res.amount_net = net
            res.amount_sc = sc
            res.amount_vat = vat
            res.amount_total = net + sc + vat
            res.amount_total_lkr = res.company_id.currency_id.round((net + sc + vat) * (res.fx_rate or 1.0))

    # ============================================================== helpers
    def _gross_factor(self):
        company = self.company_id or self.env.company
        vat = company.hms_vat if self.vat_status != "exempt" else 0.0
        return (1 + company.hms_service_charge / 100.0) * (1 + vat / 100.0)

    def _from_company_currency(self, amount):
        """Convert a company-currency (LKR) amount into the booking currency at the booking rate."""
        self.ensure_one()
        if not self.currency_id or self.currency_id == self.company_id.currency_id:
            return amount
        return amount / (self.fx_rate or 1.0)

    def _current_fx(self, currency):
        company_currency = self.env.company.currency_id
        if not currency or currency == company_currency:
            return 1.0
        return currency._convert(1.0, company_currency, self.env.company, fields.Date.context_today(self), round=False)

    def _night_dates(self):
        self.ensure_one()
        if not self.arrival_date or not self.departure_date:
            return []
        return [self.arrival_date + timedelta(days=i) for i in range(self.nights)]

    @api.onchange("currency_id")
    def _onchange_currency_id(self):
        self.fx_rate = self._current_fx(self.currency_id)

    @api.onchange("source")
    def _onchange_source(self):
        # Switching to FIT or OTA clears agent rates and goes back to LKR (owner's note, 2026-12-09).
        if self.partner_id and self.partner_id.hms_partner_type != self.source:
            self.partner_id = False
        if self.source in ("fit", "ota"):
            self.currency_id = self.env.company.currency_id
            self.fx_rate = 1.0
            for line in self.line_ids:
                if line.category_id.is_open_category:
                    line.category_id = False

    def action_reload_rates(self):
        """Load contract / rack rates again (e.g. after a contract period was approved)."""
        for res in self:
            lines = res.line_ids.filtered(lambda l: not l.rate_input)
            before = {l.id: l._summary() for l in lines}
            lines._compute_rate()
            changes = [f"Changed: {before[l.id]} → {l._summary()}" for l in lines if before[l.id] != l._summary()]
            if res.state in ("tentative", "confirmed") and changes:
                res._bump(self.env._("Rates reloaded"), changes)
        return True

    def action_fill_nights(self):
        """Create one row per night, copying the first night's row(s)."""
        for res in self:
            dates = res._night_dates()
            if not dates:
                raise UserError(self.env._("Set the arrival and departure dates first."))
            template = res.line_ids.filtered(lambda l: l.date == dates[0]) or res.line_ids[:1]
            vals = []
            for day in dates:
                if res.line_ids.filtered(lambda l: l.date == day):
                    continue
                if template:
                    vals += [dict(t._copy_values(), date=day) for t in template]
                else:
                    vals.append({"date": day})
            if vals:
                res.line_ids = [fields.Command.create(v) for v in vals]
            # remove rows outside the stay
            outside = res.line_ids.filtered(lambda l: l.date not in dates)
            if outside:
                outside.unlink()
        return True

    # ============================================================ create/write
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("hms.reservation") or "New"
            if vals.get("tour_no") is not None:
                vals["tour_no"] = (vals["tour_no"] or "").strip() or False
            for key in WORKFLOW_FIELDS:
                vals.pop(key, None)
            if vals.get("no_voucher"):
                vals["no_voucher_user_id"] = self.env.uid
            if not vals.get("fx_rate"):
                currency = self.env["res.currency"].browse(vals.get("currency_id")) if vals.get("currency_id") else self.env.company.currency_id
                vals["fx_rate"] = self._current_fx(currency)
        return super().create(vals_list)

    def write(self, vals):
        if WORKFLOW_FIELDS & set(vals) and not self.env.context.get("hms_no_bump"):
            raise UserError(self.env._("Approvals and status change only through the buttons on the booking."))
        if "tour_no" in vals:
            vals["tour_no"] = (vals["tour_no"] or "").strip() or False
        if "no_voucher" in vals:
            vals["no_voucher_user_id"] = self.env.uid if vals["no_voucher"] else False
        if self.env.context.get("hms_no_bump") or not (set(vals) & AMENDABLE_FIELDS):
            return super().write(vals)
        to_bump = self.filtered(lambda r: r.state in ("tentative", "confirmed"))
        if not to_bump:
            return super().write(vals)
        reason = vals.pop("amendment_reason", False) or self.env.context.get("amendment_reason")
        before = {res.id: res._snapshot() for res in to_bump}
        result = super(HotelReservation, self.with_context(hms_no_bump=True)).write(vals)
        for res in to_bump:
            res._bump(reason, res._diff(before[res.id], res._snapshot()))
        return result

    def unlink(self):
        if self.filtered(lambda r: r.state != "draft"):
            raise UserError(self.env._("Only drafts can be deleted. Cancel the booking instead."))
        return super().unlink()

    # =========================================================== amendments
    def _snapshot(self):
        self.ensure_one()
        snap = {}
        for fname in sorted(AMENDABLE_FIELDS - {"line_ids", "child_ids", "room_ids", "document_ids"}):
            value = self[fname]
            field = self._fields[fname]
            if field.type == "many2one":
                value = value.display_name or ""
            elif field.type == "selection":
                value = dict(field._description_selection(self.env)).get(value, value or "")
            snap[fname] = value
        snap["room_ids"] = ", ".join(sorted(self.room_ids.mapped("name")))
        snap["child_ids"] = ", ".join(str(a) for a in sorted(self.child_ids.mapped("age")))
        snap["document_ids"] = ", ".join(
            d._summary() for d in self.document_ids.sorted("id") if d.doc_type == "amended"
        )
        snap["line_ids"] = {line.id: line._summary() for line in self.line_ids}
        return snap

    def _diff(self, old, new):
        changes = []
        for key in sorted(set(old) - {"line_ids"}):
            if old[key] != new[key]:
                label = self._fields[key].string
                changes.append(f"{label}: {old[key] or '—'} → {new[key] or '—'}")
        old_lines, new_lines = old["line_ids"], new["line_ids"]
        for lid in sorted(set(old_lines) | set(new_lines)):
            if lid not in new_lines:
                changes.append(f"Removed: {old_lines[lid]}")
            elif lid not in old_lines:
                changes.append(f"Added: {new_lines[lid]}")
            elif old_lines[lid] != new_lines[lid]:
                changes.append(f"Changed: {old_lines[lid]} → {new_lines[lid]}")
        return changes

    def _bump(self, reason, changes):
        """New version: both approvals start again."""
        self.ensure_one()
        if not changes:
            return
        reason = reason or self.amendment_reason
        user = self.env.user
        vals = self._fresh_approval_vals(user)
        vals.update({"version": self.version + 1, "state": "tentative", "amendment_reason": False})
        self.with_context(hms_no_bump=True).sudo().write(vals)
        self.env["hms.reservation.amendment"].sudo().create({
            "reservation_id": self.id,
            "version": self.version,
            "user_id": user.id,
            "reason": reason or self.env._("No reason given"),
            "changes": "\n".join(changes),
        })
        self._hms_log(
            body=self.env._(
                "Version %(v)s by %(u)s: both approvals start again.\nReason: %(r)s\n%(c)s",
                v=self.version, u=user.name, r=reason or "—", c="\n".join(changes),
            )
        )

    def _hms_log(self, body):
        """Chatter note in the name of the current user (approvers may have read-only access)."""
        for res in self:
            res.sudo().message_post(body=body, author_id=self.env.user.partner_id.id)

    def _fresh_approval_vals(self, user):
        fom_auto = user.has_group("cassandra_hotel.group_hms_fom")
        now = fields.Datetime.now()
        return {
            "version_user_id": user.id,
            "fom_state": "approved" if fom_auto else "pending",
            "fom_auto": fom_auto,
            "fom_user_id": user.id if fom_auto else False,
            "fom_date": now if fom_auto else False,
            "acc_state": "pending",
            "acc_user_id": False,
            "acc_date": False,
            "return_reason": False,
        }

    # ============================================================== checks
    @api.constrains("arrival_date", "departure_date")
    def _check_dates(self):
        for res in self:
            if res.departure_date <= res.arrival_date:
                raise ValidationError(self.env._("Departure must be after arrival."))

    @api.constrains("tour_no", "state")
    def _check_tour_no_unique(self):
        for res in self.filtered(lambda r: r.tour_no and r.state != "cancelled"):
            dup = self.search_count([
                ("id", "!=", res.id), ("tour_no", "=", res.tour_no), ("state", "!=", "cancelled"),
            ])
            if dup:
                raise ValidationError(self.env._("Tour No %s is already used by another booking.", res.tour_no))

    @api.constrains("partner_id", "source")
    def _check_partner_matches_source(self):
        for res in self.filtered("partner_id"):
            if res.partner_id.hms_partner_type and res.partner_id.hms_partner_type != res.source:
                raise ValidationError(self.env._(
                    "%(p)s is not listed as %(s)s.", p=res.partner_id.name,
                    s=dict(SOURCES)[res.source],
                ))

    @api.constrains("room_ids", "arrival_date", "departure_date", "state")
    def _check_room_clash(self):
        for res in self.filtered(lambda r: r.room_ids and r.state != "cancelled"):
            clash = self.search([
                ("id", "!=", res.id),
                ("state", "!=", "cancelled"),
                ("room_ids", "in", res.room_ids.ids),
                ("arrival_date", "<", res.departure_date),
                ("departure_date", ">", res.arrival_date),
            ], limit=1)
            if clash:
                rooms = ", ".join((clash.room_ids & res.room_ids).mapped("name"))
                raise ValidationError(self.env._(
                    "Room %(rooms)s is already allocated to %(other)s for these dates.",
                    rooms=rooms, other=clash.name,
                ))

    def _booking_problems(self):
        """What stops this booking from going for approval (shown to the user)."""
        self.ensure_one()
        problems = []
        if self.source != "walkin" and not self.partner_id:
            problems.append(self.env._("Choose the agent or company."))
        if self.source in ("ta", "ota") and not self.tour_no:
            problems.append(self.env._("Enter the Tour No / booking reference."))
        dates = self._night_dates()
        covered = set(self.line_ids.mapped("date"))
        missing = [d for d in dates if d not in covered]
        if missing:
            problems.append(self.env._("No rows for: %s", ", ".join(d.strftime("%d %b") for d in missing)))
        outside = self.line_ids.filtered(lambda l: l.date not in dates)
        if outside:
            problems.append(self.env._("Rows outside the stay: %s", ", ".join(outside.mapped(lambda l: l.date.strftime("%d %b")))))
        for line in self.line_ids:
            if not line.category_id:
                problems.append(self.env._("%s: choose a room category.", line.date.strftime("%d %b")))
            elif line.category_id.is_open_category and self.source != "ta":
                problems.append(self.env._("Open Category is only for travel agent bookings."))
            if line.rate <= 0:
                problems.append(self.env._("%(d)s: no rate (%(s)s).", d=line.date.strftime("%d %b"), s=line.rate_source or "—"))
            if line.category_id and not line.category_id.is_open_category and line.occupancy_adults > line.category_id.max_pax:
                problems.append(self.env._("%(d)s: %(c)s takes at most %(n)s guests per room.", d=line.date.strftime("%d %b"), c=line.category_id.name, n=line.category_id.max_pax))
        if self.source in ("ota", "fit"):
            if len(self.room_ids) < self.room_count:
                problems.append(self.env._("OTA and FIT bookings need their rooms allocated at booking (%s needed).", self.room_count))
            cats = self.line_ids.mapped("category_id")
            wrong = self.room_ids.filtered(lambda r: r.category_id not in cats)
            if wrong:
                problems.append(self.env._("Room(s) %s do not match the booked categories.", ", ".join(wrong.mapped("name"))))
        if self.source in ("ta", "ota", "fit") and not self.has_voucher:
            if not self.no_voucher:
                problems.append(self.env._(
                    "Attach the booking voucher, or tick 'Send without a voucher' and give the reason."))
            elif not (self.no_voucher_reason or "").strip():
                problems.append(self.env._("Give the reason for sending without a voucher."))
        if self.currency_id != self.company_id.currency_id and not self.fx_rate:
            problems.append(self.env._("Record the exchange rate."))
        return problems

    # ============================================================ workflow
    def action_submit(self):
        for res in self:
            if res.state != "draft":
                continue
            problems = res._booking_problems()
            if problems:
                raise UserError(self.env._("Cannot send %s for approval:\n• ", res.name) + "\n• ".join(problems))
            vals = res._fresh_approval_vals(self.env.user)
            vals.update({"state": "tentative", "version": 1})
            res.with_context(hms_no_bump=True).write(vals)
            res._hms_log(body=self.env._(
                "Sent for approval (version 1).%s",
                self.env._(" Front Office stage approved automatically.") if vals["fom_auto"] else "",
            ))
        return True

    def _check_approver(self, stage):
        group = {"fom": "cassandra_hotel.group_hms_fom", "acc": "cassandra_hotel.group_hms_accountant"}[stage]
        role = {"fom": self.env._("Front Office Manager"), "acc": self.env._("Accountant")}[stage]
        user = self.env.user
        if not user.has_group(group):
            raise UserError(self.env._("Only the %s gives this approval.", role))
        for res in self:
            if res.state != "tentative":
                raise UserError(self.env._("%s is not waiting for approval.", res.name))
            if res.version_user_id == user:
                raise UserError(self.env._(
                    "You made version %(v)s of %(r)s, so someone else must approve it.", v=res.version, r=res.name))
            if stage == "fom" and res.fom_state != "pending":
                raise UserError(self.env._("%s: the Front Office stage is not pending.", res.name))
            if stage == "acc":
                if res.fom_state != "approved":
                    raise UserError(self.env._("%s: the Front Office Manager approves first.", res.name))
                if res.acc_state != "pending":
                    raise UserError(self.env._("%s: the Accountant stage is not pending. Amend the booking first.", res.name))
                if res.fom_user_id == user:
                    raise UserError(self.env._("%s: the same person cannot give both approvals.", res.name))
            problems = res._booking_problems()
            if problems:
                raise UserError(self.env._("%s cannot be approved:\n• ", res.name) + "\n• ".join(problems))

    def action_approve_fom(self):
        self._check_approver("fom")
        for res in self:
            res.with_context(hms_no_bump=True).sudo().write(
                {"fom_state": "approved", "fom_user_id": self.env.user.id, "fom_date": fields.Datetime.now()}
            )
            res._hms_log(body=self.env._("Front Office Manager approved version %s.", res.version))
        return True

    def action_approve_acc(self):
        self._check_approver("acc")
        for res in self:
            res.with_context(hms_no_bump=True).sudo().write(
                {"acc_state": "approved", "acc_user_id": self.env.user.id, "acc_date": fields.Datetime.now(),
                 "state": "confirmed"}
            )
            res._hms_log(body=self.env._("Accountant approved version %s: booking confirmed.", res.version))
        return True

    def action_open_return_wizard(self):
        self._check_return_allowed()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Return for correction"),
            "res_model": "hms.reservation.return.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_reservation_ids": self.ids},
        }

    def _check_return_allowed(self):
        if not self.env.user.has_group("cassandra_hotel.group_hms_accountant"):
            raise UserError(self.env._("Only the Accountant returns bookings for correction."))
        for res in self:
            if res.state != "tentative" or res.fom_state != "approved" or res.acc_state != "pending":
                raise UserError(self.env._("%s is not waiting for the Accountant.", res.name))

    def action_return(self, reason):
        self._check_return_allowed()
        if not (reason or "").strip():
            raise UserError(self.env._("Say what needs correcting."))
        for res in self:
            res.with_context(hms_no_bump=True).sudo().write({"acc_state": "returned", "return_reason": reason})
            res._hms_log(body=self.env._("Returned for correction by %(u)s: %(r)s", u=self.env.user.name, r=reason))
        return True

    def action_cancel(self):
        self.with_context(hms_no_bump=True).write({"state": "cancelled"})
        return True

    def action_reset_draft(self):
        for res in self.filtered(lambda r: r.state == "cancelled"):
            res.with_context(hms_no_bump=True).write(
                {"state": "draft", "version": 0, "fom_state": "pending", "acc_state": "pending",
                 "fom_user_id": False, "acc_user_id": False, "fom_date": False, "acc_date": False,
                 "fom_auto": False, "version_user_id": False}
            )
        return True

    def _check_can_check_in(self):
        """Server-side gate used by check-in (Phase 2): both approvals are mandatory."""
        for res in self:
            if not res.is_approved or res.state != "confirmed":
                raise UserError(self.env._(
                    "%s cannot be checked in: it needs both the Front Office Manager and the Accountant approval.",
                    res.name,
                ))
        return True


class HotelReservationChild(models.Model):
    _name = "hms.reservation.child"
    _description = "Child on a reservation"
    _order = "age desc"

    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="cascade", index=True)
    age = fields.Integer("Age on arrival", required=True)
    price_band = fields.Char(compute="_compute_price_band")

    @api.depends("age", "reservation_id.company_id")
    def _compute_price_band(self):
        for child in self:
            company = child.reservation_id.company_id or self.env.company
            if child.age <= company.hms_child_free_age:
                child.price_band = self.env._("Free")
            elif child.age <= company.hms_child_half_age:
                child.price_band = self.env._("%s%% sharing", int(float_round(company.hms_child_share_pct, 0)))
            else:
                child.price_band = self.env._("Adult rate")

    @api.constrains("age")
    def _check_age(self):
        for child in self:
            if child.age < 0 or child.age > 17:
                raise ValidationError(self.env._("A child's age must be between 0 and 17."))

    def _hms_touch_parent(self, changes):
        res = self.reservation_id.filtered(lambda r: r.state in ("tentative", "confirmed"))
        if res and not self.env.context.get("hms_no_bump"):
            for r in res:
                r._bump(self.env.context.get("amendment_reason"), changes)

    @api.model_create_multi
    def create(self, vals_list):
        children = super().create(vals_list)
        children._hms_touch_parent([f"Child added, age {c.age}" for c in children])
        return children

    def write(self, vals):
        old = {c.id: c.age for c in self}
        result = super().write(vals)
        if "age" in vals:
            self._hms_touch_parent([f"Child age {old[c.id]} → {c.age}" for c in self if old[c.id] != c.age])
        return result

    def unlink(self):
        parents = self.reservation_id
        changes = [f"Child removed, age {c.age}" for c in self]
        result = super().unlink()
        live = parents.filtered(lambda r: r.state in ("tentative", "confirmed"))
        if live and not self.env.context.get("hms_no_bump"):
            for r in live:
                r._bump(self.env.context.get("amendment_reason"), changes)
        return result
