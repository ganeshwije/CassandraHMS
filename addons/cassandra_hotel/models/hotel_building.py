from odoo import fields, models


class HotelBuilding(models.Model):
    _name = "hms.building"
    _description = "Hotel building"
    _order = "sequence, code"

    name = fields.Char(required=True)
    code = fields.Char(required=True, help="Short code, e.g. 1 for Building 1")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    room_ids = fields.One2many("hms.room", "building_id", string="Rooms")
    room_count = fields.Integer(compute="_compute_room_count")

    _code_uniq = models.Constraint("unique(code)", "Each building needs its own code.")

    def _compute_room_count(self):
        for building in self:
            building.room_count = len(building.room_ids)
