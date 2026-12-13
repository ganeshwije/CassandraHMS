import math
import re
from datetime import date, timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[+0-9 ()\-]{6,25}$")
OCCUPANCY_FOR = {1: "sgl", 2: "dbl", 3: "tpl"}


class BookingError(UserError):
    """A request the website should show back to the guest (HTTP 400)."""


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_web_booking = fields.Boolean("Accept booking requests from the website", default=True)
    hms_web_max_nights = fields.Integer("Longest stay bookable online (nights)", default=30)
    hms_web_days_ahead = fields.Integer("Bookable online up to (days ahead)", default=366)
    hms_web_meal_plan_id = fields.Many2one(
        "hms.meal.plan", "Meal plan sold online",
        default=lambda self: self.env.ref("cassandra_hotel.meal_plan_bb", raise_if_not_found=False))
    hms_web_partner_id = fields.Many2one("res.partner", "Website bookings come in under")


class HotelReservation(models.Model):
    _inherit = "hms.reservation"

    hms_web_request = fields.Boolean("Booked on the website", readonly=True, copy=False)
    hms_web_transfer = fields.Boolean("Airport transfer requested", copy=False)
    hms_web_confirm_sent = fields.Boolean("Confirmation e-mailed", readonly=True, copy=False)

    def write(self, vals):
        result = super().write(vals)
        if vals.get("state") == "confirmed":
            self.filtered(lambda r: r.hms_web_request and r.state == "confirmed" and r.guest_email
                          and not r.hms_web_confirm_sent)._hms_web_send_confirmation()
        return result

    def _hms_web_send_confirmation(self):
        template = self.env.ref("cassandra_booking_api.mail_web_booking_confirmed", raise_if_not_found=False)
        if not template:
            return
        for res in self:
            template.sudo().send_mail(res.id, force_send=False)
            super(HotelReservation, res.with_context(hms_no_bump=True)).write({"hms_web_confirm_sent": True})
            res.message_post(body=self.env._("Confirmation e-mailed to the guest at %s.", res.guest_email))

    # ------------------------------------------------------------ website API
    @api.model
    def _hms_web_company(self):
        company = self.env.company
        if not company.hms_web_booking:
            raise BookingError(self.env._("Online booking is closed at the moment. Please e-mail the hotel."))
        return company

    @api.model
    def _hms_web_dates(self, arrival, departure):
        company = self._hms_web_company()
        try:
            arrival = fields.Date.to_date(arrival)
            departure = fields.Date.to_date(departure)
        except (TypeError, ValueError):
            arrival = departure = None
        if not isinstance(arrival, date) or not isinstance(departure, date):
            raise BookingError(self.env._("Give the arrival and departure dates as YYYY-MM-DD."))
        today = company._hms_today()
        nights = (departure - arrival).days
        if arrival < today:
            raise BookingError(self.env._("The arrival date has passed."))
        if nights < 1:
            raise BookingError(self.env._("The departure must be after the arrival."))
        if nights > company.hms_web_max_nights:
            raise BookingError(self.env._("Stays of more than %s nights are booked by e-mail.", company.hms_web_max_nights))
        if (arrival - today).days > company.hms_web_days_ahead:
            raise BookingError(self.env._("Bookings open %s days ahead.", company.hms_web_days_ahead))
        return arrival, departure

    @api.model
    def _hms_web_guests(self, adults, children):
        try:
            adults = int(adults or 0)
        except (TypeError, ValueError):
            adults = 0
        if not 1 <= adults <= 9:
            raise BookingError(self.env._("Between 1 and 9 adults can be booked online."))
        ages = children or []
        if isinstance(ages, (int, str)):  # a count without ages (availability search)
            try:
                ages = [None] * int(ages or 0)
            except ValueError:
                ages = []
        if len(ages) > 6:
            raise BookingError(self.env._("For more than 6 children, please e-mail the hotel."))
        clean = []
        for age in ages:
            if age is None:
                clean.append(None)
                continue
            try:
                age = int(age)
            except (TypeError, ValueError):
                raise BookingError(self.env._("Give each child's age on arrival."))
            if not 0 <= age <= 17:
                raise BookingError(self.env._("Children are 0 to 17 years old on arrival."))
            clean.append(age)
        return adults, clean

    @api.model
    def _hms_web_offers(self, arrival, departure, adults):
        """Bookable categories with free rooms on every night, and the direct gross rate."""
        company = self.env.company
        categories, per_day = self.sudo()._hms_availability(arrival, departure - timedelta(days=1))
        meal = company.hms_web_meal_plan_id
        factor = (1 + company.hms_service_charge / 100.0) * (1 + company.hms_vat / 100.0)
        currency = company.currency_id
        offers = []
        for cat in categories:
            if cat.is_open_category or not cat.on_sale or not cat.rack_rate or not cat.active:
                continue
            free = min(
                c["total"] - c["blocked"] - c["allocated"] - c["unallocated"]
                for c in (day["categories"][cat.id] for day in per_day.values())
            )
            rooms = math.ceil(adults / max(cat.max_pax, 1))
            if free < rooms:
                continue
            nightly = currency.round((cat.rack_rate + (meal.supplement or 0.0)) * factor)
            nights = (departure - arrival).days
            offers.append({
                "code": cat.code,
                "name": cat.name,
                "max_guests": cat.max_pax,
                "rooms_needed": rooms,
                "rooms_left": free,
                "meal_plan": meal.code or "",
                "currency": currency.name,
                "nightly_rate": nightly * rooms,
                "total": nightly * rooms * nights,
                "includes": "service charge and VAT",
            })
        return offers

    @api.model
    def hms_web_availability(self, arrival, departure, adults=2, children=0):
        arrival, departure = self._hms_web_dates(arrival, departure)
        adults, _ages = self._hms_web_guests(adults, children)
        return {
            "arrival": fields.Date.to_string(arrival),
            "departure": fields.Date.to_string(departure),
            "nights": (departure - arrival).days,
            "room_types": self._hms_web_offers(arrival, departure, adults),
        }

    @api.model
    def hms_web_create_request(self, data):
        """Create a draft reservation from the website form. Returns the reference shown to the guest."""
        if not isinstance(data, dict):
            raise BookingError(self.env._("Send the booking as a JSON object."))
        if data.get("website_url"):  # honeypot field: people never fill it in
            raise BookingError(self.env._("The request could not be accepted."))
        arrival, departure = self._hms_web_dates(data.get("arrival"), data.get("departure"))
        adults, ages = self._hms_web_guests(data.get("adults"), data.get("children") or [])
        if any(a is None for a in ages):
            raise BookingError(self.env._("Give each child's age on arrival."))
        text = lambda key, n: (str(data.get(key) or "")).strip()[:n]
        name, email, phone = text("name", 120), text("email", 120), text("phone", 25)
        notes = text("notes", 1000)
        if len(name) < 2:
            raise BookingError(self.env._("Give the guest's name."))
        if not EMAIL_RE.match(email):
            raise BookingError(self.env._("Give a valid e-mail address."))
        if phone and not PHONE_RE.match(phone):
            raise BookingError(self.env._("Give the phone number with digits only (a leading + is fine)."))
        for value in (name, notes):
            if re.search(r"\b(?:\d[ -]?){13,19}\b", value):
                raise BookingError(self.env._("Please do not send card numbers. The hotel never asks for them here."))
        country = self.env["res.country"].sudo().search([("code", "=", text("country", 2).upper())], limit=1)
        if not country:
            raise BookingError(self.env._("Choose the country (two-letter code, e.g. DE)."))
        code = text("room_type", 10)
        offer = next((o for o in self._hms_web_offers(arrival, departure, adults) if o["code"] == code), None)
        if not offer:
            raise BookingError(self.env._("That room type is no longer free for these dates. Please choose another."))
        company = self.env.company
        cat = self.env["hms.room.category"].sudo().search([("code", "=", code)], limit=1)
        meal = company.hms_web_meal_plan_id
        per_room_adults = min(3, math.ceil(adults / offer["rooms_needed"]))
        lines = []
        night = arrival
        while night < departure:
            lines.append(Command.create({
                "date": night, "category_id": cat.id, "meal_plan_id": meal.id,
                "occupancy": OCCUPANCY_FOR[per_room_adults], "rooms": offer["rooms_needed"],
                "rate_input": offer["nightly_rate"] / offer["rooms_needed"],
            }))
            night += timedelta(days=1)
        transfer = bool(data.get("airport_transfer"))
        note = "\n".join(filter(None, [
            self.env._("Booked on the hotel website."),
            self.env._("Airport transfer requested.") if transfer else "",
            notes,
        ]))
        partner = company.sudo().hms_web_partner_id
        res = self.sudo().with_company(company).create({
            "source": "fit", "partner_id": partner.id or False, "guest_name": name, "country_id": country.id,
            "guest_email": email, "guest_phone": phone or False, "arrival_date": arrival,
            "departure_date": departure, "currency_id": company.currency_id.id, "rate_entry": "gross",
            "note": note, "line_ids": lines, "child_ids": [Command.create({"age": a}) for a in ages],
            "no_voucher": True, "no_voucher_reason": self.env._("Website request: the request itself is the voucher"),
            "hms_web_request": True, "hms_web_transfer": transfer,
        })
        res.message_post(author_id=company.partner_id.id, body=self.env._(
            "New website booking request. Allocate the room(s) and send it for approval; the guest is "
            "e-mailed when it is confirmed."))
        return {"reference": res.name, "status": "received", "total": offer["total"], "currency": offer["currency"]}
