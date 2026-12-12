from odoo import fields, models


class ReservationReturnWizard(models.TransientModel):
    _name = "hms.reservation.return.wizard"
    _description = "Return a booking for correction"

    reservation_ids = fields.Many2many("hms.reservation")
    reason = fields.Text(required=True)

    def action_confirm(self):
        self.reservation_ids.action_return(self.reason)
        return {"type": "ir.actions.act_window_close"}
