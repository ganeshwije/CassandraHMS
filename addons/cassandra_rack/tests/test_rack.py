from datetime import date

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestRack(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rso = new_test_user(cls.env, "rk_rso", groups="cassandra_hotel.group_hms_reservation")
        cls.sup = new_test_user(cls.env, "rk_sup", groups="cassandra_hotel.group_hms_hk_supervisor")
        cls.dgv = cls.env.ref("cassandra_hotel.category_dgv")
        cls.bb = cls.env.ref("cassandra_hotel.meal_plan_bb")
        cls.lk = cls.env.ref("base.lk")
        cls.Res = cls.env["hms.reservation"].with_user(cls.rso)

    def _walkin(self, name, rooms=1, **kw):
        return self.Res.create(dict({
            "source": "walkin", "guest_name": name, "country_id": self.lk.id,
            "arrival_date": date(2027, 3, 10), "departure_date": date(2027, 3, 12),
            "line_ids": [Command.create({"date": date(2027, 3, 10 + i), "category_id": self.dgv.id,
                                         "meal_plan_id": self.bb.id, "rooms": rooms}) for i in range(2)],
        }, **kw))

    def test_availability_counts(self):
        a = self._walkin("A", rooms=3)
        a.hms_assign_room(self.env.ref("cassandra_hotel.room_201").id)
        self.env.ref("cassandra_hotel.room_202").with_user(self.sup).write({"hk_status": "ooo", "hk_reason": "Leak"})
        cats, data = self.env["hms.reservation"]._hms_availability(date(2027, 3, 10), date(2027, 3, 12))
        night = data[date(2027, 3, 10)]["categories"][self.dgv.id]
        self.assertEqual(night, {"total": 24, "blocked": 1, "allocated": 1, "unallocated": 2})
        last = data[date(2027, 3, 12)]["categories"][self.dgv.id]
        self.assertEqual((last["allocated"], last["unallocated"]), (0, 0), "departure night is free")
        wiz = self.env["hms.availability.wizard"].with_user(self.rso).create(
            {"date_from": date(2027, 3, 10), "date_to": date(2027, 3, 11)})
        wiz.action_compute()
        self.assertEqual(wiz.line_ids[0].available, 45 - 1 - 3)
        with self.assertRaises(UserError):
            wiz.write({"date_to": date(2028, 6, 1)})

    def test_rack_data_and_moves(self):
        a = self._walkin("Alpha")
        r201 = self.env.ref("cassandra_hotel.room_201")
        r202 = self.env.ref("cassandra_hotel.room_202")
        data = self.Res.hms_rack_data("2027-03-09", 7)
        self.assertEqual(len(data["days"]), 7)
        self.assertIn(a.id, [u["id"] for u in data["unassigned"]])
        self.assertEqual(self.Res.hms_rack_drop(a.id, r201.id)["status"], "done")
        data = self.Res.hms_rack_data("2027-03-09", 7)
        row = next(r for r in data["rooms"] if r["id"] == r201.id)
        self.assertEqual(row["bookings"][0]["id"], a.id)
        self.assertNotIn(a.id, [u["id"] for u in data["unassigned"]])
        # a room out of order cannot take guests
        r202.with_user(self.sup).write({"hk_status": "oos", "hk_reason": "Painting"})
        with self.assertRaises(UserError):
            self.Res.hms_rack_drop(a.id, r202.id, r201.id)
        # moving between rooms of the booked category is free for the officer
        r203 = self.env.ref("cassandra_hotel.room_203")
        self.Res.hms_rack_drop(a.id, r203.id, r201.id)
        self.assertEqual(a.room_ids, r203)
        # moving into another category needs the FOM
        r112 = self.env.ref("cassandra_hotel.room_112")
        with self.assertRaises(UserError):
            self.Res.hms_rack_drop(a.id, r112.id, r203.id)
        out = self.Res.hms_rack_drop(a.id, r112.id, r203.id, "Guest asked for pool view")
        self.assertEqual(out["status"], "requested")
        self.assertEqual(a.room_ids, r203)
