from odoo import models


class ResUsers(models.Model):
    _inherit = "res.users"

    def _init_odoobot(self):
        """No vendor onboarding chat bot for hotel staff."""
        self.ensure_one()
        self.sudo().odoobot_state = "disabled"
