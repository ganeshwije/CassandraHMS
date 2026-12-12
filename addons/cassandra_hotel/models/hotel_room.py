from odoo import api, fields, models
from odoo.exceptions import ValidationError


class HotelRoom(models.Model):
    _name = "hms.room"
    _description = "Hotel room"
    _order = "name"

    name = fields.Char("Room number", required=True)
    building_id = fields.Many2one("hms.building", required=True, ondelete="restrict")
    floor = fields.Integer()
    category_id = fields.Many2one(
        "hms.room.category",
        "Room category",
        required=True,
        ondelete="restrict",
        domain=[("is_open_category", "=", False)],
    )
    max_pax = fields.Integer(related="category_id.max_pax")
    active = fields.Boolean(default=True)
    note = fields.Text()

    _name_uniq = models.Constraint("unique(name)", "Room numbers must be unique.")

    @api.constrains("category_id")
    def _check_category_is_physical(self):
        for room in self:
            if room.category_id.is_open_category:
                raise ValidationError(
                    self.env._("Open Category is a rate type only: a room needs a real category.")
                )
