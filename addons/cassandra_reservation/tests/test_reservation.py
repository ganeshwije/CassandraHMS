import base64
from datetime import date

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from psycopg2 import IntegrityError

from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class ReservationCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.rso = new_test_user(env, "res_rso", groups="cassandra_hotel.group_hms_reservation")
        cls.fom = new_test_user(env, "res_fom", groups="cassandra_hotel.group_hms_fom")
        cls.acc = new_test_user(env, "res_acc", groups="cassandra_hotel.group_hms_accountant")
        cls.gm = new_test_user(env, "res_gm", groups="cassandra_hotel.group_hms_gm")
        cls.gm2 = new_test_user(env, "res_gm2", groups="cassandra_hotel.group_hms_gm")
        cls.agent = env["res.partner"].create({"name": "Walkers Tours", "hms_partner_type": "ta", "is_company": True})
        cls.ota = env["res.partner"].create({"name": "Booking.com", "hms_partner_type": "ota", "is_company": True})
        cls.open = env.ref("cassandra_hotel.category_open")
        cls.dgv = env.ref("cassandra_hotel.category_dgv")
        cls.dpv = env.ref("cassandra_hotel.category_dpv")
        cls.bb = env.ref("cassandra_hotel.meal_plan_bb")
        cls.hb = env.ref("cassandra_hotel.meal_plan_hb")
        cls.usd = env.ref("base.USD")
        cls.lk = env.ref("base.lk")
        Contract = env["hms.agent.contract"]
        rates = lambda dbl: [Command.create({"occupancy": "dbl", "meal_plan_id": cls.bb.id, "rate": dbl}),
                             Command.create({"occupancy": "sgl", "meal_plan_id": cls.bb.id, "rate": dbl - 15})]
        cls.c1 = Contract.with_user(cls.fom).create({"partner_id": cls.agent.id, "category_id": cls.open.id, "currency_id": cls.usd.id,
                                                     "date_from": date(2026, 11, 1), "date_to": date(2026, 12, 19), "rate_ids": rates(95.0)})
        cls.c2 = Contract.with_user(cls.fom).create({"partner_id": cls.agent.id, "category_id": cls.open.id, "currency_id": cls.usd.id,
                                                     "date_from": date(2026, 12, 20), "date_to": date(2027, 1, 10), "rate_ids": rates(125.0)})
        (cls.c1 | cls.c2).with_user(cls.fom).action_submit()
        (cls.c1 | cls.c2).with_user(cls.gm).action_approve()

    # ------------------------------------------------------------ helpers
    def _ta_booking(self, user=None, **kw):
        vals = {
            "source": "ta", "partner_id": self.agent.id, "tour_no": kw.pop("tour_no", "WT-2026-001"),
            "guest_name": "Müller group", "country_id": self.env.ref("base.de").id,
            "arrival_date": date(2026, 12, 18), "departure_date": date(2026, 12, 22),
            "currency_id": self.usd.id, "fx_rate": 300.0,
            "line_ids": [Command.create({"date": date(2026, 12, 18), "category_id": self.open.id,
                                         "meal_plan_id": self.bb.id, "occupancy": "dbl", "rooms": 2})],
        }
        vals.setdefault("document_ids", [Command.create(
            {"doc_type": "original", "file": base64.b64encode(b"%PDF-1.4 voucher"), "filename": "voucher.pdf"})])
        vals.update(kw)
        res = self.env["hms.reservation"].with_user(user or self.rso).create(vals)
        res.action_fill_nights()
        return res



@tagged("post_install", "-at_install")
class TestReservation(ReservationCase):
    def test_contract_rates_load_per_night_across_two_periods(self):
        res = self._ta_booking()
        self.assertEqual(len(res.line_ids), 4)
        rates = {l.date.day: l.rate for l in res.line_ids}
        self.assertEqual(rates, {18: 95.0, 19: 95.0, 20: 125.0, 21: 125.0})
        self.assertEqual(res.line_ids[0].rate_source, f"Contract {self.c1.name}")
        self.assertEqual(res.amount_rooms, (95 * 2 + 125 * 2) * 2)
        # SC 10% then VAT 18% on (net + SC)
        self.assertAlmostEqual(res.amount_sc, 88.0)
        self.assertAlmostEqual(res.amount_vat, round((880 + 88) * 0.18, 2))
        self.assertAlmostEqual(res.amount_total_lkr, res.amount_total * 300.0, places=2)

    def test_two_stage_approval(self):
        res = self._ta_booking()
        res.with_user(self.rso).action_submit()
        self.assertEqual((res.state, res.fom_state, res.acc_state, res.version), ("tentative", "pending", "pending", 1))
        with self.assertRaises(UserError):
            res.with_user(self.acc).action_approve_acc()  # FOM first
        with self.assertRaises(UserError):
            res.with_user(self.rso).action_approve_fom()  # not a FOM
        res.with_user(self.fom).action_approve_fom()
        self.assertEqual(res.fom_state, "approved")
        with self.assertRaises(UserError):
            res._check_can_check_in()
        res.with_user(self.acc).action_approve_acc()
        self.assertEqual((res.state, res.acc_state), ("confirmed", "approved"))
        self.assertTrue(res.is_approved)
        self.assertTrue(res._check_can_check_in())

    def test_approvals_cannot_be_written_directly(self):
        res = self._ta_booking()
        res.with_user(self.rso).action_submit()
        for vals in ({"fom_state": "approved"}, {"acc_state": "approved"}, {"state": "confirmed"}):
            with self.assertRaises(UserError):
                res.with_user(self.rso).write(vals)
        other = self._ta_booking(tour_no="WT-2026-002", state="confirmed", fom_state="approved", acc_state="approved")
        self.assertEqual((other.state, other.fom_state, other.acc_state), ("draft", "pending", "pending"))

    def test_fom_booking_skips_stage_one_and_cannot_self_approve(self):
        res = self._ta_booking(user=self.gm)
        res.with_user(self.gm).action_submit()
        self.assertEqual(res.fom_state, "approved")
        self.assertTrue(res.fom_auto)
        with self.assertRaises(UserError):
            res.with_user(self.gm).action_approve_acc()  # made this version
        res.with_user(self.acc).action_approve_acc()
        self.assertEqual(res.state, "confirmed")

    def test_same_person_cannot_give_both_approvals(self):
        res = self._ta_booking()
        res.with_user(self.rso).action_submit()
        res.with_user(self.gm).action_approve_fom()
        with self.assertRaises(UserError):
            res.with_user(self.gm).action_approve_acc()
        res.with_user(self.gm2).action_approve_acc()
        self.assertEqual(res.state, "confirmed")

    def test_any_amendment_resets_both_approvals(self):
        res = self._ta_booking()
        res.with_user(self.rso).action_submit()
        res.with_user(self.fom).action_approve_fom()
        res.with_user(self.acc).action_approve_acc()
        self.assertEqual(res.state, "confirmed")
        # change one night's meal plan from the booking form
        line = res.line_ids[0]
        res.with_user(self.rso).write({
            "amendment_reason": "Agent asked for half board on the first night",
            "line_ids": [Command.update(line.id, {"meal_plan_id": self.hb.id, "rate_input": 140.0})],
        })
        self.assertEqual((res.state, res.fom_state, res.acc_state, res.version), ("tentative", "pending", "pending", 2))
        self.assertEqual(len(res.amendment_ids), 1)
        self.assertEqual(res.amendment_ids.reason, "Agent asked for half board on the first night")
        self.assertIn("HB", res.amendment_ids.changes)
        self.assertEqual(res.version_user_id, self.rso)
        # changing the rooms allocated is an amendment too (owner's answer 2026-12-07)
        res.with_user(self.fom).action_approve_fom()
        res.with_user(self.acc).action_approve_acc()
        res.with_user(self.rso).write({"room_ids": [Command.link(self.env.ref("cassandra_hotel.room_201").id)]})
        self.assertEqual((res.state, res.version), ("tentative", 3))
        # a child added later as well
        res.with_user(self.fom).action_approve_fom()
        self.env["hms.reservation.child"].with_user(self.rso).create({"reservation_id": res.id, "age": 4})
        self.assertEqual((res.fom_state, res.version), ("pending", 4))
        # a note is not an amendment
        res.with_user(self.rso).write({"note": "Late arrival"})
        self.assertEqual(res.version, 4)

    def test_return_for_correction(self):
        res = self._ta_booking()
        res.with_user(self.rso).action_submit()
        res.with_user(self.fom).action_approve_fom()
        with self.assertRaises(UserError):
            res.with_user(self.fom).action_return("wrong")
        wizard = self.env["hms.reservation.return.wizard"].with_user(self.acc).create(
            {"reservation_ids": [Command.set(res.ids)], "reason": "Agent credit limit exceeded"})
        wizard.action_confirm()
        self.assertEqual(res.acc_state, "returned")
        with self.assertRaises(UserError):
            res.with_user(self.acc).action_approve_acc()
        res.with_user(self.rso).write({"credit_terms": "prepaid", "amendment_reason": "Agent will prepay"})
        self.assertEqual((res.fom_state, res.acc_state, res.version), ("pending", "pending", 2))
        self.assertFalse(res.return_reason)

    def test_missing_contract_rate_blocks_approval(self):
        res = self._ta_booking(arrival_date=date(2027, 1, 9), departure_date=date(2027, 1, 12))
        res.line_ids.unlink()
        res.write({"line_ids": [Command.create({"date": date(2027, 1, 9), "category_id": self.open.id,
                                                "meal_plan_id": self.bb.id, "occupancy": "dbl", "rooms": 1})]})
        res.action_fill_nights()
        no_rate = res.line_ids.filtered(lambda l: l.date == date(2027, 1, 11))
        self.assertEqual(no_rate.rate, 0.0)
        self.assertIn("No approved contract", no_rate.rate_source)
        with self.assertRaises(UserError):
            res.with_user(self.rso).action_submit()
        no_rate.rate_input = 130.0
        self.assertEqual(no_rate.rate_source, "Manual rate: FOM checks it at approval")
        res.with_user(self.rso).action_submit()
        self.assertEqual(res.state, "tentative")

    def test_reload_rates_after_contract_approval(self):
        res = self._ta_booking(arrival_date=date(2027, 2, 1), departure_date=date(2027, 2, 3), tour_no="WT-9")
        self.assertEqual(res.line_ids.mapped("rate"), [0.0, 0.0])
        c = self.env["hms.agent.contract"].with_user(self.fom).create({
            "partner_id": self.agent.id, "category_id": self.open.id, "currency_id": self.usd.id,
            "date_from": date(2027, 2, 1), "date_to": date(2027, 2, 28),
            "rate_ids": [Command.create({"occupancy": "dbl", "meal_plan_id": self.bb.id, "rate": 88.0})]})
        c.action_submit()
        c.with_user(self.gm).action_approve()
        res.action_reload_rates()
        self.assertEqual(res.line_ids.mapped("rate"), [88.0, 88.0])

    def test_ota_booking_rules(self):
        Res = self.env["hms.reservation"].with_user(self.rso)
        room = self.env.ref("cassandra_hotel.room_112")  # pool view
        vals = {
            "source": "ota", "partner_id": self.ota.id, "tour_no": "BDC-778899",
            "guest_name": "A. Perera", "country_id": self.lk.id,
            "arrival_date": date(2026, 12, 24), "departure_date": date(2026, 12, 26),
            "line_ids": [Command.create({"date": date(2026, 12, 24 + i), "category_id": self.dpv.id,
                                         "meal_plan_id": self.bb.id, "occupancy": "dbl", "rooms": 1,
                                         "rate_input": 12980.0}) for i in range(2)],
            "no_voucher": True, "no_voucher_reason": "Booking.com extranet only",
        }
        res = Res.create(vals)
        # gross 12,980 includes 10% SC and 18% VAT: net = 12,980 / 1.298 = 10,000
        self.assertAlmostEqual(res.line_ids[0].rate, 10000.0)
        self.assertAlmostEqual(res.amount_total, 25960.0)
        with self.assertRaises(UserError):
            res.action_submit()  # room must be allocated at booking
        res.room_ids = [Command.link(room.id)]
        self.assertTrue(res.do_not_move)
        res.action_submit()
        # the same room cannot be sold twice
        with self.assertRaises(ValidationError):
            Res.create(dict(vals, tour_no="BDC-1", room_ids=[Command.link(room.id)]))
        # the Tour No is unique (enforced by the database)
        with self.assertRaises(IntegrityError), mute_logger("odoo.sql_db"), self.cr.savepoint():
            Res.create(dict(vals, room_ids=False))

    def test_children_and_extra_beds(self):
        Res = self.env["hms.reservation"].with_user(self.rso)
        res = Res.create({
            "source": "walkin", "guest_name": "Silva family", "country_id": self.lk.id,
            "arrival_date": date(2026, 12, 24), "departure_date": date(2026, 12, 25),
            "line_ids": [Command.create({"date": date(2026, 12, 24), "category_id": self.dgv.id,
                                         "meal_plan_id": self.hb.id, "occupancy": "dbl", "rooms": 1})],
            "child_ids": [Command.create({"age": 4}), Command.create({"age": 8})],
            "extra_beds": 1,
        })
        line = res.line_ids
        self.assertEqual(line.rate, 30000.0 + 6000.0)  # rack rate + HB supplement
        self.assertEqual(line.rate_source, "Rack rate")
        # 4 years: free; 8 years: 50% of one adult's share (36,000 / 2 adults)
        self.assertAlmostEqual(res.amount_children, 9000.0)
        self.assertAlmostEqual(res.amount_extra_beds, 7500.0)
        self.assertEqual(sorted(res.child_ids.mapped("price_band")), ["50% sharing", "Free"])

    def test_open_category_only_for_agents(self):
        res = self.env["hms.reservation"].with_user(self.rso).create({
            "source": "walkin", "guest_name": "X", "country_id": self.lk.id,
            "arrival_date": date(2026, 12, 24), "departure_date": date(2026, 12, 25),
            "line_ids": [Command.create({"date": date(2026, 12, 24), "category_id": self.open.id,
                                         "meal_plan_id": self.bb.id, "rate_input": 1000.0})],
        })
        with self.assertRaises(UserError):
            res.action_submit()

    def test_partner_must_match_source(self):
        with self.assertRaises(ValidationError):
            self._ta_booking(partner_id=self.ota.id)
