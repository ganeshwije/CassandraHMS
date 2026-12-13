from odoo import fields, models

DOC_TYPES = [
    ("gin", "Goods issue"),
    ("grt", "Return to stores"),
    ("wst", "Wastage / breakage"),
    ("wo", "Stock write-off"),
    ("prt", "Purchase return"),
    ("rev", "Reversal"),
]


class HmsStore(models.Model):
    """A place where stock is kept, with the account that carries its value."""
    _name = "hms.store"
    _description = "Store"
    _order = "id"

    name = fields.Char(required=True)
    code = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    location_id = fields.Many2one("stock.location", "Stock location", required=True,
                                  domain="[('usage', '=', 'internal')]")
    account_id = fields.Many2one(
        "account.account", "Account", required=True,
        help="Inventory account for a store that holds stock at cost. For a store whose goods are expensed when "
             "issued (housekeeping), the expense account.")
    cost_centre_id = fields.Many2one("account.analytic.account", "Cost centre", required=True)
    active = fields.Boolean(default=True)

    _code_unique = models.Constraint("unique(company_id, code)", "Each store needs its own code.")

    def _is_expense(self):
        self.ensure_one()
        return self.account_id.account_type in ("expense", "expense_direct_cost")

    def _cost_centre_for(self, account):
        """Cost centre on a journal line: only expense lines carry one."""
        return self.cost_centre_id if account.account_type in ("expense", "expense_direct_cost") else False


class HmsStoreDepartment(models.Model):
    """A department that takes goods from the stores and is charged for them."""
    _name = "hms.store.department"
    _description = "Stores department"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    cost_centre_id = fields.Many2one("account.analytic.account", "Cost centre", required=True)
    store_id = fields.Many2one(
        "hms.store", "Keeps its stock in",
        help="Goods issued to this department move into this store (kitchen, bar, housekeeping). Leave empty for a "
             "department that uses goods straight away (maintenance): they are expensed on issue.")
    issue_account_id = fields.Many2one("account.account", "Expense account on issue",
                                       help="Used when the department has no store of its own.")
    active = fields.Boolean(default=True)

    def _issue_target(self):
        """(stock location, account) that a goods issue to this department moves into."""
        self.ensure_one()
        if self.store_id:
            return self.store_id.location_id, self.store_id.account_id
        return self.company_id.hms_use_location_id, self.issue_account_id

    def _cost_centre_for(self, account):
        return self.cost_centre_id if account.account_type in ("expense", "expense_direct_cost") else False


class HmsStockReason(models.Model):
    _name = "hms.stock.reason"
    _description = "Reason on a stock document"
    _order = "doc_type, sequence, id"

    name = fields.Char(required=True, translate=True)
    doc_type = fields.Selection(DOC_TYPES, required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
