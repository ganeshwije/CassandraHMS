from odoo import api, models


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    @api.model
    def web_search_read(self, domain, specification, offset=0, limit=None, order=None, count_limit=None):
        """Never list paid upstream modules in the Apps screen.

        They cannot be installed on Community anyway; showing them only leads to
        "Upgrade" buttons that point to a vendor sales page.
        """
        domain = [("to_buy", "=", False)] + list(domain or [])
        return super().web_search_read(
            domain, specification, offset=offset, limit=limit, order=order, count_limit=count_limit
        )
