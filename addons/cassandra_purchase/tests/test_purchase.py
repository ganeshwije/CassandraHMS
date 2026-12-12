from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestPurchase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.hms_pr_limit = 50000
        cls.chef = new_test_user(env, "pu_chef", groups="cassandra_purchase.group_hms_requester")
        cls.chef2 = new_test_user(env, "pu_chef2", groups="cassandra_purchase.group_hms_requester")
        cls.fbm = new_test_user(env, "pu_fbm", groups="cassandra_purchase.group_hms_fb_manager")
        cls.gm = new_test_user(env, "pu_gm", groups="cassandra_hotel.group_hms_gm")
        cls.pur = new_test_user(env, "pu_pur", groups="cassandra_purchase.group_hms_purchasing")
        cls.stk = new_test_user(env, "pu_stk", groups="cassandra_purchase.group_hms_storekeeper")
        cls.kitchen = env["account.analytic.account"].search(
            [("plan_id", "=", cls.company.hms_cost_centre_plan_id.id), ("code", "=", "KIT")], limit=1)
        cls.rice = env["product.product"].create({"name": "Samba rice (kg)", "is_storable": True, "standard_price": 260,
                                                  "purchase_ok": True})
        cls.chicken = env["product.product"].create({"name": "Chicken (kg)", "is_storable": True, "standard_price": 1200,
                                                     "purchase_ok": True})
        cls.farm = env["res.partner"].create({"name": "Fresh Farms Dambulla", "is_company": True, "phone": "0771234567"})

    def _pr(self, user, lines):
        pr = self.env["hms.purchase.requisition"].with_user(user).create({
            "cost_centre_id": self.kitchen.id,
            "line_ids": [Command.create({"product_id": p.id, "quantity": q}) for p, q in lines],
        })
        pr.action_submit()
        return pr

    def _decide(self, pr, user, approve=True, remarks="ok"):
        wiz = self.env["hms.pr.decision.wizard"].with_user(user).create({"requisition_id": pr.id, "remarks": remarks})
        return wiz.action_approve() if approve else wiz.action_reject()

    def test_requisition_limits_amend_and_history(self):
        pr = self._pr(self.chef, [(self.rice, 50), (self.chicken, 10)])  # 13,000 + 12,000
        self.assertEqual(pr.amount, 25000)
        self.assertEqual(pr.state, "submitted")
        with self.assertRaises(UserError):  # the requester cannot change lines while waiting
            pr.line_ids[0].with_user(self.chef).quantity = 60
        with self.assertRaises(UserError):  # nobody approves their own
            self._decide(pr.with_user(self.chef), self.chef)
        # the F&B Manager amends: more chicken, pushing it over the limit
        pr.line_ids[1].with_user(self.fbm).quantity = 35  # 13,000 + 42,000 = 55,000
        self.assertTrue(pr.amended)
        with self.assertRaises(UserError):  # now above the F&B Manager's limit
            self._decide(pr, self.fbm)
        with self.assertRaises(UserError):  # remarks are required
            self.env["hms.pr.decision.wizard"].with_user(self.gm).create(
                {"requisition_id": pr.id, "remarks": " "}).action_approve()
        self._decide(pr, self.gm, remarks="Wedding on Saturday needs more chicken")
        self.assertEqual(pr.state, "approved")
        self.assertEqual(pr.approved_by, self.gm)
        last = pr.history_ids[0]
        self.assertEqual(last.action, "approved_amended")
        self.assertIn("× 10", last.lines_before)
        self.assertIn("× 35", last.lines_after)

    def test_rejected_requisition_is_edited_and_resubmitted(self):
        pr = self._pr(self.chef, [(self.rice, 10)])
        self._decide(pr, self.fbm, approve=False, remarks="Use the stock in the kitchen first")
        self.assertEqual(pr.state, "rejected")
        with self.assertRaises(UserError):  # someone else cannot edit it
            pr.with_user(self.chef2).action_edit()
        pr.with_user(self.chef).action_edit()
        pr.line_ids.with_user(self.chef).quantity = 5
        pr.with_user(self.chef).action_submit()
        self.assertEqual(pr.state, "submitted")
        self.assertIn("resubmitted", pr.history_ids.mapped("action"))
        self.assertTrue(pr.with_user(self.fbm).can_decide)

    def _po_from(self, pr):
        action = self.env["hms.pr.to.po.wizard"].with_user(self.pur).create(
            {"requisition_id": pr.id, "partner_id": self.farm.id}).action_create()
        return self.env["purchase.order"].browse(action["res_id"])

    def test_po_within_ten_percent_is_approved_by_the_requisition(self):
        pr = self._pr(self.chef, [(self.rice, 50)])  # 13,000
        self._decide(pr, self.fbm)
        po = self._po_from(pr).with_user(self.pur)
        po.order_line.price_unit = 280  # 14,000: +7.7%
        self.assertTrue(po.hms_covered)
        with self.assertRaises(UserError):  # not approved yet: no WhatsApp
            po.action_hms_whatsapp()
        po.button_confirm()
        self.assertEqual(po.state, "purchase")
        self.assertEqual(po.hms_approved_by, self.fbm)
        self.assertEqual(pr.state, "ordered")
        self.assertTrue(po.hms_snapshot_id)
        self.assertEqual(po.order_line.analytic_distribution, {str(self.kitchen.id): 100})
        action = po.action_hms_whatsapp()
        self.assertTrue(action["url"].startswith("https://wa.me/94771234567?text="))
        self.assertEqual(po.hms_share_log_ids.channel, "whatsapp")
        # the storekeeper receives it
        picking = po.picking_ids.with_user(self.stk)
        picking.move_ids.quantity = 50
        picking.button_validate()
        self.assertEqual(picking.state, "done")

    def test_po_over_tolerance_needs_approval_reject_and_resubmit(self):
        pr = self._pr(self.chef, [(self.rice, 50)])  # 13,000
        self._decide(pr, self.fbm)
        po = self._po_from(pr).with_user(self.pur)
        po.order_line.price_unit = 300  # 15,000: +15%
        self.assertFalse(po.hms_covered)
        po.button_confirm()
        self.assertEqual(po.state, "to approve")
        self.assertFalse(po.picking_ids, "nothing to receive before approval")
        with self.assertRaises(UserError):  # purchasing cannot approve its own PO
            po.button_approve()
        po.with_user(self.fbm).action_hms_reject("Get a second quote")
        self.assertEqual(po.state, "draft")
        self.assertTrue(po.hms_rejected)
        po.order_line.price_unit = 290
        po.button_confirm()
        self.assertEqual(po.state, "to approve")
        po.with_user(self.fbm).button_approve()
        self.assertEqual(po.state, "purchase")
        self.assertEqual(po.hms_approved_by, self.fbm)

    def test_big_po_needs_the_gm(self):
        po = self.env["purchase.order"].with_user(self.pur).create({
            "partner_id": self.farm.id,
            "order_line": [Command.create({"product_id": self.chicken.id, "product_qty": 50, "price_unit": 1200})],
        })
        po.button_confirm()  # 60,000 with no requisition
        self.assertEqual(po.state, "to approve")
        with self.assertRaises(UserError):
            po.with_user(self.fbm).button_approve()
        po.with_user(self.gm).button_approve()
        self.assertEqual(po.state, "purchase")

    def test_requester_screens(self):
        from odoo.tests import Form
        with Form(self.env["hms.purchase.requisition"].with_user(self.chef)) as form:
            form.cost_centre_id = self.kitchen
            with form.line_ids.new() as line:
                line.product_id = self.rice
                line.quantity = 4
        pr = form.save()
        self.assertEqual(pr.amount, 1040)
        pr.with_user(self.chef).action_submit()
        Form(pr.with_user(self.fbm))  # the approver opens it
        self.assertFalse(self.env["hms.purchase.requisition"].with_user(self.chef2).search([("id", "=", pr.id)]),
                         "requesters see only their own requisitions")
