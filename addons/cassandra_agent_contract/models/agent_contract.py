from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

OCCUPANCY = [("sgl", "Single"), ("dbl", "Double"), ("tpl", "Triple")]
OCCUPANCY_ADULTS = {"sgl": 1, "dbl": 2, "tpl": 3}


class AgentContract(models.Model):
    """One rate period of a travel-agent contract.

    Rules (owner's requirements, prototype "Agent contracts"):
    * rates per room per night, by occupancy and meal plan, per agent, category and date period;
    * periods of the same agent and category cannot overlap once approved;
    * a second person approves (maker-checker): the proposer can never approve;
    * approved periods are locked; a change means a new period.
    """

    _name = "hms.agent.contract"
    _description = "Travel agent contract rate period"
    _inherit = ["mail.thread"]
    _order = "partner_id, category_id, date_from"

    name = fields.Char("Reference", readonly=True, copy=False, default="New")
    partner_id = fields.Many2one(
        "res.partner",
        "Travel agent",
        required=True,
        tracking=True,
        domain=[("hms_partner_type", "=", "ta")],
    )
    category_id = fields.Many2one(
        "hms.room.category",
        required=True,
        tracking=True,
        default=lambda self: self.env["hms.room.category"]._get_open_category(),
        help="Open Category = one flat rate for any room type.",
    )
    date_from = fields.Date("From", required=True, tracking=True)
    date_to = fields.Date("To", required=True, tracking=True)
    currency_id = fields.Many2one(
        "res.currency",
        required=True,
        tracking=True,
        domain=[("name", "in", ["LKR", "USD", "EUR"])],
        default=lambda self: self.env.ref("base.USD"),
    )
    rate_ids = fields.One2many("hms.agent.contract.rate", "contract_id", "Rates", copy=True)
    note = fields.Text("Conditions", help="e.g. minimum nights, child policy, release period")
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("submitted", "Waiting for approval"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
        ],
        default="draft",
        required=True,
        tracking=True,
        copy=False,
    )
    maker_id = fields.Many2one("res.users", "Proposed by", readonly=True, copy=False)
    approver_id = fields.Many2one("res.users", "Approved by", readonly=True, copy=False)
    approved_on = fields.Datetime(readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("hms.agent.contract") or "New"
            # every period starts as a draft; approval only through the workflow
            for key in ("state", "maker_id", "approver_id", "approved_on"):
                vals.pop(key, None)
        return super().create(vals_list)

    # ------------------------------------------------------------------ checks
    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for contract in self:
            if contract.date_to < contract.date_from:
                raise ValidationError(self.env._("The period ends before it starts."))

    def _overlapping(self):
        self.ensure_one()
        return self.search(
            [
                ("id", "!=", self.id),
                ("partner_id", "=", self.partner_id.id),
                ("category_id", "=", self.category_id.id),
                ("state", "=", "approved"),
                ("date_from", "<=", self.date_to),
                ("date_to", ">=", self.date_from),
            ],
            limit=1,
        )

    def _check_rates_editable(self):
        if self.filtered(lambda c: c.state in ("approved", "submitted")) and not self.env.context.get(
            "hms_contract_transition"
        ):
            raise UserError(self.env._("Rates can only change while the period is a draft."))

    def write(self, vals):
        workflow = {"state", "maker_id", "approver_id", "approved_on"}
        if workflow & set(vals) and not self.env.context.get("hms_contract_transition"):
            raise UserError(self.env._("Use the Send for approval / Approve buttons to change the status."))
        locked = self.filtered(lambda c: c.state in ("approved", "submitted"))
        allowed = {"note", "message_main_attachment_id"}
        if locked and set(vals) - allowed and not self.env.context.get("hms_contract_transition"):
            raise UserError(
                self.env._(
                    "Approved or submitted rate periods are locked. Reset to draft, or add a new period (%s).",
                    ", ".join(locked.mapped("name")),
                )
            )
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda c: c.state == "approved"):
            raise UserError(self.env._("Approved rate periods cannot be deleted."))
        return super().unlink()

    # ------------------------------------------------------------- workflow
    def action_submit(self):
        for contract in self:
            if contract.state not in ("draft", "rejected"):
                continue
            if not contract.rate_ids.filtered(lambda r: r.rate > 0):
                raise UserError(self.env._("Enter at least one rate before sending for approval."))
            overlap = contract._overlapping()
            if overlap:
                raise UserError(
                    self.env._("%(new)s overlaps approved period %(old)s.", new=contract.name, old=overlap.name)
                )
            contract.with_context(hms_contract_transition=True).write(
                {"state": "submitted", "maker_id": self.env.user.id}
            )
        return True

    def _check_checker(self):
        if not self.env.user.has_group("cassandra_hotel.group_hms_rate_manager"):
            raise UserError(self.env._("Only a rate checker can approve or reject rate periods."))
        for contract in self:
            if contract.state != "submitted":
                raise UserError(self.env._("%s is not waiting for approval.", contract.name))
            if contract.maker_id == self.env.user:
                raise UserError(
                    self.env._("You proposed %s, so someone else must approve it.", contract.name)
                )

    def action_approve(self):
        self._check_checker()
        for contract in self:
            overlap = contract._overlapping()
            if overlap:
                raise UserError(
                    self.env._("%(new)s overlaps approved period %(old)s.", new=contract.name, old=overlap.name)
                )
            contract.with_context(hms_contract_transition=True).write(
                {"state": "approved", "approver_id": self.env.user.id, "approved_on": fields.Datetime.now()}
            )
        return True

    def action_reject(self):
        self._check_checker()
        self.with_context(hms_contract_transition=True).write({"state": "rejected"})
        return True

    def action_reset_draft(self):
        self.filtered(lambda c: c.state in ("submitted", "rejected")).with_context(
            hms_contract_transition=True
        ).write({"state": "draft", "maker_id": False})
        return True

    # --------------------------------------------------------------- lookup
    @api.model
    def _find_rate(self, partner, day, category, occupancy, meal_plan):
        """Approved contract rate for one night.

        Looks for the exact category first, then the agent's Open Category period.
        Returns ``(contract, rate)``; ``rate`` is None when the contract has no
        price for that occupancy and meal plan, and both are empty when no
        approved period covers the night.
        """
        if not partner or not day:
            return self.browse(), None
        categories = [category] if category else []
        open_category = self.env["hms.room.category"]._get_open_category()
        if open_category and open_category not in categories:
            categories.append(open_category)
        for cat in categories:
            contract = self.search(
                [
                    ("partner_id", "=", partner.commercial_partner_id.id),
                    ("category_id", "=", cat.id),
                    ("state", "=", "approved"),
                    ("date_from", "<=", day),
                    ("date_to", ">=", day),
                ],
                limit=1,
            )
            if contract:
                line = contract.rate_ids.filtered(
                    lambda r: r.occupancy == occupancy and r.meal_plan_id == meal_plan and r.rate > 0
                )[:1]
                return contract, (line.rate if line else None)
        return self.browse(), None


class AgentContractRate(models.Model):
    _name = "hms.agent.contract.rate"
    _description = "Contract rate per occupancy and meal plan"
    _order = "contract_id, occupancy, meal_plan_id"

    contract_id = fields.Many2one("hms.agent.contract", required=True, ondelete="cascade", index=True)
    occupancy = fields.Selection(OCCUPANCY, required=True, default="dbl")
    meal_plan_id = fields.Many2one("hms.meal.plan", required=True, ondelete="restrict")
    rate = fields.Monetary("Rate per room per night", currency_field="currency_id")
    currency_id = fields.Many2one(related="contract_id.currency_id")

    _rate_uniq = models.Constraint(
        "unique(contract_id, occupancy, meal_plan_id)",
        "One rate per occupancy and meal plan in each period.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.contract_id._check_rates_editable()
        return records

    def write(self, vals):
        self.contract_id._check_rates_editable()
        return super().write(vals)

    def unlink(self):
        self.contract_id._check_rates_editable()
        return super().unlink()

