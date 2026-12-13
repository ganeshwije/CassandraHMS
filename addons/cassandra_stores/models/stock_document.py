from collections import defaultdict

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

from .store import DOC_TYPES

GM = "cassandra_hotel.group_hms_gm"
FC = "cassandra_stores.group_hms_fc"
STK = "cassandra_purchase.group_hms_storekeeper"
PUR = "cassandra_purchase.group_hms_purchasing"
WASTE = "cassandra_stores.group_hms_waste_approver"
REQ = "cassandra_purchase.group_hms_requester"

STATES = [
    ("draft", "Draft"),
    ("waiting", "Waiting"),
    ("posted", "Posted"),
    ("disposed", "Disposed"),
    ("rejected", "Rejected"),
    ("reversed", "Reversed"),
    ("cancelled", "Cancelled"),
]
DISPOSAL = [
    ("waste", "Discarded as waste"),
    ("destroyed", "Destroyed under supervision"),
    ("supplier", "Returned to supplier for disposal"),
]
# Fields that may still change once a document has left draft.
LATE_FIELDS = {"disposal_method", "witness", "supplier_cn_ref", "supplier_cn_date", "inspection_note"}


class StockMove(models.Model):
    _inherit = "stock.move"

    hms_document_id = fields.Many2one("hms.stock.document", "Stores document", index="btree_not_null", readonly=True)

    @api.depends("hms_document_id.name")
    def _compute_reference(self):
        super()._compute_reference()
        for move in self.filtered("hms_document_id"):
            move.reference = move.hms_document_id.name


class StockDocument(models.Model):
    """One register for every stores document: issues, returns, wastage, write-offs, purchase returns
    and reversals. A posted document is never edited or deleted: a reversal undoes it."""
    _name = "hms.stock.document"
    _description = "Stores document"
    _inherit = ["mail.thread"]
    _order = "date desc, id desc"

    name = fields.Char("Document", readonly=True, copy=False, default="New")
    doc_type = fields.Selection(DOC_TYPES, "Type", required=True, readonly=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(required=True, default=lambda self: self.env.company._hms_today(), tracking=True)
    state = fields.Selection(STATES, default="draft", required=True, readonly=True, copy=False, tracking=True)
    status = fields.Char(compute="_compute_status")
    department_id = fields.Many2one("hms.store.department", "Department", tracking=True)
    store_id = fields.Many2one("hms.store", "Store", tracking=True,
                               help="Goods issue: the store the goods leave. Wastage and write-off: where the stock was.")
    gin_id = fields.Many2one("hms.stock.document", "Original goods issue",
                             domain="[('doc_type', '=', 'gin'), ('state', '=', 'posted')]")
    picking_id = fields.Many2one("stock.picking", "Original goods received note",
                                 domain="[('picking_type_code', '=', 'incoming'), ('state', '=', 'done'), "
                                        "('purchase_id', '!=', False)]")
    purchase_id = fields.Many2one(related="picking_id.purchase_id", string="Purchase order")
    partner_id = fields.Many2one(related="picking_id.partner_id", string="Supplier")
    reason_id = fields.Many2one("hms.stock.reason", "Reason", domain="[('doc_type', '=', doc_type)]")
    remarks = fields.Text()
    requested_by = fields.Many2one("res.users", "Raised by", default=lambda self: self.env.user, readonly=True)
    received_by = fields.Char("Received by", help="Name of the person in the department who took the goods.")
    line_ids = fields.One2many("hms.stock.document.line", "document_id", "Items", copy=True)
    amount = fields.Monetary("Value", compute="_compute_amount", store=True)
    total_qty = fields.Float("Units", compute="_compute_amount", store=True)
    # wastage and write-off
    needs_approval = fields.Boolean(compute="_compute_needs_approval")
    incident_time = fields.Datetime("Incident date and time", default=fields.Datetime.now)
    place = fields.Char("Where exactly")
    batch = fields.Char("Batch number")
    expiry_date = fields.Date("Expiry date")
    found_date = fields.Date("Date identified", default=lambda self: self.env.company._hms_today())
    approved_by = fields.Many2one("res.users", "Approved by", readonly=True, copy=False, tracking=True)
    approved_on = fields.Datetime("Approved on", readonly=True, copy=False)
    decision_note = fields.Text("Approver's note", readonly=True, copy=False)
    can_decide = fields.Boolean(compute="_compute_can_decide")
    disposal_method = fields.Selection(DISPOSAL, "How disposed", copy=False)
    witness = fields.Char("Witness", copy=False, help="A second person who saw the goods disposed of.")
    disposed_by = fields.Many2one("res.users", "Disposed by", readonly=True, copy=False)
    disposed_on = fields.Datetime("Disposed on", readonly=True, copy=False)
    # returns to stores
    inspected_by = fields.Many2one("res.users", "Inspected by", readonly=True, copy=False)
    inspection_note = fields.Text("Inspection note", copy=False)
    # posting
    location_src_id = fields.Many2one("stock.location", "From", readonly=True, copy=False)
    location_dest_id = fields.Many2one("stock.location", "To", readonly=True, copy=False)
    charge_account_id = fields.Many2one("account.account", "Charged to account", readonly=True, copy=False)
    stock_move_ids = fields.One2many("stock.move", "hms_document_id", "Stock movements", readonly=True)
    account_move_id = fields.Many2one("account.move", "Journal entry", readonly=True, copy=False)
    return_picking_id = fields.Many2one("stock.picking", "Return to supplier", readonly=True, copy=False)
    refund_id = fields.Many2one("account.move", "Credit against the supplier", readonly=True, copy=False)
    accounting_note = fields.Char("Effect on the supplier account", readonly=True, copy=False)
    supplier_cn_ref = fields.Char("Supplier's credit note number", copy=False)
    supplier_cn_date = fields.Date("Supplier's credit note date", copy=False)
    # reversal
    reversal_id = fields.Many2one("hms.stock.document", "Reversed by", readonly=True, copy=False)
    reversed_id = fields.Many2one("hms.stock.document", "Reverses", readonly=True, copy=False)
    reversal_reason = fields.Text("Reason for the reversal", readonly=True, copy=False)
    return_ids = fields.One2many("hms.stock.document", "gin_id", "Returns", readonly=True)

    # ------------------------------------------------------------ computes
    @api.depends("line_ids.value", "line_ids.quantity")
    def _compute_amount(self):
        for doc in self:
            doc.amount = sum(doc.line_ids.mapped("value"))
            doc.total_qty = sum(doc.line_ids.mapped("quantity"))

    @api.depends("doc_type", "amount", "total_qty", "company_id.hms_waste_auto_value", "company_id.hms_waste_auto_qty")
    def _compute_needs_approval(self):
        for doc in self:
            if doc.doc_type == "wo":
                doc.needs_approval = True
            elif doc.doc_type == "wst":
                company = doc.company_id
                doc.needs_approval = (float_compare(doc._estimated_value(), company.hms_waste_auto_value, 2) > 0
                                      or float_compare(doc.total_qty, company.hms_waste_auto_qty, 3) > 0)
            else:
                doc.needs_approval = False

    @api.depends("doc_type", "state", "line_ids.accepted_qty")
    def _compute_status(self):
        env = self.env
        for doc in self:
            t, s = doc.doc_type, doc.state
            if s == "waiting":
                label = env._("Waiting for inspection") if t == "grt" else env._("Waiting for approval")
            elif s == "posted":
                label = {
                    "gin": env._("Issued"),
                    "grt": (env._("Accepted") if all(l.accepted_qty >= l.quantity for l in doc.line_ids)
                            else env._("Partly accepted")),
                    "wo": env._("Approved, awaiting disposal"),
                    "prt": env._("Returned to supplier"),
                }.get(t, env._("Posted"))
            elif s == "rejected" and t == "grt":
                label = env._("Rejected at inspection")
            else:
                label = dict(STATES)[s]
            doc.status = label

    @api.depends("state", "doc_type", "requested_by")
    @api.depends_context("uid")
    def _compute_can_decide(self):
        for doc in self:
            doc.can_decide = doc.state == "waiting" and doc.doc_type in ("wst", "wo") and not doc._decision_problem()

    def _estimated_value(self):
        self.ensure_one()
        return sum(l.quantity * (l.unit_cost or l.product_id.standard_price) for l in self.line_ids)

    # ------------------------------------------------------------ ORM guards
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                code = "hms.stock.%s" % vals.get("doc_type", self.env.context.get("default_doc_type"))
                vals["name"] = self.env["ir.sequence"].next_by_code(code) or "New"
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get("hms_stock_system"):
            keys = {k for k in vals if not k.startswith("message_") and not k.startswith("activity_")}
            for doc in self:
                late = LATE_FIELDS | ({"line_ids"} if doc.doc_type == "grt" and doc.state == "waiting" else set())
                if doc.state != "draft" and keys - late:
                    raise UserError(self.env._(
                        "%s is no longer a draft, so it cannot be changed. A posted document is reversed instead.",
                        doc.name))
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda d: d.state != "draft"):
            raise UserError(self.env._("Only drafts are deleted. Posted stock documents are reversed, never deleted."))
        return super().unlink()

    def _sys(self):
        return self.with_context(hms_stock_system=True)

    # ------------------------------------------------------------ onchange
    @api.onchange("department_id")
    def _onchange_department_id(self):
        if self.doc_type == "wst" and self.department_id:
            self.store_id = self.department_id.store_id or self._main_store()

    @api.onchange("gin_id")
    def _onchange_gin_id(self):
        if self.doc_type != "grt" or not self.gin_id:
            return
        self.department_id = self.gin_id.department_id
        self.line_ids = [Command.clear()] + [
            Command.create({"product_id": l.product_id.id, "quantity": l.returnable_qty, "accepted_qty": l.returnable_qty,
                            "gin_line_id": l.id, "unit_cost": l.unit_cost})
            for l in self.gin_id.line_ids if l.returnable_qty > 0]

    @api.onchange("picking_id")
    def _onchange_picking_id(self):
        if self.doc_type != "prt" or not self.picking_id:
            return
        self.line_ids = [Command.clear()] + [
            Command.create({"product_id": m.product_id.id, "quantity": 0, "purchase_move_id": m.id,
                            "unit_cost": m.purchase_line_id.price_unit})
            for m in self.picking_id.move_ids if m.state == "done" and self._returnable(m) > 0]

    # ------------------------------------------------------------ helpers
    def _main_store(self):
        return self.env["hms.store"].search([("code", "=", "MAIN"), ("company_id", "=", self.company_id.id or
                                                                        self.env.company.id)], limit=1)

    @api.model
    def _returnable(self, move):
        returned = move.returned_move_ids.filtered(lambda m: m.state == "done")
        return move.quantity - sum(returned.mapped("quantity"))

    def _check_group(self, *groups, message):
        if self.env.su or any(self.env.user.has_group(g) for g in groups):
            return
        raise UserError(message)

    def _place_name(self, location):
        store = self.env["hms.store"].search([("location_id", "=", location.id)], limit=1)
        return store.name if store else location.name

    def _check_stock(self, plan):
        """plan: [(product, qty, from, to)]. Refuse if an internal location does not hold enough."""
        need = defaultdict(float)
        for product, qty, src, _dst in plan:
            if src.usage == "internal":
                need[product, src] += qty
        for (product, src), qty in need.items():
            available = product.sudo().with_context(location=src.id).qty_available
            if float_compare(available, qty, precision_rounding=product.uom_id.rounding) < 0:
                raise UserError(self.env._(
                    "Only %(qty)s %(uom)s of %(item)s in the %(place)s. Check the count first.",
                    qty=f"{available:g}", uom=product.uom_id.name, item=product.display_name,
                    place=self._place_name(src).lower()))

    def _move_stock(self, plan):
        self._check_stock(plan)
        Move = self.env["stock.move"].sudo()
        moves = Move
        for product, qty, src, dst in plan:
            if float_compare(qty, 0, precision_rounding=product.uom_id.rounding) <= 0:
                continue
            moves |= Move.create({
                "product_id": product.id, "product_uom_qty": qty, "product_uom": product.uom_id.id,
                "location_id": src.id, "location_dest_id": dst.id, "company_id": self.company_id.id,
                "origin": self.name, "hms_document_id": self.id, "date": fields.Datetime.now(),
            })
        if moves:
            moves._action_confirm()
            moves._action_assign()
            for move in moves:
                move.quantity = move.product_uom_qty
            moves.picked = True
            moves._action_done()
        return moves

    def _post_entry(self, items, memo):
        """items: [(account, amount, cost centre, label)], amount > 0 debit, < 0 credit."""
        currency = self.currency_id
        lines = []
        for account, amount, cost_centre, label in items:
            amount = currency.round(amount)
            if currency.is_zero(amount):
                continue
            lines.append(Command.create({
                "account_id": account.id, "name": label,
                "debit": amount if amount > 0 else 0.0, "credit": -amount if amount < 0 else 0.0,
                "analytic_distribution": {str(cost_centre.id): 100} if cost_centre else False,
            }))
        if not lines:
            return self.env["account.move"]
        company = self.company_id
        company = company.sudo()
        journal = company.account_stock_journal_id or self.env["account.journal"].sudo().search(
            [("type", "=", "general"), ("company_id", "=", company.id)], limit=1)
        move = self.env["account.move"].sudo().create({
            "move_type": "entry", "journal_id": journal.id, "date": self.date, "company_id": company.id,
            "ref": f"{self.name}: {memo}", "line_ids": lines,
        })
        move._post()
        return move

    def _set_costs(self):
        for line in self.line_ids:
            if not line.unit_cost or line.document_id.doc_type in ("gin", "wst", "wo"):
                line._sys().unit_cost = line.product_id.standard_price

    # ------------------------------------------------------------ goods issue
    def action_issue(self):
        """Storekeeper issues the goods: stock leaves the store and is charged to the department."""
        self._check_group(STK, message=self.env._("Only the storekeeper issues goods."))
        for doc in self:
            doc._check_draft("gin")
            if not doc.department_id:
                raise UserError(self.env._("Choose the department that takes the goods."))
            store = doc.store_id or doc._main_store()
            dest, account = doc.department_id._issue_target()
            if dest == store.location_id:
                raise UserError(self.env._("%s already keeps its stock in the %s.", doc.department_id.name, store.name))
            doc._set_costs()
            moves = doc._move_stock([(l.product_id, l.quantity, store.location_id, dest) for l in doc.line_ids])
            dept = doc.department_id
            items = []
            for l in doc.line_ids:
                items.append((account, l.value, dept._cost_centre_for(account), l.product_id.display_name))
                items.append((store.account_id, -l.value, store._cost_centre_for(store.account_id),
                              l.product_id.display_name))
            entry = doc._post_entry(items, self.env._("goods issued to %s", dept.name))
            doc._sys().write({"state": "posted", "store_id": store.id, "location_src_id": store.location_id.id,
                              "location_dest_id": dest.id, "charge_account_id": account.id,
                              "account_move_id": entry.id})
            doc.message_post(body=self.env._("Issued %(n)s item(s) to %(dept)s, LKR %(v)s.", n=len(doc.line_ids),
                                             dept=dept.name, v=f"{doc.amount:,.2f}"))
        return True

    def _check_draft(self, doc_type):
        self.ensure_one()
        if self.doc_type != doc_type:
            raise UserError(self.env._("This action does not apply to a %s.", dict(DOC_TYPES)[self.doc_type].lower()))
        if self.state != "draft":
            raise UserError(self.env._("%s has already been sent or posted.", self.name))
        if self.line_ids.filtered(lambda l: l.quantity < 0):
            raise UserError(self.env._("Quantities cannot be negative."))
        lines = self.line_ids.filtered(lambda l: l.quantity > 0)
        if not lines:
            raise UserError(self.env._("Add at least one item with a quantity."))
        (self.line_ids - lines).unlink()

    # ------------------------------------------------------------ return to stores
    def action_send_return(self):
        """A department sends unused goods back; nothing moves until the storekeeper inspects them."""
        self._check_group(REQ, message=self.env._("Your role cannot return goods to the stores."))
        for doc in self:
            doc._check_draft("grt")
            gin = doc.gin_id
            if not gin or gin.state != "posted":
                raise UserError(self.env._("Choose the goods issue note the goods came on."))
            for l in doc.line_ids:
                if not l.gin_line_id or l.gin_line_id.document_id != gin:
                    raise UserError(self.env._("%s was not issued on %s.", l.product_id.display_name, gin.name))
                if float_compare(l.quantity, l.gin_line_id.returnable_qty, precision_rounding=l.uom_id.rounding) > 0:
                    raise UserError(self.env._("Only %(q)s %(u)s of %(p)s can come back against %(g)s.",
                                               q=f"{l.gin_line_id.returnable_qty:g}", u=l.uom_id.name,
                                               p=l.product_id.display_name, g=gin.name))
                l._sys().write({"unit_cost": l.gin_line_id.unit_cost, "accepted_qty": l.quantity})
            doc._sys().write({"state": "waiting", "department_id": gin.department_id.id})
            doc.message_post(body=self.env._("Sent to the stores for inspection."))
        return True

    def action_inspect(self):
        """Storekeeper records what is accepted. Only that quantity goes back into the store."""
        self._check_group(STK, message=self.env._("Only the storekeeper inspects returned goods."))
        for doc in self:
            if doc.doc_type != "grt" or doc.state != "waiting":
                raise UserError(self.env._("%s is not waiting for inspection.", doc.name))
            for l in doc.line_ids:
                if l.accepted_qty < 0 or float_compare(l.accepted_qty, l.quantity,
                                                       precision_rounding=l.uom_id.rounding) > 0:
                    raise UserError(self.env._("Accepted quantity of %s must be between 0 and %s.",
                                               l.product_id.display_name, f"{l.quantity:g}"))
            rejected = any(l.accepted_qty < l.quantity for l in doc.line_ids)
            if rejected and not (doc.inspection_note or "").strip():
                raise UserError(self.env._("Say in the inspection note why part of it is not accepted."))
            gin = doc.gin_id
            src, dest = gin.location_dest_id, gin.location_src_id
            moves = doc._move_stock([(l.product_id, l.accepted_qty, src, dest) for l in doc.line_ids])
            dept = gin.department_id
            store = gin.store_id
            items = []
            for l in doc.line_ids:
                value = l.accepted_qty * l.unit_cost
                items.append((store.account_id, value, store._cost_centre_for(store.account_id), l.product_id.display_name))
                items.append((gin.charge_account_id, -value, dept._cost_centre_for(gin.charge_account_id),
                              l.product_id.display_name))
            entry = doc._post_entry(items, self.env._("returned from %s (%s)", dept.name, gin.name))
            accepted = any(l.accepted_qty > 0 for l in doc.line_ids)
            doc._sys().write({"state": "posted" if accepted else "rejected", "inspected_by": self.env.user.id,
                              "location_src_id": src.id, "location_dest_id": dest.id,
                              "charge_account_id": gin.charge_account_id.id, "account_move_id": entry.id,
                              "store_id": store.id})
            doc.message_post(body=self.env._("Inspected: %s.", ", ".join(
                f"{l.product_id.display_name} {l.accepted_qty:g} of {l.quantity:g} accepted" for l in doc.line_ids)))
        return True

    # ------------------------------------------------------------ wastage and write-off
    def action_report(self):
        """Department reports wastage or breakage. Small losses post at once; bigger ones go for approval."""
        self._check_group(REQ, message=self.env._("Your role cannot report wastage."))
        for doc in self:
            doc._check_draft("wst")
            if not doc.department_id:
                raise UserError(self.env._("Choose the department."))
            doc._sys().store_id = doc.store_id or doc.department_id.store_id or doc._main_store()
            doc._check_stock([(l.product_id, l.quantity, doc.store_id.location_id, None) for l in doc.line_ids])
            doc._set_costs()
            if doc.needs_approval:
                doc._sys().state = "waiting"
                doc.message_post(body=self.env._(
                    "Reported. Above the limit, so a department manager approves it (LKR %s).", f"{doc.amount:,.2f}"))
            else:
                doc._post_loss()
                doc.message_post(body=self.env._("Reported and posted straight away (within the limit)."))
        return True

    def action_request_writeoff(self):
        self._check_group(STK, message=self.env._("Only the storekeeper requests a stock write-off."))
        for doc in self:
            doc._check_draft("wo")
            if not doc.store_id:
                raise UserError(self.env._("Choose the store the stock is in."))
            if not doc.reason_id:
                raise UserError(self.env._("Choose the reason."))
            doc._check_stock([(l.product_id, l.quantity, doc.store_id.location_id, None) for l in doc.line_ids])
            doc._set_costs()
            doc._sys().state = "waiting"
            doc.message_post(body=self.env._("Sent for approval: LKR %s.", f"{doc.amount:,.2f}"))
        return True

    def _decision_problem(self):
        self.ensure_one()
        if self.requested_by == self.env.user:
            return self.env._("Nobody approves a report or request they raised themselves.")
        if self.env.su:
            return False
        if self.doc_type == "wo" and not self.env.user.has_group(FC):
            return self.env._("Write-offs are approved by the Financial Controller or the GM.")
        if self.doc_type == "wst" and not self.env.user.has_group(WASTE):
            return self.env._("Wastage above the limit is approved by a department manager.")
        return False

    def hms_decide(self, approve, note):
        for doc in self:
            if doc.state != "waiting" or doc.doc_type not in ("wst", "wo"):
                raise UserError(self.env._("%s is not waiting for approval.", doc.name))
            problem = doc._decision_problem()
            if problem:
                raise UserError(problem)
            note = (note or "").strip()
            if not approve and not note:
                raise UserError(self.env._("Give the reason for rejecting it."))
            vals = {"approved_by": self.env.user.id, "approved_on": fields.Datetime.now(), "decision_note": note or False}
            if approve:
                doc._sys().write(vals)
                doc._set_costs()
                doc._post_loss()
            else:
                vals["state"] = "rejected"
                doc._sys().write(vals)
            doc.message_post(body=(self.env._("Approved") if approve else self.env._("Rejected"))
                             + (f": {note}" if note else ""))
        return True

    def _post_loss(self):
        self.ensure_one()
        store = self.store_id
        company = self.company_id
        if self.doc_type == "wst":
            account, cost_centre = company.hms_wastage_account_id, self.department_id.cost_centre_id
            memo = self.env._("wastage and breakage, %s", self.department_id.name)
        else:
            account, cost_centre = company.hms_writeoff_account_id, store.cost_centre_id
            memo = self.env._("stock write-off, %s", self.reason_id.name or "")
        dest = company.hms_loss_location_id
        self._move_stock([(l.product_id, l.quantity, store.location_id, dest) for l in self.line_ids])
        items = []
        for l in self.line_ids:
            items.append((account, l.value, cost_centre, l.product_id.display_name))
            items.append((store.account_id, -l.value, store._cost_centre_for(store.account_id), l.product_id.display_name))
        entry = self._post_entry(items, memo)
        self._sys().write({"state": "posted", "location_src_id": store.location_id.id, "location_dest_id": dest.id,
                           "charge_account_id": account.id, "account_move_id": entry.id})

    def action_record_disposal(self):
        self._check_group(STK, message=self.env._("Only the storekeeper records the disposal."))
        for doc in self:
            if doc.doc_type != "wo" or doc.state != "posted":
                raise UserError(self.env._("Only an approved write-off is disposed of."))
            if not doc.disposal_method or not (doc.witness or "").strip():
                raise UserError(self.env._("Say how the goods were disposed of and name the witness."))
            doc._sys().write({"state": "disposed", "disposed_by": self.env.user.id,
                              "disposed_on": fields.Datetime.now()})
            doc.message_post(body=self.env._("Disposed: %(how)s, witnessed by %(who)s.",
                                             how=dict(DISPOSAL)[doc.disposal_method], who=doc.witness))
        return True

    # ------------------------------------------------------------ purchase return
    def action_return_to_supplier(self):
        self._check_group(STK, PUR, message=self.env._("Only the storekeeper or purchasing returns goods to a supplier."))
        for doc in self:
            doc._check_draft("prt")
            doc._do_purchase_return()
        return True

    def _do_purchase_return(self):
        self.ensure_one()
        pick = self.picking_id
        if not pick or pick.state != "done" or not pick.purchase_id:
            raise UserError(self.env._("Choose the goods received note of a purchase order."))
        po = pick.purchase_id
        plan = []
        for l in self.line_ids:
            move = l.purchase_move_id
            if not move or move.picking_id != pick:
                raise UserError(self.env._("%s was not received on %s.", l.product_id.display_name, pick.name))
            if float_compare(l.quantity, self._returnable(move), precision_rounding=l.uom_id.rounding) > 0:
                raise UserError(self.env._("Only %(q)s %(u)s of %(p)s can still be returned against %(g)s.",
                                           q=f"{self._returnable(move):g}", u=l.uom_id.name,
                                           p=l.product_id.display_name, g=pick.name))
            l._sys().unit_cost = move.purchase_line_id.price_unit
            plan.append((l.product_id, l.quantity, move.location_dest_id, None))
        self._check_stock(plan)
        new_pick = self._return_picking(pick, {l.purchase_move_id: l.quantity for l in self.line_ids})
        refund, note = self._supplier_credit(po)
        self._sys().write({"state": "posted", "return_picking_id": new_pick.id, "refund_id": refund.id,
                           "accounting_note": note, "location_src_id": pick.location_dest_id.id,
                           "location_dest_id": pick.location_id.id})
        self.message_post(body=self.env._("Returned to %(s)s on %(p)s. %(n)s", s=po.partner_id.name,
                                          p=new_pick.name, n=note))

    def _return_picking(self, pick, quantities):
        """Return goods with the standard return, so the purchase order's received quantity drops."""
        wizard = self.env["stock.return.picking"].sudo().with_context(
            active_id=pick.id, active_ids=pick.ids, active_model="stock.picking").create({"picking_id": pick.id})
        for line in wizard.product_return_moves:
            line.quantity = quantities.get(line.move_id, 0.0)
            line.to_refund = True
        wizard.product_return_moves.filtered(lambda l: not l.quantity).unlink()
        new_pick = wizard._create_return()
        new_pick.origin = f"{self.name} ({pick.name})"
        new_pick.action_assign()
        for move in new_pick.move_ids:
            move.quantity = move.product_uom_qty
        new_pick.move_ids.picked = True
        new_pick.move_ids.hms_document_id = self.id
        new_pick.with_context(skip_backorder=True, cancel_backorder=True)._action_done()
        return new_pick

    def _supplier_credit(self, po):
        """Billed already: a credit against the supplier (set against the bill if it is still open).
        Not billed yet: nothing to post, the bill must match the received quantity less this return."""
        po = po.sudo()
        bills = po.invoice_ids.filtered(lambda m: m.move_type == "in_invoice" and m.state == "posted")
        over = po.order_line.filtered(
            lambda l: float_compare(l.qty_invoiced, l.qty_received, precision_rounding=l.product_uom_id.rounding) > 0)
        if not bills or not over:
            return self.env["account.move"], self.env._(
                "Not billed yet: the supplier's bill must be for the quantity received less this return.")
        before = po.invoice_ids
        po.action_create_invoice()
        refund = (po.invoice_ids - before).filtered(lambda m: m.move_type == "in_refund")[:1]
        if not refund:
            return self.env["account.move"], self.env._("No credit was needed.")
        refund.write({"invoice_date": self.date, "ref": self.env._("%s, supplier credit note to follow", self.name)})
        refund.action_post()
        open_bills = bills.filtered(lambda b: not b.currency_id.is_zero(b.amount_residual))
        payable = lambda moves: moves.line_ids.filtered(
            lambda l: l.account_id.account_type == "liability_payable" and not l.reconciled)
        if open_bills:
            (payable(refund) | payable(open_bills)).reconcile()
            return refund, self.env._("Deducted from the open supplier bill %(b)s (LKR %(v)s).",
                                      b=", ".join(open_bills.mapped("name")), v=f"{refund.amount_total:,.2f}")
        return refund, self.env._("The bill is already paid: the supplier owes LKR %s until their credit note "
                                  "or a refund arrives.", f"{refund.amount_total:,.2f}")

    # ------------------------------------------------------------ reversal
    def hms_reverse(self, reason):
        self._check_group(FC, message=self.env._("Only the Financial Controller or the GM reverses posted stock documents."))
        reason = (reason or "").strip()
        if not reason:
            raise UserError(self.env._("Give the reason for the reversal."))
        reversals = self.browse()
        for doc in self:
            if doc.state not in ("posted", "disposed") or doc.doc_type == "rev":
                raise UserError(self.env._("Only a posted document can be reversed."))
            if doc.doc_type == "gin" and doc.return_ids.filtered(lambda r: r.state in ("waiting", "posted")):
                raise UserError(self.env._("Goods from %s have been returned. Reverse or finish those returns first.",
                                           doc.name))
            rev = self.create({
                "doc_type": "rev", "reversed_id": doc.id, "company_id": doc.company_id.id,
                "department_id": doc.department_id.id, "store_id": doc.store_id.id, "remarks": reason,
                "line_ids": [Command.create({"product_id": l.product_id.id, "quantity": l.quantity,
                                             "accepted_qty": l.accepted_qty, "unit_cost": l.unit_cost})
                             for l in doc.line_ids],
            })
            if doc.doc_type == "prt":
                rev._reverse_purchase_return(doc)
            else:
                done = doc.stock_move_ids.filtered(lambda m: m.state == "done")
                rev._move_stock([(m.product_id, m.quantity, m.location_dest_id, m.location_id) for m in done])
            entry = self.env["account.move"]
            if doc.account_move_id:
                entry = doc.account_move_id.sudo()._reverse_moves(
                    [{"date": rev.date, "ref": self.env._("%(r)s: reversal of %(d)s", r=rev.name, d=doc.name)}],
                    cancel=True)
            rev._sys().write({"state": "posted", "account_move_id": entry.id, "reversal_reason": reason,
                              "location_src_id": doc.location_dest_id.id, "location_dest_id": doc.location_src_id.id})
            doc._sys().write({"state": "reversed", "reversal_id": rev.id, "reversal_reason": reason})
            doc.message_post(body=self.env._("Reversed by %(r)s: %(why)s", r=rev.name, why=reason))
            reversals |= rev
        return reversals

    def _reverse_purchase_return(self, doc):
        back = doc.return_picking_id
        quantities = {m: m.quantity for m in back.move_ids if m.state == "done"}
        self._return_picking(back, quantities)
        refund = doc.refund_id.sudo()
        if refund and refund.state == "posted":
            refund.line_ids.filtered(lambda l: l.account_id.account_type == "liability_payable").remove_move_reconcile()
            refund._reverse_moves([{"date": self.date, "invoice_date": self.date,
                                    "ref": self.env._("%(r)s: reversal of %(d)s", r=self.name, d=doc.name)}],
                                  cancel=True)

    def action_open_decision(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "hms.stock.decision.wizard", "view_mode": "form",
                "name": self.env._("Approve or reject %s", self.name),
                "target": "new", "context": {"default_document_id": self.id}}

    def action_open_reverse(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "hms.stock.reverse.wizard", "view_mode": "form",
                "name": self.env._("Reverse %s", self.name),
                "target": "new", "context": {"default_document_id": self.id}}

    def action_open_entry(self):
        self.ensure_one()
        moves = self.account_move_id | self.refund_id
        return {"type": "ir.actions.act_window", "res_model": "account.move", "view_mode": "list,form",
                "domain": [("id", "in", moves.ids)], "name": self.env._("Accounting")}


class StockDocumentLine(models.Model):
    _name = "hms.stock.document.line"
    _description = "Stores document line"
    _order = "id"

    document_id = fields.Many2one("hms.stock.document", required=True, ondelete="cascade", index=True)
    doc_type = fields.Selection(related="document_id.doc_type")
    state = fields.Selection(related="document_id.state")
    company_id = fields.Many2one(related="document_id.company_id")
    currency_id = fields.Many2one(related="document_id.currency_id")
    product_id = fields.Many2one("product.product", "Item", required=True,
                                 domain="[('is_storable', '=', True), ('active', '=', True)]")
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    quantity = fields.Float(digits="Product Unit", required=True, default=1.0)
    accepted_qty = fields.Float("Accepted", digits="Product Unit")
    unit_cost = fields.Float("Unit cost", digits="Product Price")
    value = fields.Monetary(compute="_compute_value", store=True)
    on_hand = fields.Float("In the store", compute="_compute_on_hand", digits="Product Unit")
    gin_line_id = fields.Many2one("hms.stock.document.line", "Issued on")
    purchase_move_id = fields.Many2one("stock.move", "Received on")
    return_line_ids = fields.One2many("hms.stock.document.line", "gin_line_id", readonly=True)
    returnable_qty = fields.Float("Returnable", compute="_compute_returnable_qty", digits="Product Unit")

    @api.depends("quantity", "accepted_qty", "unit_cost", "document_id.doc_type", "product_id")
    def _compute_value(self):
        for line in self:
            qty = line.accepted_qty if line.document_id.doc_type == "grt" else line.quantity
            cost = line.unit_cost or (line.product_id.standard_price if line.document_id.doc_type in ("gin", "wst", "wo")
                                      else 0.0)
            line.value = line.document_id.currency_id.round(qty * cost) if line.document_id.currency_id else qty * cost

    @api.depends("product_id", "document_id.store_id", "document_id.doc_type")
    def _compute_on_hand(self):
        for line in self:
            store = line.document_id.store_id
            if line.document_id.doc_type == "gin" and not store:
                store = line.document_id._main_store()
            loc = store.location_id
            line.on_hand = (line.product_id.sudo().with_context(location=loc.id).qty_available
                            if loc and line.product_id else 0.0)

    @api.depends("quantity", "return_line_ids.quantity", "return_line_ids.accepted_qty", "return_line_ids.state")
    def _compute_returnable_qty(self):
        for line in self:
            taken = 0.0
            for r in line.return_line_ids:
                if r.state == "waiting":
                    taken += r.quantity
                elif r.state == "posted":
                    taken += r.accepted_qty
            line.returnable_qty = line.quantity - taken

    def _sys(self):
        return self.with_context(hms_stock_system=True)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.context.get("hms_stock_system") and lines.filtered(lambda l: l.document_id.state != "draft"):
            raise UserError(self.env._("Items are added only while the document is a draft."))
        return lines

    def write(self, vals):
        if not self.env.context.get("hms_stock_system"):
            for line in self:
                doc = line.document_id
                if doc.state == "draft":
                    continue
                if doc.doc_type == "grt" and doc.state == "waiting" and set(vals) <= {"accepted_qty"}:
                    if not (self.env.su or self.env.user.has_group(STK)):
                        raise UserError(self.env._("Only the storekeeper records the accepted quantity."))
                    continue
                raise UserError(self.env._("%s is no longer a draft, so its items cannot change.", doc.name))
        return super().write(vals)

    def unlink(self):
        if not self.env.context.get("hms_stock_system") and self.filtered(lambda l: l.document_id.state != "draft"):
            raise UserError(self.env._("Items are removed only while the document is a draft."))
        return super().unlink()
