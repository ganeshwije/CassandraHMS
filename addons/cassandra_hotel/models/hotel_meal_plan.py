from odoo import fields, models


class HotelMealPlan(models.Model):
    _name = "hms.meal.plan"
    _description = "Meal plan"
    _order = "sequence, code"

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, help="RO, BB, HB, FB, AI")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    supplement = fields.Monetary(
        "Supplement on rack rate (per room per night)",
        currency_field="currency_id",
        help="Added to the BB rack rate. Negative for room only.",
    )
    currency_id = fields.Many2one(
        "res.currency", default=lambda self: self.env.company.currency_id, required=True
    )

    _code_uniq = models.Constraint("unique(code)", "Each meal plan needs its own code.")

    def _compute_display_name(self):
        for plan in self:
            plan.display_name = f"{plan.code} · {plan.name}" if plan.code else plan.name
