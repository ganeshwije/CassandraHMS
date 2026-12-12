from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHotelMaster(TransactionCase):
    def test_real_room_list(self):
        rooms = self.env["hms.room"].search([])
        self.assertEqual(len(rooms), 45)
        counts = {c.code: c.room_count for c in self.env["hms.room.category"].search([])}
        self.assertEqual(
            counts, {"DGV": 24, "DPV": 12, "DRV": 5, "SBD": 2, "JS": 1, "S": 1, "OPEN": 0}
        )
        self.assertFalse(rooms.filtered(lambda r: r.name.endswith("13")), "No x13 rooms")
        self.assertEqual(len(self.env["hms.building"].search([])), 4)

    def test_open_category_has_no_rooms(self):
        room = self.env.ref("cassandra_hotel.room_201")
        with self.assertRaises(ValidationError):
            room.category_id = self.env.ref("cassandra_hotel.category_open")

    def test_company_setup(self):
        company = self.env.ref("base.main_company")
        self.assertEqual(company.currency_id, self.env.ref("base.LKR"))
        self.assertEqual(company.hms_service_charge, 10.0)
        self.assertEqual(company.hms_vat, 18.0)

    def test_no_public_signup(self):
        self.assertEqual(self.env["ir.config_parameter"].get_param("auth_signup.invitation_scope"), "b2b")
