import re
from datetime import datetime, time

from odoo import api, fields, models
from odoo.exceptions import UserError


def parse_card_numbers(text):
    """Card numbers typed or scanned by the desk: separated by commas, spaces or new lines."""
    return [n for n in re.split(r"[\s,;]+", text or "") if n]


class KeyCard(models.Model):
    """A key card made in the hotel's own lock program (IEDL Management System) and recorded here.

    Cassandra HMS does not talk to the encoder: the desk makes the card in the lock program, then types
    or scans its card number here. Each card is kept against the room, the guest and the stay, with
    who issued it and when, and is marked cancelled on a room move, a lost card or check-out."""
    _name = "hms.key.card"
    _description = "Room key card"
    _order = "id desc"

    name = fields.Char("Key", readonly=True, default="New", copy=False)
    card_number = fields.Char("Card number", required=True, readonly=True, index=True,
                              help="The number shown by the lock program for this card")
    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="cascade", index=True)
    guest_name = fields.Char(related="reservation_id.guest_name", string="Guest")
    room_id = fields.Many2one("hms.room", required=True)
    encoded_by = fields.Many2one("res.users", "Issued by", default=lambda self: self.env.user, readonly=True)
    encoded_on = fields.Datetime("Issued on", default=fields.Datetime.now, readonly=True)
    expires_on = fields.Datetime("Valid until", readonly=True,
                                 help="Set the same check-out time on the card in the lock program")
    reason = fields.Selection([
        ("checkin", "Check-in"), ("extra", "Extra key"), ("reissue", "Replacement (lost card)"),
        ("move", "Room move"),
    ], default="checkin", readonly=True)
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
            vals["card_number"] = (vals.get("card_number") or "").strip()
            if not vals["card_number"]:
                raise UserError(self.env._("Type the card number shown by the lock program."))
            vals["name"] = self.env["ir.sequence"].next_by_code("hms.key.card") or "New"
        cards = super().create(vals_list)
        cards._check_card_in_use()
        return cards

    def _check_card_in_use(self):
        for card in self:
            other = self.sudo().search([("card_number", "=", card.card_number), ("state", "=", "active"),
                                        ("id", "!=", card.id)], limit=1)
            if other:
                raise UserError(self.env._(
                    "Card %(c)s is still active for room %(r)s (%(g)s). Cancel it first or use another card.",
                    c=card.card_number, r=other.room_id.name, g=other.reservation_id.guest_name))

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

    def _hms_issue_keys(self, cards, reason="checkin"):
        """Record cards made in the lock program. ``cards`` maps a room to its card numbers."""
        self.ensure_one()
        expiry = self._hms_key_expiry()
        vals = [{"reservation_id": self.id, "room_id": room.id, "card_number": number, "expires_on": expiry,
                 "reason": reason}
                for room, numbers in cards.items() for number in numbers]
        if not vals:
            raise UserError(self.env._("Type at least one card number."))
        return self.env["hms.key.card"].sudo().create(vals)

    def _hms_sync_keys(self):
        """After a room move in house: cancel the cards of rooms left. New cards are made in the lock
        program and recorded with Issue key."""
        for res in self.filtered(lambda r: r.state == "in_house"):
            active = res.key_card_ids.filtered(lambda k: k.state == "active")
            gone = active.filtered(lambda k: k.room_id not in res.room_ids)
            if gone:
                gone._hms_cancel("moved")
                res._hms_log(self.env._(
                    "Cards %(c)s cancelled after the room move. Make new cards in the lock program for room %(r)s "
                    "and record them with Issue key.", c=", ".join(gone.mapped("card_number")),
                    r=", ".join((res.room_ids - active.room_id).mapped("name"))))

    def action_record_keys(self, room_id, card_numbers, reason="extra"):
        """Issue key: extra card, or the cards for a new room after a move."""
        self.ensure_one()
        self._hms_check_key_rights()
        room = self._hms_key_room(room_id)
        numbers = parse_card_numbers(card_numbers)
        cards = self._hms_issue_keys({room: numbers}, reason)
        self._hms_log(self.env._("Key card(s) %(c)s recorded for room %(r)s", c=", ".join(numbers), r=room.name))
        return cards

    def action_lost_key(self, room_id, card_numbers):
        """Lost card: every active card of the room is cancelled and the replacements are recorded.
        Make the replacement in the lock program first (it locks out the old cards)."""
        self.ensure_one()
        self._hms_check_key_rights()
        room = self._hms_key_room(room_id)
        old = self.key_card_ids.filtered(lambda k: k.state == "active" and k.room_id == room)
        old._hms_cancel("lost")
        numbers = parse_card_numbers(card_numbers)
        self._hms_issue_keys({room: numbers}, "reissue")
        self._hms_log(self.env._("Lost card reported for room %(r)s: %(o)s cancelled, replaced by %(n)s",
                                 r=room.name, o=", ".join(old.mapped("card_number")) or "-", n=", ".join(numbers)))
        return True

    def _hms_key_room(self, room_id):
        room = self.env["hms.room"].browse(room_id) if room_id else self.room_ids[:1]
        if room not in self.room_ids:
            raise UserError(self.env._("Room %s is not on this booking.", room.name))
        return room

    def action_open_key_wizard(self):
        self.ensure_one()
        self._hms_check_key_rights()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Key cards"), "res_model": "hms.key.wizard",
            "view_mode": "form", "target": "new",
            "context": {"default_reservation_id": self.id, "default_mode": self.env.context.get("key_mode", "extra")},
        }

    def _hms_check_key_rights(self):
        if self.state != "in_house":
            raise UserError(self.env._("Key cards are recorded only for guests in house."))
        if not self.env.user.has_group("cassandra_frontdesk.group_hms_receptionist"):
            raise UserError(self.env._("Only the front desk issues key cards."))
