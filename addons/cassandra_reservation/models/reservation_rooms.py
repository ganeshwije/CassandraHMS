from odoo import api, fields, models
from odoo.exceptions import UserError

BLOCKED_STATUS = ("ooo", "oos", "um")


class HotelReservation(models.Model):
    _inherit = "hms.reservation"

    # ------------------------------------------------------------ helpers
    def _is_fom(self):
        return self.env.user.has_group("cassandra_hotel.group_hms_fom")

    def _room_clash(self, room):
        """Another live booking holding ``room`` on any night of this stay."""
        self.ensure_one()
        return self.search([
            ("id", "!=", self.id),
            ("state", "!=", "cancelled"),
            ("room_ids", "in", room.ids),
            ("arrival_date", "<", self.departure_date),
            ("departure_date", ">", self.arrival_date),
        ], limit=1)

    def _room_problems(self, to_room, from_room=None):
        """Why ``to_room`` cannot take this booking (empty list = fine)."""
        self.ensure_one()
        problems = []
        if self.state == "cancelled":
            problems.append(self.env._("The booking is cancelled."))
        if "hk_status" in to_room._fields and to_room.hk_status in BLOCKED_STATUS:
            problems.append(self.env._("Room %(r)s is %(s)s.", r=to_room.name,
                                       s=dict(to_room._fields["hk_status"]._description_selection(self.env))[to_room.hk_status].lower()))
        if to_room in self.room_ids and to_room != from_room:
            problems.append(self.env._("Room %s is already on this booking.", to_room.name))
        clash = self._room_clash(to_room)
        if clash:
            problems.append(self.env._("Room %(r)s is taken by %(o)s on these dates.", r=to_room.name, o=clash.name))
        biggest = max(self.line_ids.mapped("occupancy_adults") or [0])
        if biggest > to_room.max_pax:
            problems.append(self.env._("Room %(r)s takes at most %(n)s guests.", r=to_room.name, n=to_room.max_pax))
        if not from_room and len(self.room_ids) >= self.room_count:
            problems.append(self.env._("All %s room(s) of this booking are already allocated.", self.room_count))
        return problems

    def _needs_fom(self, to_room, from_room=None):
        """Reasons the Front Office Manager must approve this room change."""
        self.ensure_one()
        reasons = []
        if self.do_not_move and from_room:
            reasons.append(self.env._("the booking is DO NOT MOVE"))
        booked = self.line_ids.mapped("category_id")
        if not any(c.is_open_category for c in booked) and to_room.category_id not in booked:
            reasons.append(self.env._("the room category changes (%s)", to_room.category_id.name))
        return reasons

    # ------------------------------------------------------------ actions
    def hms_assign_room(self, to_room_id, from_room_id=False, reason=False):
        """Put a booking in a room (from the rack or the booking form).

        ``from_room_id`` set = move; empty = allocate one more room. Dates never change.
        Returns ``{"status": "done" | "requested", "message": str}``.
        """
        self.ensure_one()
        to_room = self.env["hms.room"].browse(to_room_id)
        from_room = self.env["hms.room"].browse(from_room_id) if from_room_id else self.env["hms.room"]
        if from_room and from_room not in self.room_ids:
            raise UserError(self.env._("Room %s is not on this booking.", from_room.name))
        problems = self._room_problems(to_room, from_room or None)
        if problems:
            raise UserError("\n".join(problems))
        needs = self._needs_fom(to_room, from_room or None)
        if needs and not self._is_fom():
            if not (reason or "").strip():
                raise UserError(self.env._(
                    "This needs the Front Office Manager because %s. Give a reason to send the request.",
                    ", ".join(needs)))
            req = self.env["hms.change.request"].create({
                "reservation_id": self.id, "kind": "room_move", "reason": reason,
                "from_room_id": from_room.id, "to_room_id": to_room.id,
            })
            self._hms_log(self.env._("%(r)s sent to the Front Office Manager: %(s)s", r=req.name, s=req.summary))
            return {"status": "requested", "message": self.env._(
                "%(r)s sent to the Front Office Manager. Nothing changes until it is approved.", r=req.name)}
        self._hms_apply_room_move(from_room, to_room, reason or (
            self.env._("Room move %(a)s → %(b)s", a=from_room.name, b=to_room.name) if from_room
            else self.env._("Room %s allocated", to_room.name)))
        if needs:
            self.env["hms.change.request"].create({
                "reservation_id": self.id, "kind": "room_move", "reason": reason or ", ".join(needs),
                "from_room_id": from_room.id, "to_room_id": to_room.id, "state": "approved",
                "auto_approved": True, "approver_id": self.env.uid, "decided_on": fields.Datetime.now(),
            })
        return {"status": "done", "message": self.env._("Room %s allocated.", to_room.name) if not from_room
                else self.env._("Moved from %(a)s to %(b)s.", a=from_room.name, b=to_room.name)}

    def _hms_apply_room_move(self, from_room, to_room, reason):
        self.ensure_one()
        problems = self._room_problems(to_room, from_room or None)
        if problems:
            raise UserError("\n".join(problems))
        commands = [fields.Command.link(to_room.id)]
        if from_room:
            commands.insert(0, fields.Command.unlink(from_room.id))
        self.with_context(amendment_reason=reason).write({"room_ids": commands, "amendment_reason": reason})

    def hms_unassign_room(self, room_id):
        self.ensure_one()
        room = self.env["hms.room"].browse(room_id)
        if self.do_not_move and not self._is_fom():
            raise UserError(self.env._("Only the Front Office Manager can take a room off a DO NOT MOVE booking."))
        self.write({"room_ids": [fields.Command.unlink(room.id)],
                    "amendment_reason": self.env._("Room %s taken off the booking", room.name)})
        return True

    # ------------------------------------------------------------ upgrades
    def action_open_upgrade_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Upgrade"),
            "res_model": "hms.upgrade.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_reservation_id": self.id},
        }

    def hms_request_upgrade(self, category, date_from, fee, reason):
        self.ensure_one()
        if not (reason or "").strip():
            raise UserError(self.env._("Give the reason for the upgrade."))
        if category.is_open_category:
            raise UserError(self.env._("Choose a real room category."))
        vals = {"reservation_id": self.id, "kind": "upgrade", "reason": reason,
                "new_category_id": category.id, "date_from": date_from, "fee": fee}
        if self._is_fom():
            self._hms_apply_upgrade(category, date_from, fee, reason)
            vals.update({"state": "approved", "auto_approved": True, "approver_id": self.env.uid,
                         "decided_on": fields.Datetime.now()})
            self.env["hms.change.request"].create(vals)
            return {"status": "done", "message": self.env._("Upgrade applied.")}
        req = self.env["hms.change.request"].create(vals)
        self._hms_log(self.env._("%(r)s sent to the Front Office Manager: %(s)s", r=req.name, s=req.summary))
        return {"status": "requested", "message": self.env._(
            "%s sent to the Front Office Manager: room type and rate change only after approval.", req.name)}

    def _hms_apply_upgrade(self, category, date_from, fee, reason):
        self.ensure_one()
        start = max(date_from or self.arrival_date, self.arrival_date)
        commands = []
        factor = self._gross_factor() if self.rate_entry == "gross" else 1.0
        for line in self.line_ids.filtered(lambda l: l.date >= start):
            vals = {"rate_input": self.currency_id.round((line.rate + (fee or 0.0)) * factor)}
            if not line.category_id.is_open_category:
                vals["category_id"] = category.id
            commands.append(fields.Command.update(line.id, vals))
        if not commands:
            raise UserError(self.env._("No nights left from that date."))
        self.with_context(amendment_reason=reason).write({"line_ids": commands, "amendment_reason": reason})
