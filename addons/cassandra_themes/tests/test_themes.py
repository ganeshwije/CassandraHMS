from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestThemes(TransactionCase):
    def test_each_user_picks_own_theme(self):
        anna = new_test_user(self.env, "th_anna", groups="base.group_user")
        ben = new_test_user(self.env, "th_ben", groups="base.group_user")
        self.assertEqual(anna.hms_theme, "sigiriya")
        self.env["res.users"].with_user(anna).hms_set_theme("dark")
        self.assertEqual((anna.hms_theme, ben.hms_theme), ("dark", "sigiriya"))
        anna.with_user(anna).write({"hms_theme": "pastel"})  # from My Preferences
        self.assertEqual(anna.hms_theme, "pastel")
        self.env["res.users"].with_user(ben).hms_set_theme("no-such-theme")
        self.assertEqual(ben.hms_theme, "sigiriya")


@tagged("post_install", "-at_install")
class TestThemeAssets(HttpCase):
    def test_theme_in_session(self):
        user = new_test_user(self.env, "th_web", password="th_web_pw1", groups="base.group_user")
        user.hms_theme = "pool"
        self.authenticate("th_web", "th_web_pw1")
        res = self.url_open("/odoo")
        self.assertIn('"hms_theme": "pool"', res.text)
