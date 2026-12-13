from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestStores(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.write({"hms_waste_auto_value": 5000, "hms_waste_auto_qty": 10})
        cls.chef = new_test_user(env, "st_chef", groups="cassandra_purchase.group_hms_requester")
        cls.fbm = new_test_user(env, "st_fbm", groups="cassandra_purchase.group_hms_fb_manager")
        cls.stk = new_test_user(env, "st_stk", groups="cassandra_purchase.group_hms_storekeeper")
        cls.stk2 = new_test_user(env, "st_stk2", groups="cassandra_purchase.group_hms_storekeeper")
        cls.fc = new_test_user(env, "st_fc", groups="cassandra_stores.group_hms_fc")
        cls.gm = new_test_user(env, "st_gm", groups="cassandra_hotel.group_hms_gm")
        cls.pur = new_test_user(env, "st_pur", groups="cassandra_purchase.group_hms_purchasing")
        Store = env["hms.store"]
        cls.main = Store.search([("code", "=", "MAIN")])
        cls.kit_store = Store.search([("code", "=", "KIT")])
        cls.bar_store = Store.search([("code", "=", "BAR")])
        Dept = env["hms.store.department"]
        cls.kitchen = Dept.search([("name", "=", "Kitchen")])
        cls.r1 = Dept.search([("name", "=", "Restaurant 1")])
        cls.maint = Dept.search([("name", "=", "Maintenance")])
        cls.rice = env["product.product"].create({"name": "Samba rice (kg)", "is_storable": True,
                                                  "standard_price": 260, "purchase_ok": True})
        cls.glass = env["product.product"].create({"name": "Wine glass", "is_storable": True, "standard_price": 900})
        cls.bulb = env["product.product"].create({"name": "LED bulb", "is_storable": True, "standard_price": 450})
        Quant = env["stock.quant"]
        for product, qty in ((cls.rice, 100), (cls.glass, 60), (cls.bulb, 20)):
            Quant._update_available_quantity(product, cls.main.location_id, qty)
        Quant._update_available_quantity(cls.glass, cls.bar_store.location_id, 30)

    def _acc(self, code):
        return self.company._hms_account(code)

    def _qty(self, product, store):
        return product.with_context(location=store.location_id.id).qty_available

    def _doc(self, user, doc_type, lines, **vals):
        return self.env["hms.stock.document"].with_user(user).create({
            "doc_type": doc_type, **vals,
            "line_ids": [Command.create({"product_id": p.id, "quantity": q}) for p, q in lines],
        })

    def _balance(self, entry, code):
        lines = entry.line_ids.filtered(lambda l: l.account_id == self._acc(code))
        return sum(lines.mapped("balance"))

    def test_setup(self):
        self.assertEqual(self.main.location_id, self.env["stock.warehouse"].search([], limit=1).lot_stock_id)
        self.assertEqual(self.kit_store.account_id, self._acc("142200"))
        self.assertEqual(self.rice.valuation, "real_time")
        self.assertEqual(self.rice.product_tmpl_id.get_product_accounts()["stock_valuation"], self._acc("142100"))

    def test_goods_issue_and_return_with_inspection(self):
        gin = self._doc(self.stk, "gin", [(self.rice, 40)], department_id=self.kitchen.id)
        with self.assertRaises(UserError):  # only the storekeeper issues goods
            gin.with_user(self.chef).action_issue()
        too_much = self._doc(self.stk, "gin", [(self.rice, 400)], department_id=self.kitchen.id)
        with self.assertRaisesRegex(UserError, "Only 100"):
            too_much.action_issue()
        gin.action_issue()
        self.assertEqual(gin.state, "posted")
        self.assertEqual(self._qty(self.rice, self.main), 60)
        self.assertEqual(self._qty(self.rice, self.kit_store), 40)
        self.assertEqual(gin.amount, 10400)
        self.assertEqual(self._balance(gin.account_move_id, "142200"), 10400)
        self.assertEqual(self._balance(gin.account_move_id, "142100"), -10400)
        self.assertEqual(gin.stock_move_ids.reference, gin.name)
        with self.assertRaises(UserError):  # posted: never edited
            gin.line_ids.quantity = 5
        with self.assertRaises(UserError):
            gin.unlink()
        # the kitchen sends back 15 kg; the storekeeper accepts 12
        with Form(self.env["hms.stock.document"].with_user(self.chef).with_context(default_doc_type="grt")) as form:
            form.gin_id = gin
            form.reason_id = self.env.ref("cassandra_stores.reason_grt_1")
            with form.line_ids.edit(0) as line:
                self.assertEqual(line.quantity, 40)
                line.quantity = 15
        grt = form.save()
        grt.action_send_return()
        self.assertEqual(grt.status, "Waiting for inspection")
        self.assertEqual(self._qty(self.rice, self.kit_store), 40, "nothing moves before the inspection")
        self.assertEqual(gin.line_ids.returnable_qty, 25)
        with self.assertRaises(UserError):  # only the storekeeper inspects
            grt.with_user(self.chef).action_inspect()
        with Form(grt.with_user(self.stk)) as form:  # the storekeeper's screen
            with form.line_ids.edit(0) as line:
                line.accepted_qty = 12
        with self.assertRaises(UserError):  # rejecting part of it needs a note
            grt.with_user(self.stk).action_inspect()
        grt.with_user(self.stk).inspection_note = "3 kg damp"
        grt.with_user(self.stk).action_inspect()
        self.assertEqual(grt.status, "Partly accepted")
        self.assertEqual(self._qty(self.rice, self.main), 72)
        self.assertEqual(self._qty(self.rice, self.kit_store), 28)
        self.assertEqual(self._balance(grt.account_move_id, "142100"), 12 * 260)
        self.assertEqual(gin.line_ids.returnable_qty, 28)
        # the GIN cannot be reversed while a return stands
        with self.assertRaises(UserError):
            self.env["hms.stock.reverse.wizard"].with_user(self.fc).create(
                {"document_id": gin.id, "reason": "wrong"}).action_reverse()

    def test_issue_to_maintenance_is_expensed(self):
        gin = self._doc(self.stk, "gin", [(self.bulb, 4)], department_id=self.maint.id)
        gin.action_issue()
        line = gin.account_move_id.line_ids.filtered(lambda l: l.account_id == self._acc("661500"))
        self.assertEqual(line.debit, 1800)
        self.assertEqual(line.analytic_distribution, {str(self.maint.cost_centre_id.id): 100})
        self.assertEqual(self._qty(self.bulb, self.main), 16)

    def test_wastage_limits_and_approval(self):
        small = self._doc(self.chef, "wst", [(self.glass, 2)], department_id=self.r1.id,
                          store_id=self.bar_store.id, reason_id=self.env.ref("cassandra_stores.reason_wst_0").id)
        small.action_report()
        self.assertEqual(small.state, "posted", "1,800 and 2 units: within the limits, posted at once")
        self.assertEqual(self._qty(self.glass, self.bar_store), 28)
        exp = small.account_move_id.line_ids.filtered(lambda l: l.account_id == self._acc("661600"))
        self.assertEqual(exp.debit, 1800)
        self.assertEqual(exp.analytic_distribution, {str(self.r1.cost_centre_id.id): 100})
        big = self._doc(self.fbm, "wst", [(self.glass, 8)], department_id=self.r1.id, store_id=self.bar_store.id)
        self.assertTrue(big.needs_approval)  # 7,200 is above 5,000
        big.action_report()
        self.assertEqual(big.state, "waiting")
        self.assertEqual(self._qty(self.glass, self.bar_store), 28)
        with self.assertRaises(UserError):  # nobody approves their own report
            big.with_user(self.fbm).hms_decide(True, "")
        with self.assertRaises(UserError):  # a requester is not a manager
            big.with_user(self.chef).hms_decide(True, "")
        with self.assertRaises(UserError):  # rejecting needs a reason
            big.with_user(self.fc).hms_decide(False, " ")
        big.with_user(self.fc).hms_decide(True, "Bar trolley tipped over")
        self.assertEqual(big.state, "posted")
        self.assertEqual(self._qty(self.glass, self.bar_store), 20)
        self.assertEqual(big.approved_by, self.fc)

    def test_write_off_approval_disposal_and_reversal(self):
        wo = self._doc(self.stk, "wo", [(self.rice, 5)], store_id=self.main.id,
                       reason_id=self.env.ref("cassandra_stores.reason_wo_0").id, batch="B-77")
        wo.action_request_writeoff()
        self.assertEqual(wo.state, "waiting")
        with self.assertRaises(UserError):  # the storekeeper cannot approve
            wo.with_user(self.stk2).hms_decide(True, "")
        self.env["hms.stock.decision.wizard"].with_user(self.fc).create(
            {"document_id": wo.id, "note": "Seen"}).action_approve()
        self.assertEqual(wo.status, "Approved, awaiting disposal")
        self.assertEqual(self._qty(self.rice, self.main), 95)
        self.assertEqual(self._balance(wo.account_move_id, "661700"), 1300)
        with self.assertRaises(UserError):  # a witness is required
            wo.with_user(self.stk).action_record_disposal()
        wo.with_user(self.stk).write({"disposal_method": "waste", "witness": "K. Perera"})
        wo.with_user(self.stk).action_record_disposal()
        self.assertEqual(wo.state, "disposed")
        # the count was wrong: the Financial Controller reverses it
        with self.assertRaises(UserError):
            wo.with_user(self.stk).hms_reverse("found it")
        rev = wo.with_user(self.fc).hms_reverse("Found the sack behind the shelf")
        self.assertEqual(wo.state, "reversed")
        self.assertEqual(rev.reversed_id, wo)
        self.assertEqual(self._qty(self.rice, self.main), 100)
        self.assertEqual(self._balance(rev.account_move_id, "661700"), -1300)
        self.assertTrue(wo.sudo().account_move_id.reversal_move_ids)

    def _received_po(self, qty=10, price=1000, bill=False):
        farm = self.env["res.partner"].create({"name": "Fresh Farms Dambulla", "is_company": True})
        po = self.env["purchase.order"].with_user(self.pur).create({
            "partner_id": farm.id,
            "order_line": [Command.create({"product_id": self.rice.id, "product_qty": qty, "price_unit": price,
                                           "tax_ids": [Command.clear()]})],
        })
        po.button_confirm()
        po.with_user(self.gm).button_approve()
        self.assertEqual(po.state, "purchase")
        picking = po.picking_ids
        picking.move_ids.quantity = qty
        picking.with_user(self.stk).button_validate()
        bill_move = self.env["account.move"]
        if bill:
            po = po.with_user(self.env.user)
            po.action_create_invoice()
            bill_move = po.invoice_ids
            bill_move.invoice_date = bill_move.date
            bill_move.action_post()
        return po, picking, bill_move

    def _prt(self, picking, qty):
        with Form(self.env["hms.stock.document"].with_user(self.stk).with_context(default_doc_type="prt")) as form:
            form.picking_id = picking
            with form.line_ids.edit(0) as line:
                line.quantity = qty
        return form.save()

    def test_purchase_return_against_an_open_bill(self):
        po, picking, bill = self._received_po(bill=True)
        self.assertEqual(self._balance(bill, "142100"), 10000, "supplier bills put stock in the main store")
        prt = self._prt(picking, 3)
        prt.action_return_to_supplier()
        self.assertEqual(prt.status, "Returned to supplier")
        self.assertEqual(po.order_line.qty_received, 7)
        self.assertEqual(prt.refund_id.move_type, "in_refund")
        self.assertEqual(prt.refund_id.amount_total, 3000)
        self.assertEqual(bill.amount_residual, 7000, "deducted from the open bill")
        self.assertIn("Deducted", prt.accounting_note)
        too_many = self._prt(picking, 8)
        with self.assertRaisesRegex(UserError, "Only 7"):
            too_many.action_return_to_supplier()
        # reversal: the goods come back and the credit is undone
        prt.with_user(self.fc).hms_reverse("Supplier refused the return")
        self.assertEqual(po.order_line.qty_received, 10)
        self.assertEqual(bill.amount_residual, 10000)
        self.assertEqual(prt.state, "reversed")

    def test_purchase_return_before_the_bill(self):
        po, picking, _bill = self._received_po()
        prt = self._prt(picking, 2)
        prt.action_return_to_supplier()
        self.assertFalse(prt.refund_id)
        self.assertEqual(po.order_line.qty_received, 8)
        self.assertIn("Not billed yet", prt.accounting_note)
        self.assertEqual(self._qty(self.rice, self.main), 108)

    def test_masters_delete_only_if_unused(self):
        unused = self.env["product.product"].create({"name": "Never used item", "is_storable": True})
        unused.product_tmpl_id.unlink()
        with self.assertRaisesRegex(UserError, "Archive it instead"):
            self.rice.product_tmpl_id.unlink()
        po, _picking, _bill = self._received_po()
        with self.assertRaisesRegex(UserError, "Archive it instead"):
            po.partner_id.unlink()
        fresh = self.env["res.partner"].create({"name": "New supplier"})
        fresh.unlink()

    def test_limits_wizard(self):
        with self.assertRaises(UserError):
            self.env["hms.stores.limits.wizard"].with_user(self.stk).create({"waste_value": 1}).action_save()
        self.env["hms.stores.limits.wizard"].with_user(self.fc).create(
            {"waste_value": 8000, "waste_qty": 12}).action_save()
        self.assertEqual(self.company.hms_waste_auto_value, 8000)
