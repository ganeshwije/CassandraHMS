from dateutil.relativedelta import relativedelta

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.cassandra_folio.tests.test_folio import ARR, TestFolio


@tagged("post_install", "-at_install")
class TestNightAudit(TestFolio):
    # reuse the folio set-up, not its tests
    test_guest_bill_charges_discount_void_and_checkout = None
    test_split_bill_agent_in_booking_currency = None
    test_cashier_shift_blind_count_and_check = None
    test_front_office_can_open_the_screens = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.hms_audit_date_guard = False
        cls.na = new_test_user(cls.env, "na_fom", groups="cassandra_hotel.group_hms_fom")

    def _wizard(self, user, **vals):
        return self.env["hms.night.audit.wizard"].with_user(user).create(vals)

    def _confirmed(self, room_ref, **kw):
        vals = {
            "source": "walkin", "guest_name": "Late Guest", "country_id": self.env.ref("base.lk").id,
            "arrival_date": ARR, "departure_date": ARR + relativedelta(days=2),
            "line_ids": [Command.create({"date": ARR + relativedelta(days=i), "category_id": self.dgv.id,
                                         "meal_plan_id": self.bb.id, "rooms": 1, "rate_input": 25960})
                         for i in range(2)],
        }
        vals.update(kw)
        res = self.env["hms.reservation"].with_user(self.rso).create(vals)
        res.with_user(self.rso).action_submit()
        res.with_user(self.fom).action_approve_fom()
        res.with_user(self.acc).action_approve_acc()
        res.with_user(self.fom).hms_assign_room(self.env.ref(room_ref).id)
        if res.state != "confirmed":
            res.with_user(self.acc).action_approve_acc()
        return res

    def test_audit_posts_night_marks_noshow_and_moves_date(self):
        guest = self._in_house()
        noshow = self._confirmed("cassandra_hotel.room_212")
        noshow.with_user(self.csh).action_preauth(30000, "VISA 4242 / 778899")
        room = self.env.ref("cassandra_hotel.room_211")
        self.assertEqual(room.hk_status, "oc")

        wiz = self._wizard(self.na)
        self.assertEqual(wiz.in_house_count, 1)
        self.assertEqual(wiz.noshow_ids, noshow)
        with self.assertRaises(UserError):  # the receptionist cannot run it
            self._wizard(self.rcp).action_run()
        with self.assertRaises(UserError):  # no-shows must be confirmed
            wiz.action_run()
        wiz.confirm_noshows = True
        wiz.action_run()

        audit = self.company.hms_last_audit_id
        self.assertEqual(audit.business_date, ARR)
        self.assertEqual(self.company.hms_business_date, ARR + relativedelta(days=1))
        # tonight's room charge, once
        self.assertEqual(len(guest.folio_line_ids.filtered(lambda l: l.night == ARR)), 1)
        self.assertAlmostEqual(audit.room_net, 40000.0, places=2)  # guest night + no-show fee
        self.assertEqual(audit.rooms_sold, 1)
        self.assertAlmostEqual(audit.adr, 20000.0, places=2, msg="the no-show fee is not a room sold")
        self.assertEqual(room.hk_status, "od")
        # no-show: rooms released, first night charged to the guest's card
        self.assertEqual(noshow.state, "no_show")
        self.assertFalse(noshow.room_ids)
        self.assertEqual(noshow.noshow_rooms, "212")
        self.assertAlmostEqual(noshow.folio_balance, noshow.window_a_total)
        self.assertGreater(noshow.folio_balance, 0)
        with self.assertRaises(UserError):
            noshow.with_user(self.fom).action_cancel()
        invoices = noshow.with_user(self.csh).hms_settle_and_check_out("preauth")
        self.assertTrue(noshow.noshow_settled)
        self.assertEqual(noshow.state, "no_show")
        self.assertEqual(noshow.preauth_state, "captured")
        self.assertEqual(len(invoices), 1)
        # the same day cannot be closed twice, and a closed day is never changed
        with self.assertRaises(UserError):
            audit.with_user(self.gm).write({"note": "x"})
        self.company.hms_business_date = ARR
        self.assertTrue(self._wizard(self.na).blocker)
        self.company.hms_business_date = ARR + relativedelta(days=1)
        # second night: posted once more, then the guest is a late departure
        self._wizard(self.na).action_run()
        self.assertEqual(len(guest.folio_line_ids.filtered("night")), 2)
        wiz = self._wizard(self.na)
        self.assertEqual(wiz.late_ids, guest)
        wiz.action_run()
        self.assertEqual(len(guest.folio_line_ids.filtered("night")), 2, "no charge after the departure date")
        self.assertEqual(self.company.hms_last_audit_id.late_ids, guest)
        self.env["ir.actions.report"]._render_qweb_pdf(
            "cassandra_night_audit.action_report_night_audit", self.company.hms_last_audit_id.ids)

    def test_unguaranteed_noshow_has_no_fee_and_date_guard(self):
        noshow = self._confirmed("cassandra_hotel.room_212")
        wiz = self._wizard(self.na)
        wiz.confirm_noshows = True
        wiz.action_run()
        self.assertEqual(noshow.state, "no_show")
        self.assertFalse(noshow.folio_line_ids)
        self.assertTrue(noshow.noshow_settled)
        # the audit cannot move the date past today's calendar date
        self.company.hms_audit_date_guard = True
        self.assertTrue(self._wizard(self.na).blocker)

    def test_agent_noshow_goes_to_agent_bill(self):
        noshow = self._confirmed("cassandra_hotel.room_212", source="corporate", partner_id=self.corp.id)
        wiz = self._wizard(self.na)
        wiz.confirm_noshows = True
        wiz.action_run()
        self.assertTrue(noshow.folio_line_ids)
        self.assertEqual(set(noshow.folio_line_ids.mapped("window")), {"B"})
        invoices = noshow.with_user(self.csh).hms_settle_and_check_out(False)
        self.assertEqual(invoices.partner_id, self.corp)
