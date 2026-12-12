from odoo import api, fields, models
from odoo.exceptions import UserError

GM = "cassandra_hotel.group_hms_gm"
FBM = "cassandra_purchase.group_hms_fb_manager"
STATES = [
    ("draft", "Draft"),
    ("submitted", "Waiting for approval"),
    ("approved", "Approved"),
    ("rejected", "Rejected"),
    ("ordered", "Ordered"),
    ("cancelled", "Cancelled"),
]


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_pr_limit = fields.Monetary(
        "F&B Manager approval limit", default=50000.0,
        help="Requisitions and purchase orders up to this value (before tax) are approved by the F&B Manager; "
             "above it by the GM.")
    hms_po_tolerance = fields.Float(
        "PO may exceed its requisition by (%)", default=10.0,
        help="A purchase order made from an approved requisition and within this margin of its estimate is "
             "approved by that requisition. Above it, the PO needs its own approval.")


class PurchaseRequisition(models.Model):
    """A department asks for goods. Approved by value; the approver can amend it, with remarks."""
    _name = "hms.purchase.requisition"
    _description = "Purchase requisition"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char("Requisition", readonly=True, copy=False, default="New")
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    cost_centre_id = fields.Many2one(
        "account.analytic.account", "Department", required=True, tracking=True,
        domain="[('plan_id', '=', cost_centre_plan_id)]")
    cost_centre_plan_id = fields.Many2one(related="company_id.hms_cost_centre_plan_id")
    requested_by = fields.Many2one("res.users", default=lambda self: self.env.user, required=True, readonly=True)
    date = fields.Date(default=fields.Date.context_today, required=True)
    needed_by = fields.Date("Needed by")
    note = fields.Text("Why it is needed")
    state = fields.Selection(STATES, default="draft", required=True, readonly=True, tracking=True, copy=False)
    line_ids = fields.One2many("hms.purchase.requisition.line", "requisition_id", "Items", copy=True)
    amount = fields.Monetary("Estimated value", compute="_compute_amount", store=True)
    approver_role = fields.Char("Approval needed from", compute="_compute_approver_role")
    approved_by = fields.Many2one("res.users", readonly=True, copy=False, tracking=True)
    approved_on = fields.Datetime(readonly=True, copy=False)
    decision_remarks = fields.Text("Approver's remarks", readonly=True, copy=False)
    submitted_lines = fields.Text(readonly=True, copy=False, help="The lines as the requester sent them")
    history_ids = fields.One2many("hms.purchase.requisition.history", "requisition_id", "History", readonly=True)
    purchase_ids = fields.One2many("purchase.order", "hms_requisition_id", "Purchase orders", readonly=True)
    purchase_count = fields.Integer(compute="_compute_purchase_count")
    can_decide = fields.Boolean(compute="_compute_can_decide")
    amended = fields.Boolean("Amended by the approver", compute="_compute_amended")

    @api.depends("line_ids.subtotal")
    def _compute_amount(self):
        for pr in self:
            pr.amount = sum(pr.line_ids.mapped("subtotal"))

    @api.depends("amount", "company_id.hms_pr_limit")
    def _compute_approver_role(self):
        for pr in self:
            pr.approver_role = (self.env._("F&B Manager") if pr.amount <= pr.company_id.hms_pr_limit
                                else self.env._("General Manager"))

    def _compute_purchase_count(self):
        for pr in self:
            pr.purchase_count = len(pr.purchase_ids)

    @api.depends("state", "amount", "requested_by")
    def _compute_can_decide(self):
        for pr in self:
            pr.can_decide = pr.state == "submitted" and not pr._decision_problem()

    @api.depends("line_ids.product_id", "line_ids.quantity", "line_ids.price", "submitted_lines")
    def _compute_amended(self):
        for pr in self:
            pr.amended = bool(pr.submitted_lines) and pr.state == "submitted" and pr._lines_text() != pr.submitted_lines

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("hms.purchase.requisition") or "New"
        return super().create(vals_list)

    def unlink(self):
        if self.filtered(lambda p: p.state != "draft"):
            raise UserError(self.env._("Only drafts are deleted. Cancel the requisition instead."))
        return super().unlink()

    # ------------------------------------------------------------ helpers
    def _lines_text(self):
        self.ensure_one()
        return "\n".join(
            f"{l.product_id.display_name} × {l.quantity:g} {l.uom_id.name or ''} @ {l.price:,.2f}"
            for l in self.line_ids.sorted("id"))

    def _log(self, action, remarks=False, before=False):
        self.env["hms.purchase.requisition.history"].sudo().create({
            "requisition_id": self.id, "action": action, "remarks": remarks or False,
            "lines_before": before or False, "lines_after": self._lines_text(), "amount": self.amount,
        })

    def _is_gm(self):
        return self.env.user.has_group(GM)

    def _decision_problem(self):
        """Why the current user cannot approve or reject this requisition (False if they can)."""
        self.ensure_one()
        user = self.env.user
        if self.requested_by == user:
            return self.env._("Nobody approves their own requisition.")
        if self._is_gm():
            return False
        if user.has_group(FBM) and self.amount <= self.company_id.hms_pr_limit:
            return False
        if user.has_group(FBM):
            return self.env._("LKR %s is above your approval limit: the GM approves it.", f"{self.amount:,.2f}")
        return self.env._("Requisitions are approved by the F&B Manager (up to the limit) or the GM.")

    def _check_editable_by_owner(self):
        for pr in self:
            if pr.state not in ("draft", "submitted", "rejected"):
                raise UserError(self.env._("%s can no longer be changed.", pr.name))
            if pr.requested_by != self.env.user and not pr._is_gm():
                raise UserError(self.env._("Only the person who raised %s, or the GM, can change it.", pr.name))

    # ------------------------------------------------------------ actions
    def action_submit(self):
        for pr in self:
            pr._check_editable_by_owner()
            if not pr.line_ids:
                raise UserError(self.env._("Add at least one item."))
            if pr.line_ids.filtered(lambda l: l.quantity <= 0):
                raise UserError(self.env._("Every item needs a quantity."))
            resubmit = bool(pr.history_ids.filtered(lambda h: h.action in ("submitted", "resubmitted")))
            pr.write({"state": "submitted", "submitted_lines": pr._lines_text(), "decision_remarks": False})
            pr._log("resubmitted" if resubmit else "submitted")
        return True

    def action_edit(self):
        """Requester (or GM) takes a waiting or rejected requisition back to change it."""
        for pr in self:
            pr._check_editable_by_owner()
            pr.write({"state": "draft"})
            pr._log("reopened")
        return True

    def action_cancel(self):
        for pr in self:
            if pr.state in ("ordered", "cancelled"):
                raise UserError(self.env._("%s cannot be cancelled now.", pr.name))
            if pr.state == "approved" and not pr._is_gm():
                raise UserError(self.env._("Only the GM cancels an approved requisition."))
            if pr.state != "approved":
                pr._check_editable_by_owner()
            pr.write({"state": "cancelled"})
            pr._log("cancelled")
        return True

    def hms_decide(self, approve, remarks):
        """Approve or reject. Remarks are required, and so is the reason for any amendment."""
        self.ensure_one()
        if self.state != "submitted":
            raise UserError(self.env._("%s is not waiting for approval.", self.name))
        problem = self._decision_problem()
        if problem:
            raise UserError(problem)
        if not (remarks or "").strip():
            raise UserError(self.env._("Write your remarks."))
        before = self.submitted_lines if self.amended else False
        if approve:
            self.write({"state": "approved", "approved_by": self.env.uid, "approved_on": fields.Datetime.now(),
                        "decision_remarks": remarks})
            self._log("approved_amended" if before else "approved", remarks, before)
        else:
            self.write({"state": "rejected", "decision_remarks": remarks})
            self._log("rejected", remarks, before)
        self.message_post(body=self.env._("%(a)s by %(u)s: %(r)s", a=self.env._("Approved") if approve else self.env._("Rejected"),
                                          u=self.env.user.name, r=remarks))
        return True

    def action_open_decision(self):
        self.ensure_one()
        problem = self._decision_problem()
        if problem:
            raise UserError(problem)
        return {
            "type": "ir.actions.act_window", "name": self.env._("Review %s", self.name),
            "res_model": "hms.pr.decision.wizard", "view_mode": "form", "target": "new",
            "context": {"default_requisition_id": self.id},
        }

    def action_open_to_po(self):
        self.ensure_one()
        if self.state != "approved":
            raise UserError(self.env._("Only approved requisitions become purchase orders."))
        return {
            "type": "ir.actions.act_window", "name": self.env._("Purchase order from %s", self.name),
            "res_model": "hms.pr.to.po.wizard", "view_mode": "form", "target": "new",
            "context": {"default_requisition_id": self.id},
        }

    def action_view_purchases(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Purchase orders"), "res_model": "purchase.order",
            "view_mode": "list,form", "domain": [("hms_requisition_id", "=", self.id)],
        }

    @api.model
    def _search_waiting_for_me(self):
        return self.search([("state", "=", "submitted")]).filtered("can_decide")


class PurchaseRequisitionLine(models.Model):
    _name = "hms.purchase.requisition.line"
    _description = "Requisition item"

    requisition_id = fields.Many2one("hms.purchase.requisition", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="requisition_id.currency_id")
    product_id = fields.Many2one("product.product", "Item", required=True,
                                 domain="[('purchase_ok', '=', True)]")
    quantity = fields.Float(required=True, default=1.0, digits="Product Unit")
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    price = fields.Monetary("Estimated price", compute="_compute_price", store=True, readonly=False)
    subtotal = fields.Monetary(compute="_compute_subtotal", store=True)
    note = fields.Char()

    @api.depends("product_id")
    def _compute_price(self):
        for line in self:
            line.price = line.product_id.standard_price

    @api.depends("quantity", "price")
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.price

    def _check_change(self):
        for pr in self.requisition_id:
            if pr.state == "draft":
                pr._check_editable_by_owner()
            elif pr.state == "submitted":
                # the approver amends while reviewing; the requester takes it back with Edit
                problem = pr._decision_problem()
                if problem and not self.env.su:
                    raise UserError(self.env._(
                        "%s is waiting for approval. Use Edit to take it back, or ask the approver to amend it.", pr.name))
            elif not self.env.su:
                raise UserError(self.env._("%s can no longer be changed.", pr.name))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._check_change()
        return lines

    def write(self, vals):
        self._check_change()
        return super().write(vals)

    def unlink(self):
        self._check_change()
        return super().unlink()


class PurchaseRequisitionHistory(models.Model):
    _name = "hms.purchase.requisition.history"
    _description = "Requisition history"
    _order = "id desc"

    requisition_id = fields.Many2one("hms.purchase.requisition", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="requisition_id.currency_id")
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    user_id = fields.Many2one("res.users", default=lambda self: self.env.user, required=True)
    action = fields.Selection([
        ("submitted", "Submitted"), ("resubmitted", "Edited and resubmitted"), ("reopened", "Taken back to edit"),
        ("approved", "Approved"), ("approved_amended", "Amended and approved"), ("rejected", "Rejected"),
        ("ordered", "Purchase order made"), ("cancelled", "Cancelled"),
    ], required=True)
    remarks = fields.Text()
    lines_before = fields.Text("Original lines")
    lines_after = fields.Text("Lines")
    amount = fields.Monetary("Value")
