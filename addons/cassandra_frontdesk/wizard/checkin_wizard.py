import base64

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models import mrz
from ..models.iso3 import ISO3_TO_ISO2

VISA = [("eta", "ETA tourist"), ("business", "Business"), ("resident", "Resident"), ("na", "N/A (Sri Lankan)")]


class CheckinWizard(models.TransientModel):
    _name = "hms.checkin.wizard"
    _description = "Check in"

    reservation_id = fields.Many2one("hms.reservation", required=True, readonly=True)
    guest_name = fields.Char(related="reservation_id.guest_name")
    room_ids = fields.Many2many(related="reservation_id.room_ids", string="Rooms")
    problems = fields.Text(compute="_compute_problems")
    needs_guarantee = fields.Boolean(compute="_compute_problems")
    guarantee = fields.Selection([
        ("deposit", "Advance deposit received"),
        ("preauth", "Card pre-authorisation taken"),
        ("manager", "FOM / GM approved without guarantee"),
    ], "Guarantee")

    # passport scan
    mrz_text = fields.Text("Passport MRZ", help="Scan with the passport reader, or paste the two lines at the bottom of the photo page.")
    passport_photo = fields.Binary("Photo of the passport page")
    passport_photo_name = fields.Char()
    scan_result = fields.Html(readonly=True, sanitize=True)
    mrz_valid = fields.Boolean(readonly=True)

    # registration card
    reg_name = fields.Char("Name on the card", required=True)
    id_type = fields.Selection([("passport", "Passport"), ("nic", "NIC (Sri Lankan)")], "ID document", default="passport", required=True)
    id_number = fields.Char("Passport / NIC number")
    country_id = fields.Many2one("res.country", "Nationality")
    birth_date = fields.Date("Date of birth")
    sex = fields.Selection([("m", "Male"), ("f", "Female"), ("x", "Not stated")])
    passport_expiry = fields.Date("Passport expiry")
    visa_type = fields.Selection(VISA, "Visa type")
    keys_per_room = fields.Integer("Key cards per room", default=2)

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        res = self.env["hms.reservation"].browse(vals.get("reservation_id"))
        if res:
            lk = self.env.ref("base.lk", raise_if_not_found=False)
            vals["reg_name"] = vals.get("reg_name") or res.guest_name
            vals["country_id"] = vals.get("country_id") or res.country_id.id
            if res.country_id and res.country_id == lk:
                vals.update(id_type="nic", visa_type="na")
            else:
                vals["visa_type"] = vals.get("visa_type") or "eta"
        return vals

    @api.depends("reservation_id")
    def _compute_problems(self):
        for wiz in self:
            res = wiz.reservation_id
            wiz.problems = "\n".join(res._hms_checkin_problems()) if res else False
            wiz.needs_guarantee = bool(res) and res.credit_terms == "on_departure" and res.source != "ota"

    @api.onchange("mrz_text")
    def _onchange_mrz_text(self):
        if not (self.mrz_text or "").strip():
            return
        res = self.reservation_id
        today = res.company_id._hms_today() if res else fields.Date.context_today(self)
        data = mrz.parse(self.mrz_text, today)
        if data.get("error"):
            self.scan_result = f"<p class='text-danger'>{data['error']}</p>"
            self.mrz_valid = False
            return
        country = self.env["res.country"].search([("code", "=", self._iso2(data["nationality"]))], limit=1)
        self.update({
            "reg_name": f"{data['given_names']} {data['surname']}".title().strip(),
            "id_type": "passport",
            "id_number": data["number"],
            "country_id": country.id or self.country_id.id,
            "birth_date": data["birth_date"],
            "sex": data["sex"],
            "passport_expiry": data["expiry"],
            "mrz_valid": data["valid"],
        })
        warnings = []
        if not data["valid"]:
            warnings.append(self.env._("Check digits do not match: re-scan or check the passport by eye."))
        if res and data["expiry"] < res.departure_date:
            warnings.append(self.env._("Passport expires %(e)s, before departure on %(d)s.", e=data["expiry"], d=res.departure_date))
        elif (data["expiry"] - today).days < 183:
            warnings.append(self.env._("Passport expires within 6 months."))
        if res and res.country_id and country and country != res.country_id:
            warnings.append(self.env._("Booking says %(b)s; passport is %(p)s.", b=res.country_id.name, p=country.name))
        if res and data["surname"] and data["surname"].upper() not in (res.guest_name or "").upper():
            warnings.append(self.env._("Surname %(s)s is not in the booking name \"%(n)s\".", s=data["surname"], n=res.guest_name))
        badge = (self.env._("Check digits valid") if data["valid"] else self.env._("Check digits do not match"))
        items = "".join(f"<li class='text-warning'>{w}</li>" for w in warnings)
        self.scan_result = (
            f"<p><b>{badge}</b>. {self.env._('Card filled from the passport. Check it against the passport before completing.')}</p>"
            + (f"<ul>{items}</ul>" if items else "")
        )

    def _iso2(self, iso3):
        """ICAO 3-letter nationality to the 2-letter country code."""
        return ISO3_TO_ISO2.get(iso3.rstrip("<"), False)

    def action_check_in(self):
        self.ensure_one()
        res = self.reservation_id
        if not (self.id_number or "").strip() or self.id_number.strip().upper() == "NIC":
            raise UserError(self.env._("Enter the passport or NIC number."))
        if not self.country_id:
            raise UserError(self.env._("Choose the nationality."))
        reg = {
            "name": self.reg_name,
            "id_type": self.id_type,
            "id_number": self.id_number.strip(),
            "country_id": self.country_id.id,
            "birth_date": self.birth_date,
            "sex": self.sex,
            "passport_expiry": self.passport_expiry,
            "visa_type": self.visa_type,
            "mrz_valid": self.mrz_valid,
            "checkin_date": res.company_id._hms_today(),
        }
        if self.passport_photo:
            reg.update(passport_copy=self.passport_photo,
                       passport_copy_name=self.passport_photo_name or f"passport-{self.id_number}.jpg")
        guarantee = dict(self._fields["guarantee"]._description_selection(self.env)).get(self.guarantee) if self.guarantee else False
        if self.guarantee == "manager" and not self.env.user.has_group("cassandra_hotel.group_hms_fom"):
            raise UserError(self.env._("Only the Front Office Manager or GM can check in without a guarantee."))
        if not self.needs_guarantee:
            guarantee = guarantee or dict(res._fields["credit_terms"]._description_selection(self.env))[res.credit_terms]
        res._hms_do_checkin([reg], self.keys_per_room, guarantee)
        return {"type": "ir.actions.act_window_close"}
