from odoo import api, fields, models

READY = ("vc", "ins")


class HotelRoom(models.Model):
    _inherit = "hms.room"

    hms_rush = fields.Boolean("Rush cleaning", readonly=True,
                              help="The front desk is waiting to check a guest into this room.")

    def write(self, vals):
        if vals.get("hk_status") in READY:
            vals["hms_rush"] = False
        return super().write(vals)

    def _hms_set_status(self, status):
        """Status change made by the front desk (check-in, check-out), not by a person in housekeeping."""
        for room in self.filtered(lambda r: r.hk_status != status):
            room.sudo().with_context(hms_frontdesk=True).write({"hk_status": status, "hk_reason": False})
