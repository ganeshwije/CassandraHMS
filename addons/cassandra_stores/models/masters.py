from odoo import models
from odoo.exceptions import UserError


class ProductTemplate(models.Model):
    _inherit = "product.template"

    def unlink(self):
        """An item that was ever used is archived instead, so its history stays readable."""
        if not self.env.context.get("hms_force_unlink"):
            for tmpl in self:
                uses = tmpl.sudo()._hms_usage()
                if uses:
                    raise UserError(self.env._(
                        "%(item)s has been used (%(uses)s), so it cannot be deleted. Archive it instead: archived "
                        "items disappear from the pickers but their history stays.", item=tmpl.display_name,
                        uses=", ".join(uses)))
        return super().unlink()

    def _hms_usage(self):
        products = self.with_context(active_test=False).product_variant_ids
        checks = [
            ("stock.move", "product_id", self.env._("stock movements")),
            ("stock.quant", "product_id", self.env._("stock on hand")),
            ("purchase.order.line", "product_id", self.env._("purchase orders")),
            ("hms.purchase.requisition.line", "product_id", self.env._("requisitions")),
            ("account.move.line", "product_id", self.env._("bills or invoices")),
            ("hms.stock.document.line", "product_id", self.env._("stores documents")),
        ]
        return [label for model, field, label in checks
                if self.env[model].sudo().search_count([(field, "in", products.ids)], limit=1)]


class ResPartner(models.Model):
    _inherit = "res.partner"

    def unlink(self):
        if not self.env.context.get("hms_force_unlink"):
            for partner in self:
                uses = partner.sudo()._hms_usage()
                if uses:
                    raise UserError(self.env._(
                        "%(name)s has been used (%(uses)s), so it cannot be deleted. Archive it instead: archived "
                        "suppliers disappear from the pickers but their history stays.", name=partner.display_name,
                        uses=", ".join(uses)))
        return super().unlink()

    def _hms_usage(self):
        ids = self.with_context(active_test=False).search([("id", "child_of", self.ids)]).ids
        checks = [
            ("purchase.order", "partner_id", self.env._("purchase orders")),
            ("account.move", "partner_id", self.env._("bills or invoices")),
            ("stock.picking", "partner_id", self.env._("goods received")),
        ]
        return [label for model, field, label in checks
                if self.env[model].sudo().search_count([(field, "in", ids)], limit=1)]
