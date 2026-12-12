from datetime import date

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestAgentContract(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fom = new_test_user(cls.env, "ct_fom", groups="cassandra_hotel.group_hms_fom")
        cls.gm = new_test_user(cls.env, "ct_gm", groups="cassandra_hotel.group_hms_gm")
        cls.agent = cls.env["res.partner"].create({"name": "Walkers Tours", "hms_partner_type": "ta", "is_company": True})
        cls.open = cls.env.ref("cassandra_hotel.category_open")
        cls.dpv = cls.env.ref("cassandra_hotel.category_dpv")
        cls.bb = cls.env.ref("cassandra_hotel.meal_plan_bb")
        cls.hb = cls.env.ref("cassandra_hotel.meal_plan_hb")

    def _period(self, d1, d2, cat=None, rates=None, user=None):
        Contract = self.env["hms.agent.contract"].with_user(user or self.fom)
        return Contract.create({
            "partner_id": self.agent.id,
            "category_id": (cat or self.open).id,
            "date_from": d1,
            "date_to": d2,
            "rate_ids": [(0, 0, {"occupancy": o, "meal_plan_id": m.id, "rate": r}) for o, m, r in (rates or [("dbl", self.bb, 95.0), ("sgl", self.bb, 80.0)])],
        })

    def test_maker_checker(self):
        c = self._period(date(2026, 11, 1), date(2026, 12, 19))
        c.action_submit()
        self.assertEqual(c.state, "submitted")
        self.assertEqual(c.maker_id, self.fom)
        with self.assertRaises(UserError):
            c.with_user(self.fom).action_approve()  # FOM is not a rate checker
        c.with_user(self.gm).action_approve()
        self.assertEqual(c.state, "approved")
        self.assertEqual(c.approver_id, self.gm)

    def test_status_cannot_be_written_directly(self):
        c = self._period(date(2026, 11, 1), date(2026, 12, 19))
        with self.assertRaises(UserError):
            c.with_user(self.gm).write({"state": "approved"})
        c2 = self.env["hms.agent.contract"].with_user(self.fom).create({
            "partner_id": self.agent.id, "date_from": date(2027, 2, 1), "date_to": date(2027, 2, 28), "state": "approved"})
        self.assertEqual(c2.state, "draft")

    def test_maker_cannot_approve_own_period(self):
        c = self._period(date(2026, 11, 1), date(2026, 12, 19), user=self.gm)
        c.with_user(self.gm).action_submit()
        with self.assertRaises(UserError):
            c.with_user(self.gm).action_approve()

    def test_no_overlap_and_locked(self):
        c1 = self._period(date(2026, 11, 1), date(2026, 12, 19))
        c1.action_submit()
        c1.with_user(self.gm).action_approve()
        with self.assertRaises(UserError):
            c1.with_user(self.fom).date_to = date(2026, 12, 31)
        with self.assertRaises(UserError):
            c1.rate_ids[0].with_user(self.fom).rate = 1.0
        c2 = self._period(date(2026, 12, 15), date(2027, 1, 10))
        with self.assertRaises(UserError):
            c2.action_submit()
        # same dates for a different category are fine
        c3 = self._period(date(2026, 12, 15), date(2027, 1, 10), cat=self.dpv)
        c3.action_submit()
        self.assertEqual(c3.state, "submitted")

    def test_rate_lookup(self):
        c_open = self._period(date(2026, 11, 1), date(2026, 12, 19))
        c_peak = self._period(date(2026, 12, 20), date(2027, 1, 10), rates=[("dbl", self.bb, 125.0)])
        c_dpv = self._period(date(2026, 11, 1), date(2026, 12, 19), cat=self.dpv, rates=[("dbl", self.bb, 110.0)])
        (c_open | c_peak | c_dpv).action_submit()
        (c_open | c_peak | c_dpv).with_user(self.gm).action_approve()
        Contract = self.env["hms.agent.contract"]
        self.assertEqual(Contract._find_rate(self.agent, date(2026, 12, 19), self.open, "dbl", self.bb), (c_open, 95.0))
        self.assertEqual(Contract._find_rate(self.agent, date(2026, 12, 20), self.open, "dbl", self.bb), (c_peak, 125.0))
        # exact category wins over Open Category
        self.assertEqual(Contract._find_rate(self.agent, date(2026, 12, 1), self.dpv, "dbl", self.bb), (c_dpv, 110.0))
        # no HB price in the period: contract found, rate missing
        self.assertEqual(Contract._find_rate(self.agent, date(2026, 12, 1), self.open, "dbl", self.hb), (c_open, None))
        # outside every period
        contract, rate = Contract._find_rate(self.agent, date(2027, 3, 1), self.open, "dbl", self.bb)
        self.assertFalse(contract)
        self.assertIsNone(rate)
        # drafts are never used
        c_draft = self._period(date(2027, 3, 1), date(2027, 3, 31))
        self.assertFalse(Contract._find_rate(self.agent, date(2027, 3, 5), self.open, "dbl", self.bb)[0])
        self.assertTrue(c_draft)
