from odoo import fields, models
from odoo.exceptions import UserError


class StockDecisionWizard(models.TransientModel):
    _name = "hms.stock.decision.wizard"
    _description = "Approve or reject a wastage report or write-off"

    document_id = fields.Many2one("hms.stock.document", required=True, readonly=True)
    currency_id = fields.Many2one(related="document_id.currency_id")
    amount = fields.Monetary(related="document_id.amount")
    note = fields.Text("Note", help="Optional when approving, required when rejecting.")

    def action_approve(self):
        self.document_id.hms_decide(True, self.note)
        return {"type": "ir.actions.act_window_close"}

    def action_reject(self):
        self.document_id.hms_decide(False, self.note)
        return {"type": "ir.actions.act_window_close"}


class StockReverseWizard(models.TransientModel):
    _name = "hms.stock.reverse.wizard"
    _description = "Reverse a posted stores document"

    document_id = fields.Many2one("hms.stock.document", required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_reverse(self):
        rev = self.document_id.hms_reverse(self.reason)
        return {"type": "ir.actions.act_window", "res_model": "hms.stock.document", "res_id": rev.id,
                "view_mode": "form"}


class StoresLimitsWizard(models.TransientModel):
    _name = "hms.stores.limits.wizard"
    _description = "Wastage limits"

    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True, readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    waste_value = fields.Monetary("Post without approval up to (value)",
                                  default=lambda self: self.env.company.hms_waste_auto_value)
    waste_qty = fields.Float("Post without approval up to (units)",
                             default=lambda self: self.env.company.hms_waste_auto_qty)

    def action_save(self):
        if not (self.env.user.has_group("cassandra_stores.group_hms_fc") or self.env.su):
            raise UserError(self.env._("Only the GM or the Financial Controller changes the wastage limits."))
        if self.waste_value < 0 or self.waste_qty < 0:
            raise UserError(self.env._("Limits cannot be negative."))
        self.company_id.sudo().write({"hms_waste_auto_value": self.waste_value, "hms_waste_auto_qty": self.waste_qty})
        return {"type": "ir.actions.act_window_close"}
