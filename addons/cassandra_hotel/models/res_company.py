from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_service_charge = fields.Float("Service charge (%)", default=10.0)
    hms_vat = fields.Float("VAT on hotel bills (%)", default=18.0)
    hms_child_free_age = fields.Integer(
        "Children free up to age", default=5, help="Age taken on the arrival date."
    )
    hms_child_half_age = fields.Integer(
        "Children at 50% up to age",
        default=12,
        help="Sharing the parents' bed. An extra bed is charged separately.",
    )
    hms_child_share_pct = fields.Float("Child sharing rate (% of adult share)", default=50.0)
    hms_extra_bed_rate = fields.Monetary(
        "Extra bed per night", currency_field="currency_id", default=7500.0
    )
