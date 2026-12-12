from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHotelChart(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.ref("base.main_company")

    def test_sri_lanka_chart_with_hotel_accounts(self):
        self.assertEqual(self.company.chart_template, "lk")
        self.assertEqual(self.company.currency_id.name, "LKR")
        self.assertEqual(self.company.hms_room_revenue_account_id.code, "402100")
        self.assertEqual(self.company.hms_sc_payable_account_id.code, "221210")
        self.assertEqual(self.company._hms_account("111200").account_type, "asset_receivable")
        # official Sri Lanka accounts are still there (VAT payable)
        self.assertTrue(self.company._hms_account("221200"))

    def test_service_charge_then_vat(self):
        """Sri Lankan method: 10% SC on the net, then 18% VAT on net + SC."""
        taxes = self.company.hms_sc_tax_id | self.company.hms_vat_tax_id
        self.assertEqual(len(taxes), 2)
        res = taxes.compute_all(10000.0, currency=self.company.currency_id)
        amounts = {t["name"]: t["amount"] for t in res["taxes"]}
        self.assertAlmostEqual(amounts["SC 10%"], 1000.0)
        self.assertAlmostEqual(sum(amounts.values()), 1000.0 + 1980.0)
        self.assertAlmostEqual(res["total_included"], 12980.0)

    def test_cost_centres_and_rerun(self):
        plan = self.company.hms_cost_centre_plan_id
        self.assertEqual(len(plan.account_ids), 14)
        self.company._hms_setup_accounting()  # running again changes nothing
        self.assertEqual(len(plan.account_ids), 14)
        self.assertEqual(self.env["account.account"].search_count([("code", "=", "402100")]), 1)
