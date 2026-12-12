import re
from urllib.parse import quote

from odoo import api, fields, models
from odoo.exceptions import UserError

from .requisition import FBM, GM

PURCHASING = "cassandra_purchase.group_hms_purchasing"


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    hms_requisition_id = fields.Many2one("hms.purchase.requisition", "Requisition", readonly=True, copy=False,
                                         index=True)
    hms_covered = fields.Boolean("Covered by its requisition", compute="_compute_hms_route")
    hms_route = fields.Char("Approval", compute="_compute_hms_route")
    hms_submitted_by = fields.Many2one("res.users", "Sent for approval by", readonly=True, copy=False)
    hms_rejected = fields.Boolean("Rejected", readonly=True, copy=False)
    hms_reject_reason = fields.Text("Why it was rejected", readonly=True, copy=False)
    hms_approved_by = fields.Many2one("res.users", "Approved by", readonly=True, copy=False)
    hms_snapshot_id = fields.Many2one("ir.attachment", "Original PO (PDF)", readonly=True, copy=False)
    hms_share_log_ids = fields.One2many("hms.po.share", "order_id", "Printed and shared", readonly=True)

    # ------------------------------------------------------------ approval rule
    def _hms_net_lkr(self):
        self.ensure_one()
        return self.currency_id._convert(self.amount_untaxed, self.company_id.currency_id, self.company_id,
                                         self.date_order or fields.Date.today())

    @api.depends("amount_untaxed", "hms_requisition_id.amount", "hms_requisition_id.state")
    def _compute_hms_route(self):
        for po in self:
            pr = po.hms_requisition_id
            net = po._hms_net_lkr()
            limit = pr.amount * (1 + po.company_id.hms_po_tolerance / 100.0) if pr else 0.0
            po.hms_covered = bool(pr) and pr.state == "approved" and net <= limit + 0.01
            if po.hms_covered:
                po.hms_route = self.env._("Covered by %(p)s (approved by %(u)s): approved as soon as it is confirmed.",
                                          p=pr.name, u=pr.approved_by.name)
            else:
                who = self.env._("the F&B Manager") if net <= po.company_id.hms_pr_limit else self.env._("the GM")
                if pr:
                    po.hms_route = self.env._(
                        "This PO is more than %(t)s%% above %(p)s, so it goes to %(who)s for approval before it can be "
                        "printed, sent or received.", t=f"{po.company_id.hms_po_tolerance:g}", p=pr.name, who=who)
                else:
                    po.hms_route = self.env._(
                        "This PO goes to %s for approval before it can be printed, sent or received.", who)

    def _hms_approval_problem(self):
        """Why the current user cannot approve this PO (False if they can)."""
        self.ensure_one()
        user = self.env.user
        if self.hms_submitted_by == user or (not self.hms_submitted_by and self.create_uid == user and not self.env.su):
            return self.env._("Nobody approves their own purchase order.")
        if user.has_group(GM):
            return False
        if user.has_group(FBM) and self._hms_net_lkr() <= self.company_id.hms_pr_limit:
            return False
        return self.env._("This purchase order needs the GM (above LKR %s) or the F&B Manager.",
                          f"{self.company_id.hms_pr_limit:,.2f}")

    def _approval_allowed(self):
        self.ensure_one()
        if self.env.su and self.env.context.get("hms_force_approve"):
            return True
        if self.state in ("draft", "sent") and self.hms_covered:
            return True
        if self.state in ("draft", "sent"):
            return False  # always goes to "to approve" first
        return not self._hms_approval_problem()

    def button_confirm(self):
        for po in self.filtered(lambda p: p.state in ("draft", "sent")):
            po.write({"hms_submitted_by": self.env.uid, "hms_rejected": False})
        result = super().button_confirm()
        for po in self.filtered(lambda p: p.state == "to approve"):
            po.message_post(body=po.hms_route)
        return result

    def button_approve(self, force=False):
        for po in self.filtered(lambda p: p.state == "to approve"):
            problem = po._hms_approval_problem()
            if problem:
                raise UserError(problem)
        approver = self.env.user
        result = super().button_approve(force=force)
        for po in self.filtered(lambda p: p.state == "purchase" and not p.hms_approved_by):
            covered = po.hms_covered
            po.hms_approved_by = po.hms_requisition_id.approved_by if covered else approver
            po._hms_snapshot()
            if po.hms_requisition_id and po.hms_requisition_id.state == "approved":
                po.hms_requisition_id.sudo().state = "ordered"
                po.hms_requisition_id.sudo()._log("ordered", po.name)
        return result

    def action_hms_reject(self, reason):
        self.ensure_one()
        if self.state != "to approve":
            raise UserError(self.env._("Only purchase orders waiting for approval can be rejected."))
        problem = self._hms_approval_problem()
        if problem:
            raise UserError(problem)
        if not (reason or "").strip():
            raise UserError(self.env._("Give the reason."))
        self.write({"state": "draft", "hms_rejected": True, "hms_reject_reason": reason})
        self.message_post(body=self.env._("Rejected by %(u)s: %(r)s. Edit it and confirm again.", u=self.env.user.name, r=reason))
        return True

    def action_open_reject(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Reject %s", self.name),
            "res_model": "hms.po.reject.wizard", "view_mode": "form", "target": "new",
            "context": {"default_order_id": self.id},
        }

    # ------------------------------------------------------------ approved PO: snapshot, print, share
    def _hms_check_approved(self):
        for po in self:
            if po.state not in ("purchase", "done"):
                raise UserError(self.env._("Only approved purchase orders can be printed, shared or received."))

    def _hms_snapshot(self):
        """Keep the PDF as approved. Later prints show the live order; this one never changes."""
        for po in self:
            pdf, _type = self.env["ir.actions.report"].sudo()._render_qweb_pdf("purchase.action_report_purchase_order", po.ids)
            po.hms_snapshot_id = self.env["ir.attachment"].sudo().create({
                "name": f"{po.name} original.pdf", "raw": pdf, "mimetype": "application/pdf",
                "res_model": po._name, "res_id": po.id,
            })

    def _hms_log_share(self, channel, to=False):
        self.env["hms.po.share"].sudo().create([{"order_id": po.id, "channel": channel, "recipient": to or False}
                                                for po in self])

    def action_hms_print(self):
        self._hms_check_approved()
        self._hms_log_share("print")
        return self.env.ref("purchase.action_report_purchase_order").report_action(self)

    def action_hms_whatsapp(self):
        self.ensure_one()
        self._hms_check_approved()
        phone = re.sub(r"\D", "", self.partner_id.mobile or self.partner_id.phone or "") \
            if "mobile" in self.partner_id._fields else re.sub(r"\D", "", self.partner_id.phone or "")
        if phone.startswith("0"):
            phone = "94" + phone[1:]  # Sri Lankan local number
        link = self.get_base_url() + self.get_portal_url(report_type="pdf", download=True)
        text = self.env._("Purchase order %(po)s from %(c)s, LKR %(t)s. PDF: %(l)s",
                          po=self.name, c=self.company_id.name, t=f"{self.amount_total:,.2f}", l=link)
        self._hms_log_share("whatsapp", phone or self.env._("(number chosen in WhatsApp)"))
        self.message_post(body=self.env._("Shared on WhatsApp by %s.", self.env.user.name))
        return {"type": "ir.actions.act_url", "target": "new",
                "url": f"https://wa.me/{phone}?text={quote(text)}"}

    def print_quotation(self):
        if self.filtered(lambda p: p.state == "to approve"):
            raise UserError(self.env._("This purchase order is waiting for approval."))
        return super().print_quotation()

    def action_rfq_send(self):
        if self.filtered(lambda p: p.state == "to approve") and not self.env.context.get("hms_internal"):
            raise UserError(self.env._("This purchase order is waiting for approval."))
        return super().action_rfq_send()


class PurchaseOrderShare(models.Model):
    _name = "hms.po.share"
    _description = "Purchase order print or share"
    _order = "id desc"

    order_id = fields.Many2one("purchase.order", required=True, ondelete="cascade", index=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    user_id = fields.Many2one("res.users", default=lambda self: self.env.user, required=True)
    channel = fields.Selection([("print", "Printed / PDF"), ("whatsapp", "WhatsApp")], required=True)
    recipient = fields.Char()


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def button_validate(self):
        for picking in self.filtered(lambda p: p.purchase_id):
            if picking.purchase_id.state not in ("purchase", "done"):
                raise UserError(self.env._("%s is not approved: goods cannot be received against it.",
                                           picking.purchase_id.name))
        return super().button_validate()
