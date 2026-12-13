import json
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.cassandra_booking_api.controllers import main as api
from odoo.addons.cassandra_booking_api.models.booking import BookingError


@tagged("post_install", "-at_install")
class TestBookingApi(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.today = cls.company._hms_today()
        cls.arrival = cls.today + timedelta(days=20)
        cls.departure = cls.arrival + timedelta(days=3)
        cls.Res = cls.env["hms.reservation"]
        cls.fom = new_test_user(cls.env, "web_fom", groups="cassandra_hotel.group_hms_fom")
        cls.acc = new_test_user(cls.env, "web_acc", groups="cassandra_hotel.group_hms_accountant")

    def setUp(self):
        super().setUp()
        api._hits.clear()

    def _payload(self, **kw):
        data = {"room_type": "DGV", "arrival": str(self.arrival), "departure": str(self.departure), "adults": 2,
                "children": [4], "name": "Anna Müller", "email": "anna@example.com", "phone": "+49 151 234567",
                "country": "DE", "airport_transfer": True, "notes": "Late arrival, about 22:00"}
        data.update(kw)
        return data

    def test_availability(self):
        result = self.Res.hms_web_availability(self.arrival, self.departure, 2, 0)
        codes = [o["code"] for o in result["room_types"]]
        self.assertIn("DGV", codes)
        self.assertNotIn("OPEN", codes)
        dgv = next(o for o in result["room_types"] if o["code"] == "DGV")
        cat = self.env.ref("cassandra_hotel.category_dgv")
        bb = self.company.hms_web_meal_plan_id
        expected = self.company.currency_id.round((cat.rack_rate + bb.supplement) * 1.1 * 1.18)
        self.assertAlmostEqual(dgv["nightly_rate"], expected)
        self.assertAlmostEqual(dgv["total"], expected * 3)
        with self.assertRaises(BookingError):
            self.Res.hms_web_availability(self.today - timedelta(days=1), self.today, 2)
        with self.assertRaises(BookingError):
            self.Res.hms_web_availability(self.arrival, self.arrival, 2)

    def test_request_creates_a_draft_and_confirmation_emails_the_guest(self):
        before = self.Res.hms_web_availability(self.arrival, self.departure, 2)
        left = next(o for o in before["room_types"] if o["code"] == "DGV")["rooms_left"]
        out = self.Res.hms_web_create_request(self._payload())
        res = self.Res.search([("name", "=", out["reference"])])
        self.assertEqual(res.state, "draft")
        self.assertTrue(res.hms_web_request)
        self.assertTrue(res.hms_web_transfer)
        self.assertEqual(res.source, "fit")
        self.assertEqual(len(res.line_ids), 3)
        self.assertEqual(res.child_ids.age, 4)
        self.assertEqual(res.country_id.code, "DE")
        after = self.Res.hms_web_availability(self.arrival, self.departure, 2)
        self.assertEqual(next(o for o in after["room_types"] if o["code"] == "DGV")["rooms_left"], left - 1)
        # the front office allocates a room and both approvals confirm it
        free = self.env["hms.room"].search([("category_id.code", "=", "DGV"), ("hk_status", "not in", ("ooo", "oos", "um"))])
        for room in free:
            try:
                with self.env.cr.savepoint():
                    res.with_user(self.fom).hms_assign_room(room.id)
                break
            except Exception:
                continue
        res.with_user(self.fom).action_submit()
        if res.acc_state != "approved" and res.fom_state != "approved":
            res.with_user(self.fom).action_approve_fom()
        res.with_user(self.acc).action_approve_acc()
        self.assertEqual(res.state, "confirmed")
        self.assertTrue(res.hms_web_confirm_sent)
        mail = self.env["mail.mail"].search([("model", "=", "hms.reservation"), ("res_id", "=", res.id)])
        self.assertIn("anna@example.com", (mail.email_to or "") + ",".join(mail.recipient_ids.mapped("email")))
        self.assertIn(res.name, mail.subject)

    def test_validation(self):
        for bad in ({"email": "not-an-email"}, {"country": "XX"}, {"name": ""}, {"children": [30]},
                    {"room_type": "NOPE"}, {"notes": "card 4242 4242 4242 4242"}, {"website_url": "spam"},
                    {"adults": 0}):
            with self.assertRaises(BookingError, msg=str(bad)):
                self.Res.hms_web_create_request(self._payload(**bad))
        self.company.hms_web_booking = False
        with self.assertRaises(BookingError):
            self.Res.hms_web_availability(self.arrival, self.departure, 2)

    def test_http_routes_and_rate_limit(self):
        url = f"/api/booking/availability?arrival={self.arrival}&departure={self.departure}&adults=2&children=1"
        r = self.url_open(url)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        r = self.url_open(f"/api/booking/availability?arrival=2020-01-01&departure=2020-01-02")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.json()["ok"])
        headers = {"Content-Type": "application/json"}
        r = self.url_open("/api/booking/request", data=json.dumps(self._payload()), headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["reference"])
        r = self.url_open("/api/booking/request", data="{not json", headers=headers)
        self.assertEqual(r.status_code, 400)
        api.LIMITS["request"] = (2, 3600)
        try:
            api._hits.clear()
            codes = [self.url_open("/api/booking/request", data="{}", headers=headers).status_code for _ in range(3)]
        finally:
            api.LIMITS["request"] = (5, 3600)
        self.assertEqual(codes, [400, 400, 429])
