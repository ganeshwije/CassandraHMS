from odoo import api, fields, models
from odoo.exceptions import UserError


class CashierShift(models.Model):
    """Each cashier works in a shift: open with a counted float, every payment is recorded
    against it, close with a blind count, and someone else checks it. Differences post to
    cash over / short."""
    _name = "hms.cashier.shift"
    _description = "Cashier shift"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char(readonly=True, default="New", copy=False)
    user_id = fields.Many2one("res.users", "Cashier", required=True, default=lambda self: self.env.user, readonly=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    opened_on = fields.Datetime(default=fields.Datetime.now, readonly=True)
    closed_on = fields.Datetime(readonly=True)
    float_amount = fields.Monetary("Float counted at opening", readonly=True)
    state = fields.Selection([("open", "Open"), ("closed", "Closed, waiting for check"), ("verified", "Checked")],
                             default="open", required=True, readonly=True, tracking=True)
    payment_ids = fields.One2many("hms.folio.payment", "shift_id", readonly=True)
    expected_cash = fields.Monetary(compute="_compute_expected", help="Float plus cash LKR taken")
    expected_usd = fields.Float(compute="_compute_expected")
    expected_eur = fields.Float(compute="_compute_expected")
    expected_card = fields.Monetary(compute="_compute_expected")
    expected_bank = fields.Monetary(compute="_compute_expected")
    counted_cash = fields.Monetary("Cash LKR counted (incl. float)", readonly=True)
    counted_usd = fields.Float("Cash USD counted", readonly=True)
    counted_eur = fields.Float("Cash EUR counted", readonly=True)
    counted_card = fields.Monetary("Card slips total", readonly=True)
    difference = fields.Monetary("Difference (LKR)", readonly=True,
                                 help="Counted minus expected; foreign cash at the payment rates")
    note = fields.Char(readonly=True)
    verified_by = fields.Many2one("res.users", readonly=True)
    move_id = fields.Many2one("account.move", "Over / short entry", readonly=True, groups="account.group_account_invoice")
    show_expected = fields.Boolean(compute="_compute_show_expected")

    @api.depends("payment_ids.amount", "float_amount")
    def _compute_expected(self):
        for shift in self:
            pays = shift.payment_ids
            by = lambda m: pays.filtered(lambda p: p.method == m)
            shift.expected_cash = shift.float_amount + sum(by("cash").mapped("amount"))
            shift.expected_usd = sum(by("cash_usd").mapped("foreign_amount"))
            shift.expected_eur = sum(by("cash_eur").mapped("foreign_amount"))
            shift.expected_card = sum(by("card").mapped("amount"))
            shift.expected_bank = sum(by("bank").mapped("amount"))

    def _compute_show_expected(self):
        # blind count: the cashier sees the expected amounts only after closing
        for shift in self:
            shift.show_expected = shift.state != "open" or shift.user_id != self.env.user

    @api.model
    def _hms_current(self, auto_open=True):
        shift = self.search([("user_id", "=", self.env.uid), ("state", "=", "open")], limit=1)
        if not shift and auto_open:
            shift = self.sudo().create({"user_id": self.env.uid})
            shift.message_post(body=self.env._("Opened automatically with no float at the first payment."))
        return shift

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals["name"] = self.env["ir.sequence"].next_by_code("hms.cashier.shift") or "New"
        return super().create(vals_list)

    @api.model
    def action_open_shift(self, float_amount=0.0):
        if self.search_count([("user_id", "=", self.env.uid), ("state", "=", "open")]):
            raise UserError(self.env._("You already have an open shift."))
        return self.sudo().create({"user_id": self.env.uid, "float_amount": float_amount}).id

    def _rate(self, method):
        pays = self.payment_ids.filtered(lambda p: p.method == method and p.foreign_amount)
        return sum(pays.mapped("amount")) / sum(pays.mapped("foreign_amount")) if pays else 0.0

    def action_close(self, cash, usd, eur, card, note=False):
        self.ensure_one()
        if self.user_id != self.env.user:
            raise UserError(self.env._("Only the cashier who opened the shift closes it."))
        if self.state != "open":
            raise UserError(self.env._("This shift is already closed."))
        diff = ((cash - self.expected_cash) + (usd - self.expected_usd) * self._rate("cash_usd")
                + (eur - self.expected_eur) * self._rate("cash_eur") + (card - self.expected_card))
        diff = self.currency_id.round(diff)
        tolerance = self.company_id.hms_cash_tolerance
        if abs(diff) > tolerance and not (note or "").strip():
            raise UserError(self.env._("The difference is more than LKR %s: add a note.", tolerance))
        self.sudo().write({
            "counted_cash": cash, "counted_usd": usd, "counted_eur": eur, "counted_card": card,
            "difference": diff, "note": note, "state": "closed", "closed_on": fields.Datetime.now(),
        })
        return True

    def action_verify(self):
        for shift in self:
            if shift.state != "closed":
                raise UserError(self.env._("Only a closed shift can be checked."))
            if shift.user_id == self.env.user:
                raise UserError(self.env._("Someone who did not work the shift checks it."))
            if not self.env.user.has_group("cassandra_folio.group_hms_shift_verify"):
                raise UserError(self.env._("Your role cannot check cashier shifts."))
            move = shift._post_over_short() if abs(shift.difference) >= 0.01 else False
            shift.sudo().write({"state": "verified", "verified_by": self.env.uid, "move_id": move and move.id})
        return True

    def _post_over_short(self):
        company = self.company_id
        Reservation = self.env["hms.reservation"]
        cash_journal = Reservation._hms_journal("cash", company)
        over_short = Reservation._hms_account("662900", "Cash over and short", "expense", company)
        cash_account = cash_journal.default_account_id
        amount = self.difference
        move = self.env["account.move"].sudo().create({
            "journal_id": cash_journal.id,
            "date": company._hms_today(),
            "ref": self.env._("Cash %(k)s · shift %(s)s", k="over" if amount > 0 else "short", s=self.name),
            "line_ids": [
                fields.Command.create({"account_id": cash_account.id, "debit": max(amount, 0), "credit": max(-amount, 0),
                                       "name": self.name}),
                fields.Command.create({"account_id": over_short.id, "debit": max(-amount, 0), "credit": max(amount, 0),
                                       "name": self.name}),
            ],
        })
        move.action_post()
        return move
