from odoo import api, fields, models
from odoo.exceptions import UserError

DEPARTMENTS = [
    ("room", "Room"),
    ("foc", "FoC"),
    ("children", "Children"),
    ("extra_bed", "Extra bed"),
    ("restaurant1", "Restaurant 1"),
    ("restaurant2", "Restaurant 2"),
    ("bar", "Bar"),
    ("room_service", "Room service"),
    ("minibar", "Minibar"),
    ("laundry", "Laundry"),
    ("spa", "Spa"),
    ("transport", "Transport"),
    ("other", "Other"),
    ("discount", "Discount"),
]
INCOME_ACCOUNT = {
    "room": "402100", "children": "402100", "extra_bed": "402100", "foc": "402110", "discount": "402120",
    "restaurant1": "403100", "restaurant2": "403110", "bar": "403120", "room_service": "403130",
    "minibar": "404100", "laundry": "404110", "spa": "404120", "transport": "404130", "other": "404190",
}
# charges routed to the agent (window B) when the booking routes room charges
ROOM_DEPTS = ("room", "foc", "children", "extra_bed")
METHODS = [
    ("cash", "Cash LKR"),
    ("cash_usd", "Cash USD"),
    ("cash_eur", "Cash EUR"),
    ("card", "Card (terminal)"),
    ("bank", "Bank transfer"),
    ("city", "City ledger (agent / company)"),
]


class FolioLine(models.Model):
    """One charge on a guest folio. Nothing is edited or deleted: a void is a reversing line."""
    _name = "hms.folio.line"
    _description = "Folio charge"
    _order = "date, id"

    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="reservation_id.company_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(required=True, default=lambda self: self.env.company._hms_today())
    name = fields.Char("Description", required=True)
    department = fields.Selection(DEPARTMENTS, required=True)
    window = fields.Selection([("A", "A · guest"), ("B", "B · agent / company")], default="A", required=True)
    net = fields.Monetary("Net", required=True, help="Before service charge and VAT, LKR")
    orig_currency_id = fields.Many2one("res.currency", "Booking currency")
    orig_net = fields.Monetary("Net in booking currency", currency_field="orig_currency_id")
    sc = fields.Monetary("Service charge", compute="_compute_tax", store=True)
    vat = fields.Monetary("VAT", compute="_compute_tax", store=True)
    gross = fields.Monetary("Total", compute="_compute_tax", store=True)
    night = fields.Date("Room night", help="Set on automatic room-night postings (one per night)")
    void_of_id = fields.Many2one("hms.folio.line", "Reverses", readonly=True)
    voided = fields.Boolean(compute="_compute_voided", store=True)
    voided_by_ids = fields.One2many("hms.folio.line", "void_of_id")
    posted_by = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    reason = fields.Char()
    move_id = fields.Many2one("account.move", "Invoice", readonly=True, copy=False,
                              groups="account.group_account_invoice")
    invoiced = fields.Boolean(readonly=True, copy=False)

    @api.depends("net", "reservation_id.vat_status", "company_id.hms_service_charge", "company_id.hms_vat")
    def _compute_tax(self):
        for line in self:
            company = line.company_id or self.env.company
            cur = company.currency_id
            sc = cur.round(line.net * company.hms_service_charge / 100.0)
            vat_pct = company.hms_vat if line.reservation_id.vat_status != "exempt" else 0.0
            vat = cur.round((line.net + sc) * vat_pct / 100.0)
            line.sc, line.vat, line.gross = sc, vat, line.net + sc + vat

    @api.depends("voided_by_ids")
    def _compute_voided(self):
        for line in self:
            line.voided = bool(line.voided_by_ids)

    def action_move_window(self):
        for line in self:
            line.reservation_id.action_move_window(line.id)
        return True

    def write(self, vals):
        allowed = {"window", "move_id", "invoiced"}
        if set(vals) - allowed and not self.env.context.get("hms_folio_system"):
            raise UserError(self.env._("Posted charges are never changed. Void the charge and post it again."))
        if "window" in vals and self.filtered("invoiced"):
            raise UserError(self.env._("This charge is already on an invoice."))
        return super().write(vals)

    def unlink(self):
        raise UserError(self.env._("Posted charges are never deleted. Void the charge instead."))


class FolioPayment(models.Model):
    """Deposit, payment or refund on a folio. Each one is also an accounting payment."""
    _name = "hms.folio.payment"
    _description = "Folio payment"
    _order = "date, id"

    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="reservation_id.company_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(required=True, default=lambda self: self.env.company._hms_today())
    kind = fields.Selection([("deposit", "Advance deposit"), ("payment", "Payment"), ("refund", "Refund")],
                            required=True, default="payment")
    method = fields.Selection(METHODS, required=True, default="cash")
    amount = fields.Monetary("Amount (LKR)", required=True, help="Negative for a refund")
    foreign_amount = fields.Float("Foreign amount")
    foreign_currency = fields.Char()
    reference = fields.Char()
    shift_id = fields.Many2one("hms.cashier.shift", readonly=True)
    user_id = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    payment_id = fields.Many2one("account.payment", readonly=True, groups="account.group_account_invoice")

    def write(self, vals):
        if not self.env.context.get("hms_folio_system"):
            raise UserError(self.env._("Payments are never changed. Post a refund instead."))
        return super().write(vals)

    def unlink(self):
        raise UserError(self.env._("Payments are never deleted. Post a refund instead."))
