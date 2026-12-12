from odoo import fields, models

from ..models.hotel_room import HK_STATUS


class RoomStatusWizard(models.TransientModel):
    _name = "hms.room.status.wizard"
    _description = "Change room status"

    room_ids = fields.Many2many("hms.room", required=True)
    hk_status = fields.Selection(HK_STATUS, "New status", required=True)
    hk_reason = fields.Char("Reason")

    def action_apply(self):
        self.room_ids.write({"hk_status": self.hk_status, "hk_reason": self.hk_reason})
        return {"type": "ir.actions.act_window_close"}
