import logging

from odoo import Command, fields, models

_logger = logging.getLogger(__name__)

# Hotel accounts added on top of the official Sri Lanka chart (l10n_lk, 6-digit codes).
# Names follow the USALI-style layout of the approved prototype.
# (code, name, account_type, reconcile, company field)
HOTEL_ACCOUNTS = [
    ("101400", "Card clearing", "asset_current", True, None),
    ("111100", "Guest ledger (in-house guests)", "asset_current", True, "hms_guest_ledger_account_id"),
    ("111200", "City ledger (agents and companies)", "asset_receivable", True, "hms_city_ledger_account_id"),
    ("142100", "Inventory - main store", "asset_current", False, None),
    ("142200", "Inventory - kitchen", "asset_current", False, None),
    ("142300", "Inventory - bar", "asset_current", False, None),
    ("220110", "Goods received not invoiced", "liability_current", True, None),
    ("220120", "Partner hotels payable", "liability_payable", True, None),
    ("220210", "Advance deposits (guests and agents)", "liability_current", True, "hms_advance_account_id"),
    ("221210", "Service charge payable", "liability_current", False, "hms_sc_payable_account_id"),
    ("221220", "SSCL payable", "liability_current", False, None),
    ("221230", "TDL payable", "liability_current", False, None),
    ("402100", "Room revenue", "income", False, "hms_room_revenue_account_id"),
    ("402110", "FoC allowance", "income", False, None),
    ("402120", "Discounts allowed", "income", False, None),
    ("402130", "Sales returns and allowances", "income", False, None),
    ("403100", "F&B revenue - Restaurant 1", "income", False, None),
    ("403110", "F&B revenue - Restaurant 2", "income", False, None),
    ("403120", "F&B revenue - Bar", "income", False, None),
    ("403130", "F&B revenue - Room service", "income", False, None),
    ("404100", "Minibar revenue", "income", False, None),
    ("404110", "Laundry revenue", "income", False, None),
    ("404120", "Spa revenue", "income", False, None),
    ("404130", "Transport revenue", "income", False, None),
    ("404190", "Other operating revenue", "income", False, None),
    ("502100", "Cost of sales - Restaurant 1", "expense_direct_cost", False, None),
    ("502110", "Cost of sales - Restaurant 2", "expense_direct_cost", False, None),
    ("502120", "Cost of sales - Bar", "expense_direct_cost", False, None),
    ("502130", "Cost of sales - Room service", "expense_direct_cost", False, None),
    ("661000", "Housekeeping supplies", "expense", False, None),
    ("661100", "Kitchen fuel and supplies", "expense", False, None),
    ("661200", "Guest relocation cost", "expense", False, None),
    ("661300", "OTA commission and marketing", "expense", False, None),
    ("661400", "Central kitchen allocation", "expense", False, None),
    ("661500", "Hotel maintenance", "expense", False, None),
    ("661600", "Wastage and breakage", "expense", False, None),
    ("662000", "SSCL expense", "expense", False, None),
    ("662100", "TDL expense", "expense", False, None),
]

# Cost centres for controlling (prototype CC list).
COST_CENTRES = [
    ("ROOMS", "Rooms division"), ("FO", "Front office"), ("HK", "Housekeeping"),
    ("R1", "Restaurant 1"), ("R2", "Restaurant 2"), ("BAR", "Bar"), ("RS", "Room service"),
    ("KIT", "Central kitchen (service centre)"), ("AG", "Administration and general"),
    ("SM", "Sales and marketing"), ("POM", "Property operations and maintenance"),
    ("UTIL", "Utilities"), ("IT", "IT and systems"), ("FIX", "Fixed charges"),
]


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_room_revenue_account_id = fields.Many2one("account.account", "Room revenue account")
    hms_guest_ledger_account_id = fields.Many2one("account.account", "Guest ledger account")
    hms_city_ledger_account_id = fields.Many2one("account.account", "City ledger account")
    hms_advance_account_id = fields.Many2one("account.account", "Advance deposits account")
    hms_sc_payable_account_id = fields.Many2one("account.account", "Service charge payable account")
    hms_sc_tax_id = fields.Many2one("account.tax", "Service charge (sales)")
    hms_vat_tax_id = fields.Many2one("account.tax", "VAT on hotel bills (sales)")
    hms_cost_centre_plan_id = fields.Many2one("account.analytic.plan", "Cost centre plan")

    def _hms_setup_accounting(self):
        """Add the hotel accounts, taxes and cost centres to a company on the Sri Lanka chart.

        Safe to run more than once: existing records are reused.
        """
        for company in self:
            if company.chart_template != "lk":
                # The chart is loaded once all modules are installed; our
                # account.chart.template hook below then calls this again.
                continue
            company = company.with_company(company)
            company._hms_setup_accounts()
            company._hms_setup_taxes()
            company._hms_setup_cost_centres()
            _logger.info("Cassandra HMS accounting set up for %s", company.name)

    def _hms_account(self, code):
        self.ensure_one()
        return self.env["account.account"].with_company(self).search(
            [*self.env["account.account"]._check_company_domain(self), ("code", "=", code)], limit=1
        )

    def _hms_setup_accounts(self):
        self.ensure_one()
        Account = self.env["account.account"].with_company(self)
        vals = {}
        for code, name, account_type, reconcile, company_field in HOTEL_ACCOUNTS:
            account = self._hms_account(code)
            if not account:
                account = Account.create({
                    "code": code, "name": name, "account_type": account_type,
                    "reconcile": reconcile, "company_ids": [Command.link(self.id)],
                })
            if company_field:
                vals[company_field] = account.id
        self.write(vals)

    def _hms_setup_taxes(self):
        self.ensure_one()
        Tax = self.env["account.tax"].with_company(self)
        sc_account = self.hms_sc_payable_account_id
        group = self.env["account.tax.group"].search(
            [("company_id", "=", self.id), ("name", "=", "Service charge")], limit=1
        ) or self.env["account.tax.group"].create({
            "name": "Service charge",
            "company_id": self.id,
            "country_id": self.env.ref("base.lk").id,
            "sequence": 0,
            "tax_payable_account_id": sc_account.id,
            "tax_receivable_account_id": sc_account.id,
        })
        sc = self.hms_sc_tax_id or Tax.search(
            [("company_id", "=", self.id), ("name", "=", "SC 10%"), ("type_tax_use", "=", "sale")], limit=1
        )
        if not sc:
            sc = Tax.create({
                "name": "SC 10%",
                "description": "Service charge",
                "invoice_label": "SC 10%",
                "amount_type": "percent",
                "amount": self.hms_service_charge or 10.0,
                "type_tax_use": "sale",
                "sequence": 0,
                # VAT is charged on the amount including service charge (Sri Lankan method)
                "include_base_amount": True,
                "tax_group_id": group.id,
                "country_id": self.env.ref("base.lk").id,
                "company_id": self.id,
            })
            sc.repartition_line_ids.filtered(lambda l: l.repartition_type == "tax").account_id = sc_account
        vat = self.hms_vat_tax_id or self.env.ref(
            f"account.{self.id}_l10n_lk_tax_sale_18", raise_if_not_found=False
        ) or Tax.search([("company_id", "=", self.id), ("type_tax_use", "=", "sale"), ("amount", "=", 18.0)], limit=1)
        if vat and vat.sequence <= sc.sequence:
            vat.sequence = sc.sequence + 1
        if vat and not vat.is_base_affected:
            vat.is_base_affected = True
        self.write({"hms_sc_tax_id": sc.id, "hms_vat_tax_id": vat.id})

    def _hms_setup_cost_centres(self):
        self.ensure_one()
        Plan = self.env["account.analytic.plan"]
        plan = self.hms_cost_centre_plan_id or Plan.search([("name", "=", "Cost centres")], limit=1) or Plan.create(
            {"name": "Cost centres"}
        )
        Analytic = self.env["account.analytic.account"]
        for code, name in COST_CENTRES:
            if not Analytic.search([("plan_id", "=", plan.id), ("code", "=", code), ("company_id", "in", (False, self.id))], limit=1):
                Analytic.create({"name": name, "code": code, "plan_id": plan.id, "company_id": self.id})
        self.hms_cost_centre_plan_id = plan


class AccountChartTemplate(models.AbstractModel):
    _inherit = "account.chart.template"

    def _post_load_data(self, template_code, company, template_data):
        result = super()._post_load_data(template_code, company, template_data)
        if template_code == "lk":
            company._hms_setup_accounting()
        return result
