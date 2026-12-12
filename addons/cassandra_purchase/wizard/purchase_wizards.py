from odoo import api, fields, models
from odoo.exceptions import UserError


class PrDecisionWizard(models.TransientModel):
    _name = "hms.pr.decision.wizard"
    _description = "Approve or reject a requisition"

    requisition_id = fields.Many2one("hms.purchase.requisition", required=True, readonly=True)
    currency_id = fields.Many2one(related="requisition_id.currency_id")
    amount = fields.Monetary(related="requisition_id.amount")
    amended = fields.Boolean(related="requisition_id.amended")
    submitted_lines = fields.Text(related="requisition_id.submitted_lines")
    remarks = fields.Text(required=True)

    def action_approve(self):
        self.requisition_id.hms_decide(True, self.remarks)
        return {"type": "ir.actions.act_window_close"}

    def action_reject(self):
        self.requisition_id.hms_decide(False, self.remarks)
        return {"type": "ir.actions.act_window_close"}


class PrToPoWizard(models.TransientModel):
    _name = "hms.pr.to.po.wizard"
    _description = "Purchase order from a requisition"

    requisition_id = fields.Many2one("hms.purchase.requisition", required=True, readonly=True)
    partner_id = fields.Many2one("res.partner", "Supplier", required=True,
                                 domain="[('active', '=', True), ('is_company', '=', True)]")

    def action_create(self):
        self.ensure_one()
        pr = self.requisition_id
        if pr.state != "approved":
            raise UserError(self.env._("Only approved requisitions become purchase orders."))
        analytic = {str(pr.cost_centre_id.id): 100}
        order = self.env["purchase.order"].create({
            "partner_id": self.partner_id.id,
            "hms_requisition_id": pr.id,
            "origin": pr.name,
            "order_line": [fields.Command.create({
                "product_id": line.product_id.id, "product_qty": line.quantity, "price_unit": line.price,
                "name": line.product_id.display_name + (f" · {line.note}" if line.note else ""),
                "analytic_distribution": analytic,
            }) for line in pr.line_ids],
        })
        return {"type": "ir.actions.act_window", "res_model": "purchase.order", "res_id": order.id,
                "view_mode": "form", "target": "current"}


class PoRejectWizard(models.TransientModel):
    _name = "hms.po.reject.wizard"
    _description = "Reject a purchase order"

    order_id = fields.Many2one("purchase.order", required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_reject(self):
        self.order_id.action_hms_reject(self.reason)
        return {"type": "ir.actions.act_window_close"}
