from odoo import api, fields, models


class UpgradeWizard(models.TransientModel):
    _name = "hms.upgrade.wizard"
    _description = "Upgrade a booking"

    reservation_id = fields.Many2one("hms.reservation", required=True)
    currency_id = fields.Many2one(related="reservation_id.currency_id")
    new_category_id = fields.Many2one(
        "hms.room.category", "Upgrade to", required=True, domain=[("is_open_category", "=", False)])
    date_from = fields.Date("From night", required=True)
    fee = fields.Monetary("Extra per room per night (net)", currency_field="currency_id",
                          help="0 for a free (complimentary) upgrade.")
    reason = fields.Text(required=True)
    needs_approval = fields.Boolean(compute="_compute_needs_approval")

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        res = self.env["hms.reservation"].browse(vals.get("reservation_id") or self.env.context.get("default_reservation_id"))
        if res and "date_from" in fields_list:
            vals["date_from"] = max(res.arrival_date, fields.Date.context_today(self))
        return vals

    def _compute_needs_approval(self):
        for wiz in self:
            wiz.needs_approval = not self.env.user.has_group("cassandra_hotel.group_hms_fom")

    def action_confirm(self):
        result = self.reservation_id.hms_request_upgrade(self.new_category_id, self.date_from, self.fee, self.reason)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"message": result["message"], "type": "success" if result["status"] == "done" else "warning",
                       "next": {"type": "ir.actions.act_window_close"}},
        }
