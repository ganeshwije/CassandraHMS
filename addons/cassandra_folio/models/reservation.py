from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

from .folio import INCOME_ACCOUNT, ROOM_DEPTS

CASHIER = "cassandra_folio.group_hms_cashier"
SUPERVISOR = "cassandra_hotel.group_hms_fom"  # discounts and voids
JOURNALS = {
    # method: (code, name, type, default account code or False)
    "cash": ("CSH1", "Cash", "cash", False),
    "cash_usd": ("CSH1", "Cash", "cash", False),
    "cash_eur": ("CSH1", "Cash", "cash", False),
    "card": ("CARD", "Card terminal", "bank", "101400"),
    "bank": ("BNK1", "Bank", "bank", False),
}


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_cash_tolerance = fields.Monetary("Cash difference accepted without a note", default=500.0)


class HotelReservation(models.Model):
    _inherit = "hms.reservation"

    folio_line_ids = fields.One2many("hms.folio.line", "reservation_id", "Charges")
    folio_payment_ids = fields.One2many("hms.folio.payment", "reservation_id", "Payments")
    route_to_agent = fields.Boolean(
        "Room charges to the agent (window B)", tracking=True,
        help="Room nights, FoC, children and extra beds go to the agent's bill on the city ledger; "
             "the guest pays the rest (window A).")
    guest_partner_id = fields.Many2one("res.partner", "Guest (billing)", readonly=True, copy=False)
    preauth_amount = fields.Monetary("Card pre-authorisation", currency_field="company_currency_id", readonly=True)
    preauth_ref = fields.Char("Pre-auth card / approval", readonly=True)
    preauth_state = fields.Selection([("authorised", "Authorised"), ("captured", "Captured"), ("released", "Released")],
                                     readonly=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id")
    folio_net = fields.Monetary(compute="_compute_folio", currency_field="company_currency_id")
    folio_sc = fields.Monetary(compute="_compute_folio", currency_field="company_currency_id")
    folio_vat = fields.Monetary(compute="_compute_folio", currency_field="company_currency_id")
    folio_total = fields.Monetary("Charges total", compute="_compute_folio", currency_field="company_currency_id")
    folio_paid = fields.Monetary("Deposits and payments", compute="_compute_folio", currency_field="company_currency_id")
    folio_balance = fields.Monetary("Balance", compute="_compute_folio", currency_field="company_currency_id")
    window_a_total = fields.Monetary("Window A (guest)", compute="_compute_folio", currency_field="company_currency_id")
    window_b_total = fields.Monetary("Window B (agent)", compute="_compute_folio", currency_field="company_currency_id")
    invoice_ids = fields.Many2many("account.move", string="Invoices", readonly=True, copy=False,
                                   groups="account.group_account_invoice")
    invoice_names = fields.Char("Invoices issued", readonly=True, copy=False)

    @api.depends("folio_line_ids.gross", "folio_line_ids.window", "folio_payment_ids.amount")
    def _compute_folio(self):
        for res in self:
            lines = res.folio_line_ids
            res.folio_net = sum(lines.mapped("net"))
            res.folio_sc = sum(lines.mapped("sc"))
            res.folio_vat = sum(lines.mapped("vat"))
            res.folio_total = sum(lines.mapped("gross"))
            res.window_a_total = sum(lines.filtered(lambda l: l.window == "A").mapped("gross"))
            res.window_b_total = sum(lines.filtered(lambda l: l.window == "B").mapped("gross"))
            res.folio_paid = sum(res.folio_payment_ids.mapped("amount"))
            res.folio_balance = res.window_a_total - res.folio_paid

    # ------------------------------------------------------------ accounting helpers
    @api.model
    def _hms_account(self, code, name=None, account_type="income", company=None):
        company = company or self.env.company
        account = company._hms_account(code)
        if not account and name:
            account = self.env["account.account"].sudo().with_company(company).create(
                {"code": code, "name": name, "account_type": account_type})
        if not account:
            raise UserError(self.env._("Account %s is missing from the chart of accounts.", code))
        return account

    @api.model
    def _hms_journal(self, method, company=None):
        company = company or self.env.company
        code, name, jtype, account_code = JOURNALS[method]
        Journal = self.env["account.journal"].sudo().with_company(company)
        domain = [("company_id", "=", company.id), ("type", "=", jtype)]
        journal = Journal.search(domain + [("code", "=", code)], limit=1)
        if not journal and not account_code:
            journal = Journal.search(domain, limit=1)
        if not journal:
            vals = {"name": name, "code": code, "type": jtype, "company_id": company.id}
            if account_code:
                vals["default_account_id"] = self._hms_account(account_code, company=company).id
            journal = Journal.create(vals)
        return journal

    def _hms_guest_partner(self):
        self.ensure_one()
        if not self.guest_partner_id:
            reg = self.registration_ids[:1] if "registration_ids" in self._fields else False
            self.sudo().guest_partner_id = self.env["res.partner"].sudo().create({
                "name": (reg and reg.name) or self.guest_name,
                "country_id": self.country_id.id,
                "email": self.guest_email or False,
                "phone": self.guest_phone or False,
                "comment": self.env._("Guest of %s", self.name),
            })
        return self.guest_partner_id

    def _hms_taxes(self):
        company = self.company_id
        taxes = company.hms_sc_tax_id
        if self.vat_status != "exempt":
            taxes |= company.hms_vat_tax_id
        return taxes

    # ------------------------------------------------------------ posting
    def _hms_post(self, name, department, net, **extra):
        self.ensure_one()
        window = "B" if (self.route_to_agent and department in ROOM_DEPTS and self.partner_id) else "A"
        vals = {"reservation_id": self.id, "name": name, "department": department, "net": net, "window": window}
        vals.update(extra)
        return self.env["hms.folio.line"].sudo().with_context(hms_folio_system=True).create(vals)

    def _hms_night_charges(self, day):
        """What one night of the stay costs, in the booking currency: [(name, department, net)]."""
        self.ensure_one()
        out = []
        lines = self.line_ids.filtered(lambda l: l.date == day)
        for line in lines:
            label = " · ".join(filter(None, [line.category_id.code or line.category_id.name,
                                             line.meal_plan_id.code or line.meal_plan_id.name,
                                             dict(line._fields["occupancy"]._description_selection(self.env)).get(line.occupancy)]))
            out.append((self.env._("Room night %(d)s · %(n)s × %(l)s", d=day, n=line.rooms, l=label), "room", line.amount))
        if self.source == "ta" and self.partner_id:
            adults = sum(lines.mapped("adults"))
            foc = self.partner_id._hms_foc_count(adults)
            if foc:
                out.append((self.env._("FoC %(n)s guest(s) · %(d)s", n=foc, d=day), "foc", -foc * self._adult_share(day)))
        children = sum(self._child_night_price(child.age, day) for child in self.child_ids)
        if children:
            out.append((self.env._("Children · %s", day), "children", children))
        if self.extra_beds:
            rate = self._from_company_currency(self.company_id.hms_extra_bed_rate)
            out.append((self.env._("Extra bed × %(n)s · %(d)s", n=self.extra_beds, d=day), "extra_bed", self.extra_beds * rate))
        return out

    def _hms_post_nights(self, upto):
        """Post every night of the stay before ``upto`` that is not posted yet (night audit, check-out)."""
        for res in self.filtered(lambda r: r.state == "in_house"):
            posted = set(res.folio_line_ids.filtered(lambda l: l.night and not l.void_of_id).mapped("night"))
            day = res.arrival_date
            while day < min(upto, res.departure_date):
                if day not in posted:
                    for name, dept, orig in res._hms_night_charges(day):
                        if not orig:
                            continue
                        lkr = res.company_id.currency_id.round(orig * (res.fx_rate or 1.0))
                        res._hms_post(name, dept, lkr, night=day, orig_currency_id=res.currency_id.id, orig_net=orig,
                                      date=day)
                day += timedelta(days=1)
        return True

    def action_post_charge(self, department, name, net):
        self.ensure_one()
        if self.state != "in_house":
            raise UserError(self.env._("Charges are posted only to guests in house."))
        if department in ("discount", "foc") or net <= 0:
            raise UserError(self.env._("Enter a positive amount. Discounts have their own button."))
        if not self.env.user.has_group("cassandra_frontdesk.group_hms_receptionist") and not self.env.user.has_group(CASHIER):
            raise UserError(self.env._("Your role cannot post charges."))
        line = self._hms_post(name, department, net)
        self._hms_log(self.env._("Charge posted: %(n)s LKR %(a)s", n=name, a=net))
        return line

    def action_discount(self, net, reason):
        self.ensure_one()
        if not self.env.user.has_group(SUPERVISOR):
            raise UserError(self.env._("Discounts need the Front Office Manager or the GM."))
        if net <= 0 or not (reason or "").strip():
            raise UserError(self.env._("Give the discount amount and the reason."))
        line = self._hms_post(self.env._("Discount · %(r)s (approved by %(u)s)", r=reason, u=self.env.user.name),
                              "discount", -net, reason=reason)
        self._hms_log(self.env._("Discount LKR %(a)s: %(r)s", a=net, r=reason))
        return line

    def action_void_line(self, line_id, reason):
        self.ensure_one()
        if not self.env.user.has_group(SUPERVISOR):
            raise UserError(self.env._("Only the Front Office Manager or the GM voids posted charges."))
        line = self.folio_line_ids.filtered(lambda l: l.id == line_id)
        if not line or line.voided or line.void_of_id or line.invoiced:
            raise UserError(self.env._("This charge cannot be voided."))
        if not (reason or "").strip():
            raise UserError(self.env._("Give the reason for the void."))
        void = self._hms_post(self.env._("VOID: %s", line.name), line.department, -line.net, void_of_id=line.id,
                              window=line.window, reason=reason, night=line.night,
                              orig_currency_id=line.orig_currency_id.id, orig_net=-line.orig_net)
        self._hms_log(self.env._("Voided \"%(n)s\": %(r)s", n=line.name, r=reason))
        return void

    def action_move_window(self, line_id):
        self.ensure_one()
        line = self.folio_line_ids.filtered(lambda l: l.id == line_id)
        if line.window == "A" and not self.partner_id:
            raise UserError(self.env._("This booking has no agent or company to bill."))
        line.sudo().write({"window": "B" if line.window == "A" else "A"})
        return True

    # ------------------------------------------------------------ payments
    def action_take_payment(self, method, amount, kind="payment", foreign_amount=0.0, reference=False):
        """Money received (or refunded, negative amount) at the desk."""
        self.ensure_one()
        if not self.env.user.has_group(CASHIER):
            raise UserError(self.env._("Payments are taken by the Cashier."))
        if method == "city":
            raise UserError(self.env._("City ledger is chosen at check-out, not as a payment."))
        if not amount:
            raise UserError(self.env._("Enter an amount."))
        if kind == "refund":
            amount = -abs(amount)
        shift = self.env["hms.cashier.shift"]._hms_current()
        foreign = {"cash_usd": "USD", "cash_eur": "EUR"}.get(method)
        if foreign and not foreign_amount:
            raise UserError(self.env._("Enter the %s amount received.", foreign))
        pay = self.env["hms.folio.payment"].sudo().create({
            "reservation_id": self.id, "kind": kind, "method": method, "amount": amount,
            "foreign_amount": foreign_amount if foreign else 0.0, "foreign_currency": foreign or False,
            "reference": reference, "shift_id": shift.id, "user_id": self.env.uid,
        })
        pay.sudo().with_context(hms_folio_system=True).payment_id = self._hms_account_payment(pay)
        self._hms_log(self.env._("%(k)s LKR %(a)s by %(m)s", k=dict(pay._fields["kind"]._description_selection(self.env))[kind],
                                 a=amount, m=dict(pay._fields["method"]._description_selection(self.env))[method]))
        return pay

    def _hms_account_payment(self, pay):
        partner = self._hms_guest_partner()
        journal = self._hms_journal(pay.method, self.company_id)
        payment = self.env["account.payment"].sudo().create({
            "payment_type": "inbound" if pay.amount > 0 else "outbound",
            "partner_type": "customer",
            "partner_id": partner.id,
            "amount": abs(pay.amount),
            "journal_id": journal.id,
            "date": pay.date,
            "memo": f"{self.name} · {pay.reference or ''}".strip(" ·"),
            "company_id": self.company_id.id,
        })
        payment.action_post()
        return payment

    def action_preauth(self, amount, reference):
        self.ensure_one()
        if not self.env.user.has_group(CASHIER) and not self.env.user.has_group("cassandra_frontdesk.group_hms_receptionist"):
            raise UserError(self.env._("Your role cannot take a pre-authorisation."))
        if amount <= 0:
            raise UserError(self.env._("Enter the amount authorised."))
        self.sudo().write({"preauth_amount": amount, "preauth_ref": reference, "preauth_state": "authorised"})
        self._hms_log(self.env._("Card pre-authorisation LKR %(a)s (%(r)s)", a=amount, r=reference or ""))
        return True

    # ------------------------------------------------------------ check-in guarantee
    def _hms_has_guarantee(self):
        return self.preauth_state == "authorised" or sum(self.folio_payment_ids.mapped("amount")) > 0

    # ------------------------------------------------------------ check-out
    def _hms_checkout_problems(self):
        problems = super()._hms_checkout_problems()
        if not problems and abs(self.folio_balance) > 0.009:
            problems.append(self.env._("Settle the guest bill first (balance LKR %s).", self.folio_balance))
        return problems

    def _hms_invoice(self, lines, partner, window):
        """Customer invoice for one window. Window B goes in the booking currency when it is all room charges."""
        self.ensure_one()
        company = self.company_id
        currency = company.currency_id
        orig = lines.mapped("orig_currency_id")
        use_orig = window == "B" and len(orig) == 1 and orig != currency and all(lines.mapped("orig_currency_id"))
        if use_orig:
            currency = orig
        taxes = self._hms_taxes()
        invoice_lines = []
        for line in lines:
            account = self._hms_account(INCOME_ACCOUNT[line.department], company=company)
            invoice_lines.append(fields.Command.create({
                "name": line.name, "quantity": 1, "account_id": account.id,
                "price_unit": line.orig_net if use_orig else line.net,
                "tax_ids": [fields.Command.set(taxes.ids)],
            }))
        move = self.env["account.move"].sudo().with_company(company).create({
            "move_type": "out_invoice",
            "partner_id": partner.id,
            "currency_id": currency.id,
            "invoice_date": company._hms_today(),
            "date": company._hms_today(),
            "ref": " · ".join(filter(None, [self.name, self.tour_no, self.guest_name])),
            "invoice_origin": self.name,
            "invoice_user_id": self.env.uid,
            "invoice_line_ids": invoice_lines,
        })
        if use_orig and self.fx_rate:
            # keep the booking's rate, not the day's rate
            move.invoice_currency_rate = 1.0 / self.fx_rate
        move.action_post()
        lines.sudo().write({"move_id": move.id, "invoiced": True})
        return move

    def _hms_reconcile(self, move, payments):
        move, payments = move.sudo(), payments.sudo()
        lines = (move.line_ids | payments.move_id.line_ids).filtered(
            lambda l: l.account_id.account_type == "asset_receivable" and not l.reconciled)
        if lines:
            lines.reconcile()

    def hms_settle_and_check_out(self, method=False, invoice_to="guest"):
        """Check-out: post the last nights, settle window A, issue the invoices, then check out."""
        self.ensure_one()
        if not self._hms_can_settle():
            raise UserError(self.env._("%s is not in house.", self.name))
        self._hms_post_nights(self._hms_bill_until())
        lines_b = self.folio_line_ids.filtered(lambda l: l.window == "B" and not l.invoiced)
        if lines_b and not self.partner_id:
            raise UserError(self.env._("Window B needs an agent or company on the booking."))
        balance = self.folio_balance
        agent = self.partner_id
        if balance > 0.009:
            if method == "city":
                self._hms_check_credit(balance)
            elif method == "preauth":
                if self.preauth_state != "authorised":
                    raise UserError(self.env._("There is no open card pre-authorisation."))
                if balance > self.preauth_amount + 0.009:
                    raise UserError(self.env._("The pre-auth covers LKR %(p)s of %(b)s: take the rest another way.",
                                               p=self.preauth_amount, b=balance))
                self.action_take_payment("card", balance, reference=self.env._("Pre-auth capture %s", self.preauth_ref or ""))
                self.sudo().preauth_state = "captured"
            elif method:
                self.action_take_payment(method, balance)
            else:
                raise UserError(self.env._("Choose how the guest settles LKR %s.", balance))
        elif balance < -0.009:
            self.action_take_payment(method if method and method not in ("city", "preauth") else "cash", -balance, kind="refund")
        if lines_b:
            self._hms_check_credit(sum(lines_b.mapped("gross")))
        # window A
        lines_a = self.folio_line_ids.filtered(lambda l: l.window == "A" and not l.invoiced)
        city = method == "city" and balance > 0.009
        partner_a = agent if (invoice_to == "agent" or city) and agent else self._hms_guest_partner()
        invoices = self.env["account.move"]
        if lines_a:
            inv_a = self._hms_invoice(lines_a, partner_a, "A")
            invoices |= inv_a
            if not city:
                self._hms_reconcile(inv_a, self.sudo().folio_payment_ids.payment_id)
        if lines_b:
            invoices |= self._hms_invoice(lines_b, agent, "B")
        if self.preauth_state == "authorised":
            self.sudo().preauth_state = "released"
        self.sudo().write({"invoice_ids": [fields.Command.link(i.id) for i in invoices],
                           "invoice_names": ", ".join(filter(None, (self.sudo().invoice_names or "").split(", ") + invoices.mapped("name")))})
        self._hms_after_settle()
        return invoices

    def _hms_can_settle(self):
        """Hook: which bookings can be settled (the night audit adds no-shows)."""
        return self.state == "in_house"

    def _hms_after_settle(self):
        """Hook: what happens once the bill is settled and invoiced."""
        self.with_context(hms_settled=True).action_check_out()

    def _hms_bill_until(self):
        """Nights to charge at check-out: up to today, at least the first night, never past departure."""
        today = self.company_id._hms_today()
        return min(max(today, self.arrival_date + timedelta(days=1)), self.departure_date)

    def _hms_check_credit(self, amount):
        agent = self.partner_id.sudo()
        if not agent:
            raise UserError(self.env._("City ledger needs an agent or company on the booking."))
        limit = agent.credit_limit
        if limit and agent.credit + amount > limit and not self.env.user.has_group("cassandra_hotel.group_hms_gm"):
            raise UserError(self.env._(
                "Over the credit limit: %(a)s owes LKR %(o)s of LKR %(l)s. The GM must override.",
                a=agent.name, o=agent.credit, l=limit))

    def action_check_out(self):
        if not self.env.context.get("hms_settled"):
            for res in self:
                if res.folio_line_ids or res.folio_payment_ids:
                    raise UserError(self.env._("Use Settle and check out: the folio has to be invoiced."))
        return super().action_check_out()

    def action_open_checkout_wizard(self):
        self.ensure_one()
        today = self.company_id._hms_today()
        self._hms_post_nights(self._hms_bill_until())
        return {
            "type": "ir.actions.act_window", "name": self.env._("Settle and check out"),
            "res_model": "hms.checkout.wizard", "view_mode": "form", "target": "new",
            "context": {"default_reservation_id": self.id},
        }

    def action_open_folio_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Folio action"),
            "res_model": "hms.folio.wizard", "view_mode": "form", "target": "new",
            "context": {"default_reservation_id": self.id, "default_action": self.env.context.get("folio_action", "charge")},
        }
