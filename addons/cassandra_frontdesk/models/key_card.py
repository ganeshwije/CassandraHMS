from datetime import datetime, time

from odoo import api, fields, models
from odoo.exceptions import UserError


class KeyCard(models.Model):
    """Every key card encoded for a room. The live door-lock encoder is connected
    once the lock brand and its SDK are confirmed (see ``_hms_encode``)."""
    _name = "hms.key.card"
    _description = "Room key card"
    _order = "id desc"

    name = fields.Char("Key", readonly=True, default="New", copy=False)
    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="cascade", index=True)
    room_id = fields.Many2one("hms.room", required=True)
    encoded_by = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    encoded_on = fields.Datetime(default=fields.Datetime.now, readonly=True)
    expires_on = fields.Datetime(readonly=True)
    state = fields.Selection([
        ("active", "Active"),
        ("moved", "Cancelled (room move)"),
        ("lost", "Cancelled (reported lost)"),
        ("checkout", "Cancelled (check-out)"),
    ], default="active", required=True, readonly=True)
    cancelled_on = fields.Datetime(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals["name"] = self.env["ir.sequence"].next_by_code("hms.key.card") or "New"
        cards = super().create(vals_list)
        cards._hms_encode()
        return cards

    def _hms_encode(self):
        """Hook for the door-lock encoder (brand still to be confirmed)."""
        return True

    def _hms_cancel(self, why):
        self.filtered(lambda k: k.state == "active").sudo().write({"state": why, "cancelled_on": fields.Datetime.now()})


class HotelReservation(models.Model):
    _inherit = "hms.reservation"

    key_card_ids = fields.One2many("hms.key.card", "reservation_id", "Key cards", readonly=True)
    active_key_count = fields.Integer(compute="_compute_active_key_count")

    def _compute_active_key_count(self):
        for res in self:
            res.active_key_count = len(res.key_card_ids.filtered(lambda k: k.state == "active"))

    def _hms_key_expiry(self):
        hours = self.company_id.hms_key_expiry or 12.0
        local = datetime.combine(self.departure_date, time(int(hours), int(round((hours % 1) * 60))))
        tz = self.env.user.tz or "Asia/Colombo"
        import pytz
        return pytz.timezone(tz).localize(local).astimezone(pytz.utc).replace(tzinfo=None)

    def _hms_issue_keys(self, rooms, per_room=1):
        self.ensure_one()
        expiry = self._hms_key_expiry()
        self.env["hms.key.card"].sudo().create([
            {"reservation_id": self.id, "room_id": room.id, "expires_on": expiry}
            for room in rooms for _i in range(max(1, per_room))
        ])

    def _hms_sync_keys(self):
        """After a room move in house: cancel keys of rooms left, encode keys for new rooms."""
        for res in self.filtered(lambda r: r.state == "in_house"):
            active = res.key_card_ids.filtered(lambda k: k.state == "active")
            gone = active.filtered(lambda k: k.room_id not in res.room_ids)
            per_room = max(1, len(active) // max(1, len(active.room_id))) if active else 2
            gone._hms_cancel("moved")
            new_rooms = res.room_ids - active.room_id
            if new_rooms:
                res._hms_issue_keys(new_rooms, per_room)

    def action_extra_key(self, room_id=False):
        self.ensure_one()
        self._hms_check_key_rights()
        room = self.env["hms.room"].browse(room_id) if room_id else self.room_ids[:1]
        self._hms_issue_keys(room)
        self._hms_log(self.env._("Extra key encoded for room %s", room.name))
        return True

    def action_lost_key(self, room_id=False):
        self.ensure_one()
        self._hms_check_key_rights()
        room = self.env["hms.room"].browse(room_id) if room_id else self.room_ids[:1]
        old = self.key_card_ids.filtered(lambda k: k.state == "active" and k.room_id == room)
        old._hms_cancel("lost")
        self._hms_issue_keys(room, len(old) or 1)
        self._hms_log(self.env._("Lost key reported for room %(r)s: %(n)s old key(s) cancelled, new key(s) encoded",
                                 r=room.name, n=len(old)))
        return True

    def _hms_check_key_rights(self):
        if self.state != "in_house":
            raise UserError(self.env._("Keys are encoded only for guests in house."))
        if not self.env.user.has_group("cassandra_frontdesk.group_hms_receptionist"):
            raise UserError(self.env._("Only the front desk encodes keys."))
