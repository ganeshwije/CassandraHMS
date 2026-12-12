from odoo import fields, models


class HotelReservationAmendment(models.Model):
    """Read-only history of every version of a booking."""

    _name = "hms.reservation.amendment"
    _description = "Reservation amendment"
    _order = "version desc, id desc"

    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="cascade", index=True)
    version = fields.Integer(required=True)
    user_id = fields.Many2one("res.users", "Changed by", required=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    reason = fields.Char()
    changes = fields.Text()
