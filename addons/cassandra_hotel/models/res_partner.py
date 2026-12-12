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
        "Free guests for every … paying",
        default=0,
        help="Travel agents: 15 means 15 paying guests + 1 free (16th guest rule). 0 = no FoC.",
    )
    hms_foc_free = fields.Integer("Free guests given", default=1)
    hms_foc_cap = fields.Integer("Most free guests per night", default=0, help="0 = no limit")

    def _hms_foc_count(self, adults):
        """FoC guests for one night: 15 paying + 1 free = 16th guest free, optionally capped."""
        self.ensure_one()
        partner = self.commercial_partner_id
        if partner.hms_partner_type != "ta" or partner.hms_foc_every <= 0 or partner.hms_foc_free <= 0:
            return 0
        foc = (adults // (partner.hms_foc_every + partner.hms_foc_free)) * partner.hms_foc_free
        if partner.hms_foc_cap > 0:
            foc = min(foc, partner.hms_foc_cap)
        return foc

    @api.model
    def _hms_types_for_source(self, source):
        return {
            "ta": ["ta"],
            "ota": ["ota"],
            "fit": ["fit"],
            "corporate": ["corporate"],
        }.get(source, [])
