from odoo import api, fields, models

PARTNER_TYPES = [
    ("ta", "Travel agent"),
    ("ota", "Online travel agency (OTA)"),
    ("fit", "FIT (direct)"),
    ("corporate", "Corporate"),
]


class ResPartner(models.Model):
    _inherit = "res.partner"

    hms_partner_type = fields.Selection(
        PARTNER_TYPES,
        "Hotel booking partner",
        help="Puts this partner in the Agent/Company list of a reservation.",
        tracking=True,
    )
    hms_foc_every = fields.Integer(
        "One free guest for every",
        default=0,
        help="Travel agents: 15 means 15 paying guests + 1 free (16th guest rule). 0 = no FoC.",
    )

    @api.model
    def _hms_types_for_source(self, source):
        return {
            "ta": ["ta"],
            "ota": ["ota"],
            "fit": ["fit"],
            "corporate": ["corporate"],
        }.get(source, [])
