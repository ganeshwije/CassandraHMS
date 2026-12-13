import logging

from odoo import Command, fields, models

_logger = logging.getLogger(__name__)

# (code, name, account code, cost centre code)
STORES = [
    ("MAIN", "Main store", "142100", "AG"),
    ("KIT", "Kitchen store", "142200", "KIT"),
    ("BAR", "Bar store", "142300", "BAR"),
    ("HK", "Housekeeping store", "661000", "HK"),
]
# (name, cost centre code, store code or None, account code charged when goods are issued)
DEPARTMENTS = [
    ("Kitchen", "KIT", "KIT", None),
    ("Restaurant 1", "R1", "KIT", None),
    ("Restaurant 2", "R2", "KIT", None),
    ("Room service", "RS", "KIT", None),
    ("Bar", "BAR", "BAR", None),
    ("Housekeeping", "HK", "HK", None),
    ("Maintenance", "POM", None, "661500"),
    ("Front office", "FO", None, "661000"),
    ("Administration", "AG", None, "661000"),
]
EXTRA_ACCOUNTS = [("661700", "Stock write-off and disposal", "expense")]


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_waste_auto_value = fields.Monetary(
        "Wastage posted without approval up to (value)", default=5000.0,
        help="A wastage or breakage report at or under this value, and at or under the quantity below, is posted "
             "straight away. Above either limit a department manager approves it.")
    hms_waste_auto_qty = fields.Float("Wastage posted without approval up to (units)", default=10.0)
    hms_writeoff_account_id = fields.Many2one("account.account", "Stock write-off account")
    hms_wastage_account_id = fields.Many2one("account.account", "Wastage and breakage account")
    hms_use_location_id = fields.Many2one("stock.location", "Goods issued for use")
    hms_loss_location_id = fields.Many2one("stock.location", "Wastage and write-off")

    def _hms_stores_setup(self):
        """Stores, departments, accounts and locations. Safe to run more than once."""
        for company in self:
            if company.chart_template != "lk" or not company.hms_cost_centre_plan_id:
                continue
            company = company.with_company(company)
            warehouse = self.env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
            if not warehouse:
                continue
            Account = self.env["account.account"]
            for code, name, account_type in EXTRA_ACCOUNTS:
                if not company._hms_account(code):
                    Account.create({"code": code, "name": name, "account_type": account_type,
                                    "company_ids": [Command.link(company.id)]})
            main_account = company._hms_account("142100")
            # Supplier bills put stock straight into the main store account; the
            # stores documents then move the value between stores and departments.
            company.write({
                "inventory_valuation": "real_time",
                "cost_method": "average",
                "account_stock_valuation_id": main_account.id,
                "hms_writeoff_account_id": company._hms_account("661700").id,
                "hms_wastage_account_id": company._hms_account("661600").id,
            })
            company._set_category_defaults()
            for categ in self.env["product.category"].search([]):
                categ.with_company(company).write({
                    "property_cost_method": "average",
                    "property_valuation": "real_time",
                    "property_stock_valuation_account_id": main_account.id,
                })
            Location = self.env["stock.location"]

            def location(name, usage, parent):
                loc = Location.search([("name", "=", name), ("company_id", "=", company.id),
                                       ("location_id", "=", parent.id)], limit=1)
                return loc or Location.create({"name": name, "usage": usage, "location_id": parent.id,
                                               "company_id": company.id})

            nowhere = Location.browse()
            company.hms_use_location_id = location("Issued for use", "inventory", nowhere)
            company.hms_loss_location_id = location("Wastage and write-off", "inventory", nowhere)
            cc = {a.code: a for a in self.env["account.analytic.account"].search(
                [("plan_id", "=", company.hms_cost_centre_plan_id.id)])}
            Store = self.env["hms.store"]
            stores = {}
            for code, name, account_code, cc_code in STORES:
                store = Store.search([("code", "=", code), ("company_id", "=", company.id)], limit=1)
                if not store:
                    if code == "MAIN":
                        loc = warehouse.lot_stock_id
                        loc.name = name
                    else:
                        loc = location(name, "internal", warehouse.view_location_id)
                    store = Store.create({"code": code, "name": name, "company_id": company.id,
                                          "location_id": loc.id, "account_id": company._hms_account(account_code).id,
                                          "cost_centre_id": cc[cc_code].id})
                stores[code] = store
            Dept = self.env["hms.store.department"]
            for seq, (name, cc_code, store_code, account_code) in enumerate(DEPARTMENTS):
                if not Dept.search([("name", "=", name), ("company_id", "=", company.id)], limit=1):
                    Dept.create({
                        "name": name, "sequence": seq * 10, "company_id": company.id,
                        "cost_centre_id": cc[cc_code].id,
                        "store_id": stores[store_code].id if store_code else False,
                        "issue_account_id": company._hms_account(account_code).id if account_code else False,
                    })
            _logger.info("Cassandra HMS stores set up for %s", company.name)


class AccountChartTemplate(models.AbstractModel):
    _inherit = "account.chart.template"

    def _post_load_data(self, template_code, company, template_data):
        result = super()._post_load_data(template_code, company, template_data)
        if template_code == "lk":
            company._hms_stores_setup()
        return result
