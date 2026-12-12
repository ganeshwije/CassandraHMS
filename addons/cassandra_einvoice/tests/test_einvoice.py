import base64
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.cassandra_einvoice.models.einvoice import EInvoice, RamisOutage


@tagged("post_install", "-at_install")
class TestEInvoice(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.vat = "100872048-7000"
        cls.company.hms_ramis_mode = "check"
        cls.acc = new_test_user(env, "ei_acc", groups="cassandra_hotel.group_hms_accountant")
        cls.lk = env.ref("base.lk")
        cls.guest = env["res.partner"].create({"name": "Anna Silva", "country_id": env.ref("base.de").id})
        cls.corp = env["res.partner"].create({"name": "Lanka Tea Board", "is_company": True, "country_id": cls.lk.id})
        cls.income = cls.company._hms_account("402100")

    def _invoice(self, partner, amount=10000.0, move_type="out_invoice"):
        taxes = self.company.hms_sc_tax_id | self.company.hms_vat_tax_id
        move = self.env["account.move"].create({
            "move_type": move_type, "partner_id": partner.id, "invoice_date": "2027-04-05",
            "invoice_line_ids": [Command.create({"name": "Room night", "quantity": 1, "price_unit": amount,
                                                 "account_id": self.income.id, "tax_ids": [Command.set(taxes.ids)]})],
        })
        move.action_post()
        return move

    def test_guest_invoice_accepted_and_locked(self):
        move = self._invoice(self.guest)
        rec = move.hms_einvoice_ids
        self.assertEqual(rec.state, "accepted")
        self.assertEqual(rec.schedule, "01")
        self.assertAlmostEqual(rec.service_charge, 1000.0)
        self.assertAlmostEqual(rec.vat_amount, 1980.0)  # 18% of net + SC
        self.assertAlmostEqual(rec.value, 11000.0)
        self.assertAlmostEqual(rec.total, move.amount_total)
        with self.assertRaises(UserError):
            move.button_draft()
        with self.assertRaises(UserError):
            rec.with_user(self.acc).write({"total": 1})
        # the correction is a credit note, schedule 04, naming the original
        reversal = self.env["account.move.reversal"].with_context(active_model="account.move", active_ids=move.ids).create(
            {"journal_id": move.journal_id.id, "reason": "Wrong rate"})
        reversal.refund_moves()
        credit = self.env["account.move"].search([("reversed_entry_id", "=", move.id)])
        credit.action_post()
        self.assertEqual(credit.hms_einvoice_ids.schedule, "04")
        self.assertEqual(credit.hms_einvoice_ids.original_number, move.name)
        self.assertEqual(credit.hms_einvoice_ids.state, "accepted")

    def test_company_without_vat_fails_then_fix_and_resend(self):
        move = self._invoice(self.corp)
        rec = move.hms_einvoice_ids
        self.assertEqual(rec.state, "failed")
        self.assertIn("VAT number missing", rec.last_error)
        move.button_draft()  # a refused record does not block a correction
        move.action_post()
        wiz = self.env["hms.einvoice.fix.wizard"].with_user(self.acc).create({"einvoice_id": rec.id, "buyer_vat": "12345"})
        with self.assertRaises(UserError):
            wiz.action_resend()
        wiz.buyer_vat = "114567890-7000"
        wiz.action_resend()
        self.assertEqual(rec.state, "accepted")
        self.assertEqual(rec.buyer_vat, "114567890-7000")
        self.assertEqual(rec.attempts, 3)

    def test_outage_queues_and_cron_retries_and_csv(self):
        self.company.hms_ramis_mode = "live"
        self.company.sudo().hms_ramis_endpoint = "https://ramis.example/api"
        move = self._invoice(self.guest)
        rec = move.hms_einvoice_ids
        self.assertEqual(rec.state, "queued", "live mode waits for the sender")
        with patch.object(EInvoice, "_hms_transport", autospec=True, side_effect=RamisOutage("down")):
            self.env["hms.einvoice"]._cron_send_queued()
        self.assertEqual(rec.state, "queued")
        self.assertEqual(rec.last_error, "down")
        with patch.object(EInvoice, "_hms_transport", autospec=True, return_value="IRD-123"):
            self.env["hms.einvoice"].with_user(self.acc).action_send_queued()
        self.assertEqual(rec.state, "accepted")
        self.assertEqual(rec.ird_reference, "IRD-123")
        wiz = self.env["hms.einvoice.export.wizard"].with_user(self.acc).create(
            {"date_from": "2027-04-01", "date_to": "2027-04-30", "schedule": "01"})
        wiz.action_export()
        text = base64.b64decode(wiz.file).decode("utf-8-sig")
        self.assertIn(move.name, text)
        self.assertIn("12980.00", text)
