from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestBranding(HttpCase):
    def test_login_page_is_branded(self):
        res = self.url_open("/web/login")
        self.assertEqual(res.status_code, 200)
        html = res.text
        self.assertIn("<title>Cassandra HMS</title>", html)
        self.assertIn("cassandra_branding/static/img/favicon.ico", html)
        self.assertNotIn("Powered by", html)
        self.assertNotIn("odoo.com", html)

    def test_paid_modules_hidden_from_apps(self):
        Module = self.env["ir.module.module"]
        Module.create({"name": "cassandra_fake_paid_app", "to_buy": True, "state": "uninstalled"})
        res = Module.web_search_read([("name", "=", "cassandra_fake_paid_app")], {"name": {}})
        self.assertEqual(res["length"], 0)

    def test_settings(self):
        self.assertEqual(self.env["ir.config_parameter"].get_param("web.web_app_name"), "Cassandra HMS")
        self.assertEqual(self.env.ref("base.partner_root").name, "Cassandra HMS")
        self.assertFalse(self.env.ref("mail.ir_cron_module_update_notification").active)

    def test_no_vendor_onboarding_bot(self):
        user = self.env["res.users"].create({"name": "Front desk", "login": "frontdesk_brand"})
        user._init_odoobot()
        self.assertEqual(user.odoobot_state, "disabled")
        bot_chats = self.env["discuss.channel"].search([
            ("channel_type", "=", "chat"),
            ("channel_member_ids.partner_id", "=", user.partner_id.id),
            ("channel_member_ids.partner_id", "=", self.env.ref("base.partner_root").id),
        ])
        self.assertFalse(bot_chats)

    def test_email_footer(self):
        from lxml import etree

        for xmlid in ("mail.mail_notification_light", "mail.mail_notification_layout"):
            view = self.env.ref(xmlid)
            text = etree.tostring(view._get_combined_arch(), encoding="unicode")
            self.assertNotIn("utm_medium=email", text)
            self.assertIn("Sent by Cassandra HMS", text)
