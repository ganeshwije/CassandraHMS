import base64
import io
import zipfile
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

DAY = date(2026, 12, 10)


@tagged("post_install", "-at_install")
class TestSalesReport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.ref("base.main_company")
        cls.taxes = cls.company.hms_sc_tax_id | cls.company.hms_vat_tax_id
        cls.guest = cls.env["res.partner"].create({"name": "Anna Silva"})
        cls.accountant = new_test_user(cls.env, "acc_sr", groups="cassandra_hotel.group_hms_accountant")
        cls.clerk = new_test_user(cls.env, "clerk_sr", groups="cassandra_hotel.group_hms_user")
        cls.viewer = new_test_user(cls.env, "view_sr", groups="cassandra_sales_report.group_hms_sales_view")

    def _acc(self, code):
        return self.company._hms_account(code)

    def _bill(self, lines, move_type="out_invoice", post=True):
        move = self.env["account.move"].create({
            "move_type": move_type,
            "partner_id": self.guest.id,
            "invoice_date": DAY,
            "date": DAY,
            "invoice_line_ids": [(0, 0, {
                "name": name, "account_id": self._acc(code).id, "quantity": 1,
                "price_unit": price, "tax_ids": [(6, 0, self.taxes.ids)],
            }) for name, code, price in lines],
        })
        if post:
            move.action_post()
        return move

    def _wizard(self, user=None):
        env = self.env(user=user) if user else self.env
        return env["hms.sales.report.wizard"].create({"period": "day", "date_from": DAY, "date_to": DAY})

    def test_departments_sc_vat_and_refunds(self):
        # room 20,000 less FoC 10,000, plus restaurant 5,000 -> net 15,000
        self._bill([("Room 121", "402100", 20000), ("FoC night", "402110", -10000),
                    ("Dinner", "403100", 5000)])
        self._bill([("Bar", "403120", 2000)], move_type="out_refund")   # credit note
        self._bill([("Draft", "402100", 99999)], post=False)            # drafts never count
        d = self._wizard()._sales_data()
        dep = dict(d["departments"])
        self.assertAlmostEqual(dep["Rooms"]["gross"], 20000)
        self.assertAlmostEqual(dep["Rooms"]["disc"], -10000)
        self.assertAlmostEqual(dep["Rooms"]["net"], 10000)
        self.assertAlmostEqual(dep["Rooms"]["sc"], 1000)
        self.assertAlmostEqual(dep["Rooms"]["vat"], 1980)
        self.assertAlmostEqual(dep["Restaurant 1"]["net"], 5000)
        self.assertAlmostEqual(dep["Restaurant 1"]["total"], 6490)
        self.assertAlmostEqual(dep["Bar"]["refund"], -2000)
        self.assertAlmostEqual(dep["Bar"]["total"], -2596)
        self.assertAlmostEqual(d["totals"]["net"], 13000)
        self.assertAlmostEqual(d["totals"]["total"], 13000 * 1.298)
        self.assertEqual(len(d["bills"]), 2)

    def test_payments_by_method_and_other_days_ignored(self):
        bill = self._bill([("Room", "402100", 10000)])
        other = self._bill([("Room", "402100", 50000)])
        other.button_draft()
        other.date = date(2026, 12, 11)
        other.action_post()
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=bill.ids).create({"payment_date": DAY})._create_payments()
        d = self._wizard()._sales_data()
        self.assertAlmostEqual(d["totals"]["total"], 12980)
        summary = dict(d["summary"])
        self.assertAlmostEqual(summary["Collected against bills (cash, card, bank)"], 12980)
        self.assertAlmostEqual(sum(m["bills"] for _n, m in d["methods"]), 12980)

    def test_pdf_excel_and_permissions(self):
        self._bill([("Room", "402100", 10000)])
        wiz = self._wizard(self.accountant)
        self.assertTrue(wiz.can_export)
        self.assertIn("Rooms", wiz.preview_html)
        html, _fmt = self.env["ir.actions.report"].with_user(self.accountant)._render_qweb_html(
            "cassandra_sales_report.action_report_sales", wiz.ids)
        self.assertIn(b"12,980.00", html)
        action = wiz.action_export_xlsx()
        self.assertEqual(action["type"], "ir.actions.act_url")
        data = base64.b64decode(wiz.xlsx_file)
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(data)))

        # view-only users see the screen but cannot print or export
        viewer = self._wizard(self.viewer)
        self.assertFalse(viewer.can_export)
        self.assertIn("Rooms", viewer.preview_html)
        with self.assertRaises(AccessError):
            viewer.action_print_pdf()
        with self.assertRaises(AccessError):
            viewer.action_export_xlsx()
        # ordinary staff cannot open it at all
        with self.assertRaises(AccessError):
            self._wizard(self.clerk)
