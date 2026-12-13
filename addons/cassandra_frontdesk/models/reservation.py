from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

READY = ("vc", "ins")
IN_HOUSE_STATES = ("in_house", "checked_out")


class HotelReservation(models.Model):
    _inherit = "hms.reservation"

    state = fields.Selection(
        selection_add=[("in_house", "In house"), ("checked_out", "Checked out"), ("cancelled",)],
        ondelete={"in_house": "set default", "checked_out": "set default"},
    )
    checked_in_on = fields.Datetime("Checked in on", readonly=True, copy=False)
    checked_in_by = fields.Many2one("res.users", readonly=True, copy=False)
    checked_out_on = fields.Datetime("Checked out on", readonly=True, copy=False)
    checked_out_date = fields.Date("Check-out business date", readonly=True, copy=False)
    checked_out_by = fields.Many2one("res.users", readonly=True, copy=False)
    registration_ids = fields.One2many("hms.guest.registration", "reservation_id", "Registration cards")
    guarantee = fields.Char("Guarantee at check-in", readonly=True, copy=False)
    is_arrival_today = fields.Boolean(compute="_compute_today_flags", search="_search_arrival_today")
    is_departure_today = fields.Boolean(compute="_compute_today_flags", search="_search_departure_today")

    # ------------------------------------------------------------ today
    def _compute_today_flags(self):
        for res in self:
            today = res.company_id._hms_today()
            res.is_arrival_today = res.arrival_date == today
            res.is_departure_today = res.departure_date == today

    def _today_domain(self, fname, operator, value):
        if operator in ("in", "not in"):
            positive = (True in value) == (operator == "in")
        else:
            positive = bool(value) == (operator == "=")
        return [(fname, "=" if positive else "!=", self.env.company._hms_today())]

    def _search_arrival_today(self, operator, value):
        return self._today_domain("arrival_date", operator, value)

    def _search_departure_today(self, operator, value):
        return self._today_domain("departure_date", operator, value)

    # ------------------------------------------------------------ rack / rooms
    @api.model
    def _hms_rack_states(self):
        return tuple(super()._hms_rack_states()) + IN_HOUSE_STATES

    def _room_problems(self, to_room, from_room=None):
        problems = super()._room_problems(to_room, from_room)
        if self.state == "checked_out":
            problems.append(self.env._("The guest has checked out."))
        today = self.company_id._hms_today()
        same_day = self.arrival_date <= today < self.departure_date
        if (same_day and self.company_id.hms_ready_strict and to_room.hk_status not in READY
                and self.state != "checked_out"):
            problems.append(self.env._(
                "Room %(r)s is not Ready (%(s)s): the hotel allows same-day allocation only into Ready rooms.",
                r=to_room.name, s=dict(to_room._fields["hk_status"]._description_selection(self.env))[to_room.hk_status]))
        return problems

    def _hms_apply_room_move(self, from_room, to_room, reason):
        res = super()._hms_apply_room_move(from_room, to_room, reason)
        if self.state == "in_house":
            if from_room:
                from_room._hms_set_status("vd")
            to_room._hms_set_status("oc")
            self._hms_sync_keys()
        return res

    def hms_unassign_room(self, room_id):
        if self.state in IN_HOUSE_STATES:
            raise UserError(self.env._("Move an in-house guest to another room instead of taking the room off."))
        return super().hms_unassign_room(room_id)

    def action_cancel(self):
        if self.filtered(lambda r: r.state in IN_HOUSE_STATES):
            raise UserError(self.env._("A guest who has checked in cannot be cancelled. Check the guest out instead."))
        return super().action_cancel()

    # ------------------------------------------------------------ check-in
    def _hms_checkin_problems(self):
        """Everything that stops this booking from being checked in now."""
        self.ensure_one()
        problems = []
        today = self.company_id._hms_today()
        if self.state == "in_house":
            return [self.env._("%s is already in house.", self.name)]
        if self.arrival_date != today:
            problems.append(self.env._(
                "Only today's arrivals can be checked in (business date %(d)s, arrival %(a)s).",
                d=today, a=self.arrival_date))
        try:
            self._check_can_check_in()
        except UserError as err:
            problems.append(err.args[0])
        if len(self.room_ids) < self.room_count:
            problems.append(self.env._(
                "Allocate %(n)s room(s) first (%(m)s allocated).", n=self.room_count, m=len(self.room_ids)))
        not_ready = self.room_ids.filtered(lambda r: r.hk_status not in READY)
        if not_ready:
            label = dict(not_ready._fields["hk_status"]._description_selection(self.env))
            problems.append(self.env._(
                "Only Ready rooms (vacant clean or inspected) can be checked in: %s. Housekeeping has been asked to rush.",
                "; ".join(f"{r.name} is {label[r.hk_status].lower()}" for r in not_ready)))
        return problems

    def action_open_checkin_wizard(self):
        self.ensure_one()
        if self.arrival_date == self.company_id._hms_today():
            self._hms_flag_rush()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Check in %s", self.guest_name),
            "res_model": "hms.checkin.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_reservation_id": self.id},
        }

    def _hms_flag_rush(self):
        rooms = self.room_ids.filtered(lambda r: r.hk_status not in READY)
        if rooms:
            rooms.sudo().write({"hms_rush": True})
        return rooms

    def _hms_do_checkin(self, registrations, cards, guarantee):
        """Called by the check-in wizard once the card is complete."""
        self.ensure_one()
        problems = self._hms_checkin_problems()
        if problems:
            self._hms_flag_rush()
            raise UserError("\n".join(problems))
        if self.credit_terms == "on_departure" and self.source not in ("ota",) and not guarantee:
            raise UserError(self.env._(
                "No guarantee yet: take a deposit or a card pre-authorisation before handing over the key."))
        cards = {room: numbers for room, numbers in (cards or {}).items() if numbers}
        missing = self.room_ids.filtered(lambda r: r not in cards)
        if missing:
            raise UserError(self.env._(
                "Make the key cards in the lock program and type their card numbers for room(s) %s.",
                ", ".join(missing.mapped("name"))))
        self.env["hms.guest.registration"].create([dict(r, reservation_id=self.id) for r in registrations])
        self.with_context(hms_no_bump=True).sudo().write({
            "state": "in_house",
        })
        self.sudo().write({
            "checked_in_on": fields.Datetime.now(),
            "checked_in_by": self.env.uid,
            "guarantee": guarantee or False,
        })
        self.room_ids._hms_set_status("oc")
        self._hms_issue_keys(cards)
        self._hms_log(self.env._("Checked in to %(r)s by %(u)s", r=", ".join(self.room_ids.mapped("name")),
                                 u=self.env.user.name))
        return True

    # ------------------------------------------------------------ check-out
    def _hms_checkout_problems(self):
        """Hook: billing (folio balance) adds its own checks."""
        self.ensure_one()
        if self.state != "in_house":
            return [self.env._("%s is not in house.", self.name)]
        return []

    def action_check_out(self):
        if not self.env.user.has_group("cassandra_frontdesk.group_hms_receptionist"):
            raise UserError(self.env._("Only the front desk checks guests out."))
        for res in self:
            problems = res._hms_checkout_problems()
            if problems:
                raise UserError("\n".join(problems))
            today = res.company_id._hms_today()
            if today < res.departure_date:
                res._hms_early_departure(today)
            res.with_context(hms_no_bump=True).sudo().write({"state": "checked_out"})
            res.sudo().write({
                "checked_out_on": fields.Datetime.now(),
                "checked_out_date": today,
                "checked_out_by": self.env.uid,
            })
            res.key_card_ids._hms_cancel("checkout")
            res.room_ids._hms_set_status("vd")
            res._hms_log(self.env._("Checked out by %s. Rooms set to vacant dirty, keys cancelled.", self.env.user.name))
        return True

    def _hms_early_departure(self, today):
        """Guest leaves before the booked departure: nights not stayed are taken off."""
        self.ensure_one()
        if today <= self.arrival_date:
            new_departure = self.arrival_date + timedelta(days=1)
        else:
            new_departure = today
        drop = self.line_ids.filtered(lambda l: l.date >= new_departure)
        reason = self.env._("Early departure: booked to %(b)s, left %(t)s", b=self.departure_date, t=today)
        self.write({
            "departure_date": new_departure,
            "line_ids": [fields.Command.unlink(line.id) for line in drop],
            "amendment_reason": reason,
        })
        self._hms_log(reason)
