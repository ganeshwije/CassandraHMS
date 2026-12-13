from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged

ARR = date(2027, 4, 5)


@tagged("post_install", "-at_install")
class TestFolio(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.rso = new_test_user(env, "fo_rso", groups="cassandra_hotel.group_hms_reservation")
        cls.rcp = new_test_user(env, "fo_rcp", groups="cassandra_frontdesk.group_hms_receptionist")
        cls.csh = new_test_user(env, "fo_csh", groups="cassandra_folio.group_hms_cashier")
        cls.fom = new_test_user(env, "fo_fom", groups="cassandra_hotel.group_hms_fom")
        cls.acc = new_test_user(env, "fo_acc", groups="cassandra_hotel.group_hms_accountant")
        cls.gm = new_test_user(env, "fo_gm", groups="cassandra_hotel.group_hms_gm")
        cls.dgv = env.ref("cassandra_hotel.category_dgv")
        cls.bb = env.ref("cassandra_hotel.meal_plan_bb")
        cls.company = env.company
        cls.company.hms_business_date = ARR
        cls.corp = env["res.partner"].create({"name": "Lanka Tea Board", "hms_partner_type": "corporate", "is_company": True})

    def _in_house(self, room_ref="cassandra_hotel.room_211", nights=2, **kw):
        vals = {
            "source": "walkin", "guest_name": "Ravi Perera", "country_id": self.env.ref("base.lk").id,
            "arrival_date": ARR, "departure_date": ARR + relativedelta(days=nights),
            "line_ids": [Command.create({"date": ARR + relativedelta(days=i), "category_id": self.dgv.id,
                                         "meal_plan_id": self.bb.id, "rooms": 1, "rate_input": 25960})
                         for i in range(nights)],
        }
        vals.update(kw)
        res = self.env["hms.reservation"].with_user(self.rso).create(vals)
        res.with_user(self.rso).action_submit()
        res.with_user(self.fom).action_approve_fom()
        res.with_user(self.acc).action_approve_acc()
        res.with_user(self.fom).hms_assign_room(self.env.ref(room_ref).id)
        if res.state != "confirmed":
            res.with_user(self.acc).action_approve_acc()
        res.with_user(self.csh).action_take_payment("cash", 10000, kind="deposit")
        wiz = self.env["hms.checkin.wizard"].with_user(self.rcp).with_context(default_reservation_id=res.id).create(
            {"id_type": "nic", "id_number": "198512345678", "country_id": self.env.ref("base.lk").id})
        self.assertFalse(wiz.needs_guarantee, "the deposit is the guarantee")
        wiz.key_line_ids.card_numbers = "C-" + self.env.ref(room_ref).name
        wiz.action_check_in()
        self.assertEqual(res.state, "in_house")
        return res

    def test_guest_bill_charges_discount_void_and_checkout(self):
        res = self._in_house()
        laundry = res.with_user(self.rcp).action_post_charge("laundry", "Laundry · 4 pcs", 1800)
        self.assertAlmostEqual(laundry.sc, 180)
        self.assertAlmostEqual(laundry.vat, 356.4)
        with self.assertRaises(UserError):
            res.with_user(self.rcp).action_discount(500, "Repeat guest")
        res.with_user(self.fom).action_discount(1000, "Repeat guest")
        res.with_user(self.fom).action_void_line(laundry.id, "Posted to the wrong room")
        self.assertTrue(laundry.voided)
        with self.assertRaises(UserError):
            laundry.with_user(self.fom).write({"net": 1})
        with self.assertRaises(UserError):
            laundry.sudo().unlink()
        with self.assertRaises(UserError):  # check-out without settling
            res.with_user(self.rcp).action_check_out()

        self.company.hms_business_date = ARR + relativedelta(days=2)
        with self.assertRaises(UserError):  # the receptionist does not take money
            res.with_user(self.rcp).hms_settle_and_check_out("card")
        invoices = res.with_user(self.csh).hms_settle_and_check_out("card")
        self.assertEqual(res.state, "checked_out")
        nights = res.folio_line_ids.filtered("night")
        self.assertEqual(len(nights), 2)
        self.assertAlmostEqual(sum(nights.mapped("net")), 40000.0, places=2)  # 25,960 gross = 20,000 net
        self.assertEqual(len(invoices), 1)
        self.assertEqual(invoices.partner_id.name, "Ravi Perera")
        self.assertAlmostEqual(invoices.amount_total, res.window_a_total, places=2)
        self.assertIn(invoices.payment_state, ("paid", "in_payment"))
        self.assertAlmostEqual(res.folio_balance, 0.0, places=2)
        self.assertEqual(self.env.ref("cassandra_hotel.room_211").hk_status, "vd")
        # the sales report sees it
        wiz = self.env["hms.sales.report.wizard"].create({"date_from": ARR, "date_to": ARR + relativedelta(days=3)}) \
            if "hms.sales.report.wizard" in self.env else None
        if wiz:
            self.assertAlmostEqual(wiz._sales_data()["totals"]["total"], invoices.amount_total, places=2)

    def test_split_bill_agent_in_booking_currency(self):
        usd = self.env.ref("base.USD")
        usd.active = True
        res = self._in_house("cassandra_hotel.room_212", source="corporate", partner_id=self.corp.id,
                             currency_id=usd.id, fx_rate=300.0,
                             line_ids=[Command.create({"date": ARR + relativedelta(days=i), "category_id": self.dgv.id,
                                                       "meal_plan_id": self.bb.id, "rooms": 1, "rate_input": 129.8})
                                       for i in range(2)])
        res.with_user(self.rcp).write({"route_to_agent": True})
        res.with_user(self.rcp).action_post_charge("bar", "Bar", 5000)
        self.corp.credit_limit = 1000
        self.company.hms_business_date = ARR + relativedelta(days=2)
        with self.assertRaises(UserError):
            res.with_user(self.csh).hms_settle_and_check_out("cash")
        invoices = res.with_user(self.gm).hms_settle_and_check_out("cash")
        agent_inv = invoices.filtered(lambda m: m.partner_id == self.corp)
        guest_inv = invoices - agent_inv
        self.assertEqual(agent_inv.currency_id, usd)
        self.assertAlmostEqual(agent_inv.amount_untaxed, 200.0, places=2)
        self.assertAlmostEqual(agent_inv.amount_total, 259.6, places=2)
        self.assertEqual(agent_inv.payment_state, "not_paid", "the agent pays later (city ledger)")
        self.assertAlmostEqual(guest_inv.amount_untaxed, 5000.0, places=2)
        self.assertIn(guest_inv.payment_state, ("paid", "in_payment"))
        # the deposit 10,000 was more than the bar bill: change refunded
        self.assertTrue(res.folio_payment_ids.filtered(lambda p: p.kind == "refund"))

    def test_cashier_shift_blind_count_and_check(self):
        res = self._in_house()
        shift = self.env["hms.cashier.shift"].with_user(self.csh)._hms_current(auto_open=False)
        self.assertTrue(shift, "the first payment opened a shift")
        self.assertEqual(shift.payment_ids.amount, 10000)
        res.with_user(self.csh).action_take_payment("cash_usd", 6000, foreign_amount=20)
        self.assertFalse(shift.with_user(self.csh).show_expected, "blind count")
        with self.assertRaises(UserError):
            shift.with_user(self.csh).action_close(9000, 20, 0, 0)
        shift.with_user(self.csh).action_close(9000, 20, 0, 0, "Gave change from the wrong drawer")
        self.assertAlmostEqual(shift.difference, -1000)
        with self.assertRaises(UserError):
            shift.with_user(self.csh).action_verify()
        shift.with_user(self.acc).action_verify()
        self.assertEqual(shift.state, "verified")
        self.assertEqual(shift.sudo().move_id.state, "posted")

    def test_front_office_can_open_the_screens(self):
        """Every field on the booking, folio and shift screens is readable by front office roles."""
        res = self._in_house()
        res.with_user(self.rcp).action_post_charge("minibar", "Minibar", 900)
        shift = self.env["hms.cashier.shift"].search([], limit=1)
        for user in (self.rcp, self.csh, self.rso):
            for record in (res, shift, res.folio_line_ids[:1], res.folio_payment_ids[:1]):
                Model = self.env[record._name].with_user(user)
                for vtype in ("form", "list"):
                    views = Model.get_views([(False, vtype)])
                    names = [f for f in views["models"][record._name]["fields"] if f in Model._fields]
                    record.with_user(user).read(names)
