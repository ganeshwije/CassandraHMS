from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.folio import DEPARTMENTS, METHODS

CHARGE_DEPTS = [d for d in DEPARTMENTS if d[0] not in ("room", "foc", "children", "extra_bed", "discount")]


class FolioWizard(models.TransientModel):
    """One small form for the folio buttons: charge, discount, void, payment, deposit, refund, pre-auth."""
    _name = "hms.folio.wizard"
    _description = "Folio action"

    reservation_id = fields.Many2one("hms.reservation", required=True, readonly=True)
    action = fields.Selection([
        ("charge", "Post a charge"), ("discount", "Discount"), ("void", "Void a charge"),
        ("payment", "Take payment"), ("deposit", "Advance deposit"), ("refund", "Refund"),
        ("preauth", "Card pre-authorisation"),
    ], required=True, default="charge")
    department = fields.Selection(CHARGE_DEPTS, default="laundry")
    name = fields.Char("Description")
    amount = fields.Float("Amount (LKR)", help="Charges and discounts: net, before service charge and VAT")
    method = fields.Selection([m for m in METHODS if m[0] != "city"], default="cash")
    foreign_amount = fields.Float("Foreign cash received")
    reference = fields.Char("Reference / card approval")
    line_id = fields.Many2one("hms.folio.line", "Charge to void",
                              domain="[('reservation_id', '=', reservation_id), ('voided', '=', False), ('void_of_id', '=', False), ('invoiced', '=', False)]")
    reason = fields.Char()
    balance = fields.Monetary(related="reservation_id.folio_balance")
    currency_id = fields.Many2one(related="reservation_id.company_currency_id")

    def action_apply(self):
        self.ensure_one()
        res = self.reservation_id
        if self.action == "charge":
            res.action_post_charge(self.department, self.name or dict(CHARGE_DEPTS)[self.department], self.amount)
        elif self.action == "discount":
            res.action_discount(self.amount, self.reason)
        elif self.action == "void":
            if not self.line_id:
                raise UserError(self.env._("Choose the charge to void."))
            res.action_void_line(self.line_id.id, self.reason)
        elif self.action == "preauth":
            res.action_preauth(self.amount, self.reference)
        else:
            kind = {"payment": "payment", "deposit": "deposit", "refund": "refund"}[self.action]
            res.action_take_payment(self.method, self.amount, kind=kind, foreign_amount=self.foreign_amount,
                                    reference=self.reference)
        return {"type": "ir.actions.act_window_close"}


class CheckoutWizard(models.TransientModel):
    _name = "hms.checkout.wizard"
    _description = "Settle and check out"

    reservation_id = fields.Many2one("hms.reservation", required=True, readonly=True)
    currency_id = fields.Many2one(related="reservation_id.company_currency_id")
    window_a_total = fields.Monetary(related="reservation_id.window_a_total")
    window_b_total = fields.Monetary(related="reservation_id.window_b_total")
    folio_paid = fields.Monetary(related="reservation_id.folio_paid")
    folio_balance = fields.Monetary(related="reservation_id.folio_balance")
    has_agent = fields.Boolean(compute="_compute_has")
    has_preauth = fields.Boolean(compute="_compute_has")
    agent_name = fields.Char(compute="_compute_has")
    method = fields.Selection(
        [m for m in METHODS] + [("preauth", "Capture the card pre-authorisation")],
        "Settle the balance by", default="cash")
    invoice_to = fields.Selection([("guest", "Guest"), ("agent", "Agent / company (tax invoice)")],
                                  "Window A invoice to", default="guest", required=True)

    @api.depends("reservation_id")
    def _compute_has(self):
        for wiz in self:
            res = wiz.reservation_id
            wiz.has_agent = bool(res.partner_id)
            wiz.agent_name = res.partner_id.name or ""
            wiz.has_preauth = res.preauth_state == "authorised"

    def action_settle(self):
        self.ensure_one()
        if self.method == "city" and not self.has_agent:
            raise UserError(self.env._("City ledger needs an agent or company on the booking."))
        invoices = self.reservation_id.hms_settle_and_check_out(self.method, self.invoice_to)
        if not invoices:
            return {"type": "ir.actions.act_window_close"}
        return {
            "type": "ir.actions.act_window", "name": self.env._("Invoices"), "res_model": "account.move",
            "view_mode": "list,form", "domain": [("id", "in", invoices.ids)],
        }


class CheckinWizard(models.TransientModel):
    _inherit = "hms.checkin.wizard"

    @api.depends("reservation_id")
    def _compute_problems(self):
        super()._compute_problems()
        for wiz in self:
            if wiz.reservation_id and wiz.reservation_id._hms_has_guarantee():
                wiz.needs_guarantee = False


class ShiftCloseWizard(models.TransientModel):
    _name = "hms.shift.close.wizard"
    _description = "Open or close a cashier shift"

    shift_id = fields.Many2one("hms.cashier.shift")
    mode = fields.Selection([("open", "Open"), ("close", "Close")], default="close", required=True)
    float_amount = fields.Float("Float counted (LKR)")
    cash = fields.Float("Cash LKR counted (incl. float)")
    usd = fields.Float("Cash USD counted")
    eur = fields.Float("Cash EUR counted")
    card = fields.Float("Card slips total (LKR)")
    note = fields.Char()

    def action_apply(self):
        self.ensure_one()
        if self.mode == "open":
            self.env["hms.cashier.shift"].action_open_shift(self.float_amount)
        else:
            shift = self.shift_id or self.env["hms.cashier.shift"]._hms_current(auto_open=False)
            if not shift:
                raise UserError(self.env._("You have no open shift."))
            shift.action_close(self.cash, self.usd, self.eur, self.card, self.note)
        return {"type": "ir.actions.act_window_close"}
