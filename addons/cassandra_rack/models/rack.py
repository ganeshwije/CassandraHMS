from datetime import timedelta

from odoo import api, fields, models

from odoo.addons.cassandra_housekeeping.models.hotel_room import HK_STATUS

LIVE = ("draft", "tentative", "confirmed")
BLOCKED = ("ooo", "oos", "um")


class HotelReservation(models.Model):
    _inherit = "hms.reservation"

    # ------------------------------------------------------------ availability
    @api.model
    def _hms_availability(self, date_from, date_to):
        """Rooms per night and category: total, blocked, allocated, unallocated, available.

        Blocked = rooms out of order / out of service / under maintenance now (counted on
        every night shown). Booked rooms count once the booking is a draft or later.
        Open Category rooms that are not allocated yet reduce only the hotel total.
        """
        Room = self.env["hms.room"]
        rooms = Room.search([])
        categories = rooms.mapped("category_id").sorted(lambda c: (c.sequence, c.name))
        nights = []
        d = date_from
        while d <= date_to:
            nights.append(d)
            d += timedelta(days=1)
        bookings = self.search([
            ("state", "in", self._hms_rack_states()),
            ("arrival_date", "<=", date_to),
            ("departure_date", ">", date_from),
        ])
        result = {}
        for day in nights:
            row = {c.id: {"total": 0, "blocked": 0, "allocated": 0, "unallocated": 0} for c in categories}
            for room in rooms:
                row[room.category_id.id]["total"] += 1
                if room.hk_status in BLOCKED:
                    row[room.category_id.id]["blocked"] += 1
            open_unallocated = 0
            for res in bookings.filtered(lambda r, d=day: r.arrival_date <= d < r.departure_date):
                lines = res.line_ids.filtered(lambda l, d=day: l.date == d)
                need = {}
                for line in lines:
                    need[line.category_id] = need.get(line.category_id, 0) + line.rooms
                if not need:
                    continue
                spare = res.room_ids
                for cat, n in need.items():
                    if cat.is_open_category:
                        continue
                    mine = spare.filtered(lambda r, c=cat: r.category_id == c)[:n]
                    spare -= mine
                    if cat.id in row:
                        row[cat.id]["unallocated"] += n - len(mine)
                # rooms allocated to this booking that night
                total_need = sum(need.values())
                for room in res.room_ids[:total_need]:
                    row[room.category_id.id]["allocated"] += 1
                open_need = sum(n for c, n in need.items() if c.is_open_category)
                open_unallocated += max(0, open_need - len(spare[:open_need]))
            result[day] = {"categories": row, "open_unallocated": open_unallocated}
        return categories, result

    @api.model
    def _hms_rack_states(self):
        return LIVE

    # ------------------------------------------------------------------ rack
    @api.model
    def hms_rack_data(self, date_from, days=14, building_id=False):
        date_from = fields.Date.to_date(date_from) or self.env.company._hms_today()
        days = max(1, min(int(days or 14), 62))
        date_to = date_from + timedelta(days=days - 1)
        domain = [("building_id", "=", building_id)] if building_id else []
        rooms = self.env["hms.room"].search(domain, order="name")
        status = dict(HK_STATUS)
        bookings = self.search([
            ("state", "in", self._hms_rack_states()),
            ("arrival_date", "<=", date_to),
            ("departure_date", ">", date_from),
        ])
        by_room = {r.id: [] for r in rooms}
        unassigned = []
        for res in bookings:
            info = {
                "id": res.id, "name": res.name, "guest": res.guest_name, "state": res.state,
                "arrival": fields.Date.to_string(res.arrival_date),
                "departure": fields.Date.to_string(res.departure_date),
                "dnm": res.do_not_move, "approved": res.is_approved, "source": res.source,
                "categories": ", ".join(res.line_ids.mapped("category_id.code")),
            }
            for room in res.room_ids:
                if room.id in by_room:
                    by_room[room.id].append(info)
            missing = res.room_count - len(res.room_ids)
            if missing > 0:
                unassigned.append(dict(info, missing=missing))
        categories, avail = self._hms_availability(date_from, date_to)
        return {
            "date_from": fields.Date.to_string(date_from),
            "days": [fields.Date.to_string(date_from + timedelta(days=i)) for i in range(days)],
            "today": fields.Date.to_string(self.env.company._hms_today()),
            "can_move": self.env.user.has_group("cassandra_hotel.group_hms_reservation"),
            "is_fom": self.env.user.has_group("cassandra_hotel.group_hms_fom"),
            "buildings": [{"id": b.id, "name": b.name} for b in self.env["hms.building"].search([])],
            "rooms": [{
                "id": r.id, "name": r.name, "category": r.category_id.code, "category_name": r.category_id.name,
                "building": r.building_id.name, "hk": r.hk_status, "hk_label": status.get(r.hk_status, ""),
                "blocked": r.hk_status in BLOCKED, "reason": r.hk_reason or "", "bookings": by_room[r.id],
            } for r in rooms],
            "unassigned": sorted(unassigned, key=lambda x: x["arrival"]),
            "availability": [{
                "code": c.code, "name": c.name,
                "days": [
                    max(-99, a["categories"][c.id]["total"] - a["categories"][c.id]["blocked"]
                        - a["categories"][c.id]["allocated"] - a["categories"][c.id]["unallocated"])
                    for a in (avail[day] for day in sorted(avail))
                ],
            } for c in categories],
        }

    @api.model
    def hms_rack_drop(self, reservation_id, to_room_id, from_room_id=False, reason=False):
        return self.browse(reservation_id).hms_assign_room(to_room_id, from_room_id, reason)
