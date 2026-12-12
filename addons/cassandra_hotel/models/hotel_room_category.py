from odoo import api, fields, models


class HotelRoomCategory(models.Model):
    _name = "hms.room.category"
    _description = "Room category (room type)"
    _order = "sequence, name"

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    is_open_category = fields.Boolean(
        "Open Category",
        help="Travel-agent flat rate for any room type. The hotel picks the actual "
        "room type when it allocates rooms. Has no physical rooms.",
    )
    on_sale = fields.Boolean(default=True, help="Untick to stop selling this category")
    max_pax = fields.Integer("Maximum guests per room", default=3)
    rack_rate = fields.Monetary(
        "Rack rate (BB, per room per night)",
        currency_field="currency_id",
        help="Public rate on bed and breakfast, before service charge and VAT.",
    )
    currency_id = fields.Many2one(
        "res.currency", default=lambda self: self.env.company.currency_id, required=True
    )
    room_ids = fields.One2many("hms.room", "category_id", string="Rooms")
    room_count = fields.Integer(compute="_compute_room_count")

    _code_uniq = models.Constraint("unique(code)", "Each room category needs its own code.")

    def _compute_room_count(self):
        for category in self:
            category.room_count = len(category.room_ids)

    @api.model
    def _get_open_category(self):
        return self.search([("is_open_category", "=", True)], limit=1)
