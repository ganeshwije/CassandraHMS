from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_ready_strict = fields.Boolean(
        "Same-day allocation only into Ready rooms",
        help="Off: rooms can be allocated ahead whatever their status; check-in still needs a Ready room. "
             "On: a room for a guest arriving today (or in house) can only be chosen if it is Ready.")
    hms_key_expiry = fields.Float("Key cards stop working on the departure day at", default=12.0)
    hms_passport_months = fields.Integer(
        "Keep passport copies for (months after check-out)", default=6,
        help="Copies are deleted automatically after this. The passport number stays on the registration card.")
