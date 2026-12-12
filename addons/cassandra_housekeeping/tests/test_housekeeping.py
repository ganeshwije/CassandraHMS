from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestHousekeeping(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rso = new_test_user(cls.env, "hk_rso", groups="cassandra_hotel.group_hms_reservation")
        cls.fom = new_test_user(cls.env, "hk_fom", groups="cassandra_hotel.group_hms_fom")
        cls.sup = new_test_user(cls.env, "hk_sup", groups="cassandra_hotel.group_hms_hk_supervisor")
        cls.room = cls.env.ref("cassandra_hotel.room_221")

    def test_only_housekeeping_changes_status(self):
        for user in (self.rso, self.fom):
            with self.assertRaises(AccessError):
                self.room.with_user(user).write({"hk_status": "vd"})
        self.room.with_user(self.sup).write({"hk_status": "vd"})
        self.assertEqual(self.room.hk_status, "vd")
        self.assertFalse(self.room.hk_ready)
        self.assertEqual(self.room.hk_changed_by, self.sup)

    def test_reason_required_and_history(self):
        room = self.room.with_user(self.sup)
        with self.assertRaises(UserError):
            room.write({"hk_status": "ooo"})
        room.write({"hk_status": "ooo", "hk_reason": "AC unit replacement"})
        room.write({"hk_status": "ins"})
        self.assertTrue(room.hk_ready)
        self.assertFalse(room.hk_reason)
        log = self.env["hms.room.status.log"].search([("room_id", "=", room.id)])
        self.assertEqual(log.mapped("new_status"), ["ins", "ooo"])
        self.assertEqual(log[1].reason, "AC unit replacement")

    def test_bulk_wizard(self):
        rooms = self.env.ref("cassandra_hotel.room_201") | self.env.ref("cassandra_hotel.room_202")
        wizard = self.env["hms.room.status.wizard"].with_user(self.sup).create(
            {"room_ids": [Command.set(rooms.ids)], "hk_status": "uc"})
        wizard.action_apply()
        self.assertEqual(set(rooms.mapped("hk_status")), {"uc"})
