from odoo import api, fields, models
from odoo.exceptions import UserError

KINDS = [("upgrade", "Upgrade"), ("room_move", "Room move")]


class ChangeRequest(models.Model):
    """Changes that need the Front Office Manager: upgrades (rate change) and moving
    a DO NOT MOVE booking or changing its room category. Maker-checker: the person
    who asked never approves."""

    _name = "hms.change.request"
    _description = "Booking change request"
    _inherit = ["mail.thread"]
    _order = "id desc"

    name = fields.Char(readonly=True, default="New", copy=False)
    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="reservation_id.currency_id")
    kind = fields.Selection(KINDS, required=True)
    state = fields.Selection(
        [("pending", "Waiting for FOM"), ("approved", "Approved"), ("rejected", "Rejected")],
        default="pending", required=True, tracking=True,
    )
    reason = fields.Text(required=True)
    requested_by = fields.Many2one("res.users", default=lambda self: self.env.uid, readonly=True)
    approver_id = fields.Many2one("res.users", "Decided by", readonly=True)
    decided_on = fields.Datetime(readonly=True)
    auto_approved = fields.Boolean(help="Made by the Front Office Manager or GM, so applied at once.")
    # upgrade
    new_category_id = fields.Many2one("hms.room.category", "Upgrade to", domain=[("is_open_category", "=", False)])
    date_from = fields.Date("From night")
    fee = fields.Monetary("Extra per room per night (net)", currency_field="currency_id")
    # room move
    from_room_id = fields.Many2one("hms.room", "From room")
    to_room_id = fields.Many2one("hms.room", "To room")
    summary = fields.Char(compute="_compute_summary")

    @api.depends("kind", "new_category_id", "date_from", "fee", "from_room_id", "to_room_id")
    def _compute_summary(self):
        for req in self:
            if req.kind == "upgrade":
                req.summary = self.env._(
                    "Upgrade to %(cat)s from %(d)s, +%(fee)s per room per night",
                    cat=req.new_category_id.name or "?", d=req.date_from or "?", fee=req.fee,
                )
            else:
                req.summary = self.env._(
                    "Room %(a)s → %(b)s", a=req.from_room_id.name or "—", b=req.to_room_id.name or "?")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "New") == "New":
                vals["name"] = self.env["ir.sequence"].next_by_code("hms.change.request") or "New"
        return super().create(vals_list)

    def _check_decider(self):
        if not self.env.user.has_group("cassandra_hotel.group_hms_fom"):
            raise UserError(self.env._("Only the Front Office Manager or GM approves booking changes."))
        for req in self:
            if req.state != "pending":
                raise UserError(self.env._("%s is already decided.", req.name))
            if req.requested_by == self.env.user:
                raise UserError(self.env._("You asked for %s, so someone else must approve it.", req.name))

    def action_approve(self):
        self._check_decider()
        for req in self:
            req._apply()
            req.sudo().write({"state": "approved", "approver_id": self.env.uid, "decided_on": fields.Datetime.now()})
        return True

    def action_reject(self):
        self._check_decider()
        self.sudo().write({"state": "rejected", "approver_id": self.env.uid, "decided_on": fields.Datetime.now()})
        for req in self:
            req.reservation_id._hms_log(self.env._("%(r)s rejected: %(s)s", r=req.name, s=req.summary))
        return True

    def _apply(self):
        self.ensure_one()
        res = self.reservation_id.sudo()
        reason = f"{self.name}: {self.reason}"
        if self.kind == "upgrade":
            res._hms_apply_upgrade(self.new_category_id, self.date_from, self.fee, reason)
        else:
            res._hms_apply_room_move(self.from_room_id, self.to_room_id, reason)
        res._hms_log(self.env._("%(r)s approved: %(s)s", r=self.name, s=self.summary))
