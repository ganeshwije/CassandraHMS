import base64
from datetime import datetime, timedelta

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tools import file_open


@tagged("post_install", "-at_install")
class TestWebsiteContent(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.today = cls.company._hms_today()
        cls.editor = new_test_user(cls.env, "web_editor", groups="cassandra_website.group_hms_web_editor")
        cls.clerk = new_test_user(cls.env, "web_clerk", groups="cassandra_hotel.group_hms_user")
        with file_open("cassandra_website/static/img/bar.jpg", "rb") as f:
            cls.photo = base64.b64encode(f.read())
        cls.Post = cls.env["hms.web.post"]

    def _content(self):
        response = self.url_open("/api/site/content")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        return data

    def test_seeded_content_is_served(self):
        data = self._content()
        self.assertEqual(data["site"]["phone"], "+94 66 493 3636")
        self.assertTrue(data["site"]["hero_image"])
        codes = [r["code"] for r in data["rooms"]]
        self.assertEqual(codes, ["DGV", "DPV", "SBD", "JS", "DRV", "S"])
        dgv = data["rooms"][0]
        cat = self.env.ref("cassandra_hotel.category_dgv")
        bb = self.company.hms_web_meal_plan_id
        factor = (1 + self.company.hms_service_charge / 100) * (1 + self.company.hms_vat / 100)
        self.assertAlmostEqual(dgv["from_rate"], self.company.currency_id.round((cat.rack_rate + bb.supplement) * factor))
        self.assertEqual(len(data["gallery"]), 10)
        image = self.url_open(dgv["image"])
        self.assertEqual(image.status_code, 200)
        self.assertTrue(image.headers["Content-Type"].startswith("image/"))

    def test_only_live_posts_are_public(self):
        Post = self.Post.with_user(self.editor)
        live = Post.create({"name": "Live news", "summary": "On now", "image": self.photo, "is_published": True})
        draft = Post.create({"name": "Draft news", "summary": "Not yet", "image": self.photo})
        later = Post.create({"name": "Later", "summary": "Next week", "is_published": True,
                             "publish_date": self.today + timedelta(days=7)})
        past_event = Post.create({"name": "Old event", "kind": "event", "summary": "Was fun", "is_published": True,
                                  "publish_date": self.today - timedelta(days=10),
                                  "event_start": datetime.combine(self.today - timedelta(days=2), datetime.min.time())})
        next_event = Post.create({"name": "Lantern night", "kind": "event", "summary": "By the pool",
                                  "is_published": True, "location": "Poolside", "body": "<p>Music <script>x</script></p>",
                                  "event_start": datetime.combine(self.today + timedelta(days=3), datetime.min.time())})
        expired = Post.create({"name": "Old offer", "kind": "offer", "summary": "Gone", "is_published": True,
                               "publish_date": self.today - timedelta(days=5),
                               "unpublish_date": self.today - timedelta(days=1)})
        self.assertEqual(live.status, "live")
        self.assertEqual(draft.status, "draft")
        self.assertEqual(later.status, "scheduled")
        self.assertEqual(past_event.status, "ended")
        self.assertEqual(expired.status, "ended")

        titles = [p["title"] for p in self._content()["posts"]]
        self.assertIn("Live news", titles)
        self.assertIn("Lantern night", titles)
        for hidden in ("Draft news", "Later", "Old event", "Old offer"):
            self.assertNotIn(hidden, titles)
        event = next(p for p in self._content()["posts"] if p["title"] == "Lantern night")
        self.assertEqual(event["location"], "Poolside")
        self.assertNotIn("<script", event["body"])

        live_img = next(p for p in self._content()["posts"] if p["title"] == "Live news")["image"]
        self.assertEqual(self.url_open(live_img).status_code, 200)
        draft_img = live_img.replace(f"/post/{live.id}/", f"/post/{draft.id}/")
        self.assertEqual(self.url_open(draft_img).status_code, 404)

    def test_banner_and_texts(self):
        site = self.env["hms.web.site"]._for_company(self.company).with_user(self.editor)
        site.write({"headline": "Festive season at Cassandra", "banner": "New Year packages now open",
                    "banner_until": self.today + timedelta(days=1)})
        data = self._content()
        self.assertEqual(data["site"]["headline"], "Festive season at Cassandra")
        self.assertEqual(data["site"]["banner"]["text"], "New Year packages now open")
        site.banner_until = self.today - timedelta(days=1)
        self.assertIsNone(self._content()["site"]["banner"])

    def test_hidden_room_and_validation(self):
        self.env.ref("cassandra_website.web_room_s").with_user(self.editor).is_published = False
        self.assertNotIn("S", [r["code"] for r in self._content()["rooms"]])
        with self.assertRaises(ValidationError):
            self.Post.create({"name": "No date", "kind": "event", "summary": "x"})
        with self.assertRaises(ValidationError):
            self.Post.create({"name": "Long", "summary": "x" * 301})

    def test_access(self):
        with self.assertRaises(AccessError):
            self.Post.with_user(self.clerk).create({"name": "Nope", "summary": "x"})
        with self.assertRaises(AccessError):
            self.env.ref("cassandra_hotel.category_dgv").with_user(self.editor).rack_rate = 1
        room = self.env.ref("cassandra_website.web_room_dgv")
        with self.assertRaises(AccessError):
            room.with_user(self.editor).rack_rate = 1
        self.assertFalse(room.with_user(self.editor).can_edit_rate)
        self.assertTrue(self.env.ref("cassandra_hotel.group_hms_gm").all_implied_ids
                        & self.env.ref("cassandra_website.group_hms_web_editor"))

    def test_rate_from_the_website_panel_is_the_hms_rate(self):
        manager = new_test_user(self.env, "web_rates", groups="cassandra_website.group_hms_web_rates")
        room = self.env.ref("cassandra_website.web_room_drv").with_user(manager)
        self.assertTrue(room.can_edit_rate)
        room.rack_rate = 41000
        cat = self.env.ref("cassandra_hotel.category_drv")
        self.assertEqual(cat.rack_rate, 41000)
        self.assertEqual(room.rate_changed_by, manager)
        factor = (1 + self.company.hms_service_charge / 100) * (1 + self.company.hms_vat / 100)
        expected = self.company.currency_id.round((41000 + self.company.hms_web_meal_plan_id.supplement) * factor)
        self.assertAlmostEqual(room.guest_price, expected)
        drv = next(r for r in self._content()["rooms"] if r["code"] == "DRV")
        self.assertAlmostEqual(drv["from_rate"], expected)
        arrival = self.today + timedelta(days=30)
        offers = self.env["hms.reservation"].hms_web_availability(arrival, arrival + timedelta(days=1), 2)
        quoted = next(o for o in offers["room_types"] if o["code"] == "DRV")
        self.assertAlmostEqual(quoted["nightly_rate"], expected)
        with self.assertRaises(ValidationError):
            room.rack_rate = -5
        self.assertTrue(self.env.ref("cassandra_hotel.group_hms_gm").all_implied_ids
                        & self.env.ref("cassandra_website.group_hms_web_rates"))
