from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

HK_STATUS = [
    ("vc", "Vacant clean (Ready)"),
    ("ins", "Inspected (Ready)"),
    ("vd", "Vacant dirty"),
    ("uc", "Under cleaning"),
    ("oc", "Occupied clean"),
    ("od", "Occupied dirty"),
    ("ooo", "Out of order"),
    ("oos", "Out of service"),
    ("um", "Under maintenance"),
]
READY = ("vc", "ins")
NEEDS_REASON = ("ooo", "oos", "um")
HK_GROUPS = ("cassandra_hotel.group_hms_hk_supervisor",)
HK_FIELDS = {"hk_status", "hk_reason"}


class HotelRoom(models.Model):
    _inherit = "hms.room"

    hk_status = fields.Selection(HK_STATUS, "Room status", default="vc", required=True, index=True)
    hk_reason = fields.Char("Status reason", help="Why the room is out of order / out of service / under maintenance")
    hk_ready = fields.Boolean("Ready to sell", compute="_compute_hk_ready", store=True)
    hk_changed_by = fields.Many2one("res.users", "Status changed by", readonly=True)
    hk_changed_on = fields.Datetime("Status changed on", readonly=True)
    hk_log_ids = fields.One2many("hms.room.status.log", "room_id", "Status history", readonly=True)
    hk_color = fields.Integer(compute="_compute_hk_color")

    @api.depends("hk_status")
    def _compute_hk_ready(self):
        for room in self:
            room.hk_ready = room.hk_status in READY

    @api.depends("hk_status")
    def _compute_hk_color(self):
        colors = {"vc": 10, "ins": 10, "vd": 2, "uc": 3, "oc": 4, "od": 2, "ooo": 1, "oos": 1, "um": 9}
        for room in self:
            room.hk_color = colors.get(room.hk_status, 0)

    def write(self, vals):
        if HK_FIELDS & set(vals) and not self.env.su:
            if not any(self.env.user.has_group(g) for g in HK_GROUPS):
                raise AccessError(self.env._(
                    "Only the Housekeeping Supervisor or Housekeeping Manager can change room status."
                ))
        if "hk_status" not in vals:
            return super().write(vals)
        new = vals["hk_status"]
        if new in NEEDS_REASON and not (vals.get("hk_reason") or "").strip():
            raise UserError(self.env._("Give a reason for %s.", dict(HK_STATUS)[new]))
        if new not in NEEDS_REASON:
            vals.setdefault("hk_reason", False)
        logs = [
            {"room_id": room.id, "old_status": room.hk_status, "new_status": new, "reason": vals.get("hk_reason")}
            for room in self if room.hk_status != new
        ]
        vals.update({"hk_changed_by": self.env.uid, "hk_changed_on": fields.Datetime.now()})
        result = super().write(vals)
        if logs:
            self.env["hms.room.status.log"].sudo().create(logs)
        return result

    def action_open_status_wizard(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Change room status"),
            "res_model": "hms.room.status.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_room_ids": self.ids},
        }


class RoomStatusLog(models.Model):
    _name = "hms.room.status.log"
    _description = "Room status change"
    _order = "date desc, id desc"

    room_id = fields.Many2one("hms.room", required=True, ondelete="cascade", index=True)
    building_id = fields.Many2one(related="room_id.building_id", store=True)
    old_status = fields.Selection(HK_STATUS, "From")
    new_status = fields.Selection(HK_STATUS, "To", required=True)
    reason = fields.Char()
    user_id = fields.Many2one("res.users", "Changed by", default=lambda self: self.env.uid, required=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
