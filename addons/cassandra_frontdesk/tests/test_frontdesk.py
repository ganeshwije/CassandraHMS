import base64
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, TransactionCase, new_test_user, tagged

from ..models import mrz

ARR = date(2027, 3, 10)


@tagged("post_install", "-at_install")
class TestFrontDesk(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.rso = new_test_user(env, "fd_rso", groups="cassandra_hotel.group_hms_reservation")
        cls.rcp = new_test_user(env, "fd_rcp", groups="cassandra_frontdesk.group_hms_receptionist")
        cls.fom = new_test_user(env, "fd_fom", groups="cassandra_hotel.group_hms_fom")
        cls.acc = new_test_user(env, "fd_acc", groups="cassandra_hotel.group_hms_accountant")
        cls.gm = new_test_user(env, "fd_gm", groups="cassandra_hotel.group_hms_gm")
        cls.sup = new_test_user(env, "fd_sup", groups="cassandra_hotel.group_hms_hk_supervisor")
        cls.staff = new_test_user(env, "fd_staff", groups="cassandra_hotel.group_hms_user")
        cls.dgv = env.ref("cassandra_hotel.category_dgv")
        cls.bb = env.ref("cassandra_hotel.meal_plan_bb")
        cls.r201 = env.ref("cassandra_hotel.room_201")
        cls.r202 = env.ref("cassandra_hotel.room_202")
        cls.company = env.company
        cls.company.hms_business_date = ARR
        cls.mrz = mrz.make("SCHMIDT", "ANNA MARIA", "C01X00T47", "D<<", "850214", "F", "310709")

    def _booking(self, nights=3):
        res = self.env["hms.reservation"].with_user(self.rso).create({
            "source": "walkin", "guest_name": "Anna Schmidt", "country_id": self.env.ref("base.de").id,
            "arrival_date": ARR, "departure_date": ARR + relativedelta(days=nights),
            "line_ids": [Command.create({"date": ARR + relativedelta(days=i), "category_id": self.dgv.id,
                                         "meal_plan_id": self.bb.id, "rooms": 1, "rate_input": 30000})
                         for i in range(nights)],
        })
        return res

    def _approve(self, res):
        res.with_user(self.rso).action_submit()
        res.with_user(self.fom).action_approve_fom()
        res.with_user(self.acc).action_approve_acc()
        self.assertEqual(res.state, "confirmed")

    def _ready(self, room, status="vc"):
        room.with_user(self.sup).write({"hk_status": status})

    def _wizard(self, res, **vals):
        action = res.with_user(self.rcp).action_open_checkin_wizard()
        form = Form(self.env["hms.checkin.wizard"].with_user(self.rcp).with_context(action["context"]))
        form.mrz_text = self.mrz
        cards = vals.pop("cards", "1001, 1002")
        for key, value in vals.items():
            setattr(form, key, value)
        for i in range(len(form.key_line_ids)):
            with form.key_line_ids.edit(i) as line:
                line.card_numbers = cards
        return form.save()

    def test_mrz_parse_and_check_digits(self):
        data = mrz.parse(self.mrz, ARR)
        self.assertTrue(data["valid"])
        self.assertEqual((data["surname"], data["given_names"], data["number"]), ("SCHMIDT", "ANNA MARIA", "C01X00T47"))
        self.assertEqual(data["birth_date"], date(1985, 2, 14))
        self.assertEqual(data["expiry"], date(2031, 7, 9))
        tampered = self.mrz[:-3] + ("1" if self.mrz[-3] != "1" else "2") + self.mrz[-2:]
        self.assertFalse(mrz.parse(tampered, ARR)["valid"])
        self.assertIn("error", mrz.parse("P<GBRSMITH", ARR))

    def test_check_in_rules_and_passport_scan(self):
        res = self._booking()
        self.assertTrue(any("approval" in p for p in res._hms_checkin_problems()))
        self._approve(res)
        Res = self.env["hms.reservation"]
        self.assertIn(res, Res.search([("is_arrival_today", "=", True)]))
        self.assertNotIn(res, Res.search([("is_departure_today", "=", True)]))
        self.assertTrue(any("Allocate" in p for p in res._hms_checkin_problems()))
        self._ready(self.r201, "vd")
        res.with_user(self.rso).hms_assign_room(self.r201.id)
        self._approve_again_if_needed(res)
        wiz = self._wizard(res, guarantee="deposit")
        self.assertIn("Ready", wiz.problems)
        self.assertTrue(self.r201.hms_rush, "housekeeping is asked to rush the room")
        with self.assertRaises(UserError):
            wiz.action_check_in()
        self._ready(self.r201)
        self.assertFalse(self.r201.hms_rush)
        wiz = self._wizard(res, guarantee="deposit", passport_photo=base64.b64encode(b"\xff\xd8 jpeg"))
        self.assertEqual(wiz.country_id, self.env.ref("base.de"))
        self.assertEqual(wiz.reg_name, "Anna Maria Schmidt")
        self.assertTrue(wiz.mrz_valid)
        with self.assertRaises(UserError):  # pays on departure: needs a guarantee
            res.with_user(self.rcp)._hms_do_checkin([], {}, False)
        wiz.action_check_in()
        self.assertEqual(res.state, "in_house")
        self.assertEqual(self.r201.hk_status, "oc")
        self.assertEqual(res.active_key_count, 2)
        reg = res.registration_ids
        self.assertEqual((reg.id_number, reg.has_copy), ("C01X00T47", True))
        self.assertEqual(reg.sudo().access_ids.action, "captured")

    def _approve_again_if_needed(self, res):
        if res.state != "confirmed":
            res.with_user(self.fom).action_approve_fom() if res.fom_state == "pending" else None
            res.with_user(self.acc).action_approve_acc()

    def _checked_in(self):
        res = self._booking()
        self._ready(self.r201)
        self._approve(res)
        res.with_user(self.fom).hms_assign_room(self.r201.id)
        self._approve_again_if_needed(res)
        wiz = self._wizard(res, guarantee="deposit")
        wiz.action_check_in()
        return res

    def test_move_in_house_and_early_check_out(self):
        res = self._checked_in()
        self._ready(self.r202)
        res.with_user(self.fom).hms_assign_room(self.r202.id, self.r201.id, "Noisy neighbours")
        self.assertEqual(res.state, "in_house", "moves in house do not send the booking back for approval")
        self.assertEqual(self.r201.hk_status, "vd")
        self.assertEqual(self.r202.hk_status, "oc")
        keys = res.key_card_ids
        self.assertEqual(set(keys.filtered(lambda k: k.state == "moved").room_id.ids), {self.r201.id})
        self.assertFalse(keys.filtered(lambda k: k.state == "active"), "new cards are made in the lock program")
        with self.assertRaises(UserError):  # card 1001 was cancelled, but 1001 cannot go to a room not on the booking
            res.with_user(self.rcp).action_record_keys(self.r201.id, "1001")
        res.with_user(self.rcp).action_record_keys(self.r202.id, "2001, 2002")
        self.assertEqual(res.active_key_count, 2)
        other = self._booking()
        with self.assertRaises(UserError):  # an active card cannot be recorded twice
            self.env["hms.key.card"].sudo().create({"reservation_id": other.id, "room_id": self.r201.id, "card_number": "2001"})
        wiz = self.env["hms.key.wizard"].with_user(self.rcp).with_context(default_reservation_id=res.id).create(
            {"mode": "lost", "card_numbers": "2003"})
        self.assertEqual(wiz.room_id, self.r202)
        wiz.action_apply()
        self.assertEqual(len(res.key_card_ids.filtered(lambda k: k.state == "lost")), 2)
        self.assertEqual(res.key_card_ids.filtered(lambda k: k.state == "active").card_number, "2003")
        with self.assertRaises(UserError):
            res.with_user(self.rso).action_cancel()
        # leaves after one night
        self.company.hms_business_date = ARR + relativedelta(days=1)
        res.with_user(self.rcp).action_check_out()
        self.assertEqual(res.state, "checked_out")
        self.assertEqual(res.departure_date, ARR + relativedelta(days=1))
        self.assertEqual(len(res.line_ids), 1)
        self.assertEqual(self.r202.hk_status, "vd")
        self.assertFalse(res.key_card_ids.filtered(lambda k: k.state == "active"))
        with self.assertRaises(UserError):
            res.with_user(self.fom).hms_assign_room(self.r201.id, self.r202.id, "x")

    def test_passport_copy_access_and_retention(self):
        res = self._checked_in()
        reg = res.registration_ids
        reg.sudo().write({"passport_copy": base64.b64encode(b"jpeg"), "has_copy": True})
        with self.assertRaises(AccessError):
            reg.with_user(self.staff).read(["passport_copy"])
        reg.with_user(self.rcp).action_view_copy()
        self.assertIn("viewed", reg.sudo().access_ids.mapped("action"))
        with self.assertRaises(AccessError):
            reg.with_user(self.rcp).action_delete_copy()
        self.company.hms_business_date = ARR + relativedelta(days=3)
        res.with_user(self.rcp).action_check_out()
        self.assertEqual(reg.delete_after, ARR + relativedelta(days=3, months=6))
        self.assertEqual(self.env["hms.guest.registration"]._cron_passport_retention(), 0)
        reg.sudo().checkout_date  # stored related
        res.sudo().checked_out_date = ARR - relativedelta(months=7)
        self.assertEqual(self.env["hms.guest.registration"]._cron_passport_retention(), 1)
        self.assertFalse(reg.has_copy)
        self.assertFalse(reg.sudo().passport_copy)
        self.assertEqual(reg.id_number, "C01X00T47", "the number stays on the card")

    def test_strict_ready_rule_for_same_day_allocation(self):
        res = self._booking()
        self._ready(self.r201, "vd")
        res.with_user(self.rso).hms_assign_room(self.r201.id)  # allowed: rule off
        self.company.hms_ready_strict = True
        other = self._booking()
        self._ready(self.r202, "od")
        with self.assertRaises(UserError):
            other.with_user(self.rso).hms_assign_room(self.r202.id)
