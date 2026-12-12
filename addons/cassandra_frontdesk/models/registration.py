from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

PASSPORT_GROUP = "cassandra_frontdesk.group_hms_passport"


class GuestRegistration(models.Model):
    """Registration card filled at check-in (one per guest who signs it)."""
    _name = "hms.guest.registration"
    _description = "Guest registration card"
    _inherit = ["mail.thread"]
    _order = "checkin_date desc, id desc"

    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="restrict", index=True)
    name = fields.Char("Guest name", required=True)
    id_type = fields.Selection([("passport", "Passport"), ("nic", "NIC (Sri Lankan)")], "ID document", required=True, default="passport")
    id_number = fields.Char("Passport / NIC number", required=True)
    country_id = fields.Many2one("res.country", "Nationality", required=True)
    birth_date = fields.Date("Date of birth")
    sex = fields.Selection([("m", "Male"), ("f", "Female"), ("x", "Not stated")])
    passport_expiry = fields.Date("Passport expiry")
    visa_type = fields.Selection([
        ("eta", "ETA tourist"), ("business", "Business"), ("resident", "Resident"), ("na", "N/A (Sri Lankan)"),
    ], "Visa type")
    mrz_valid = fields.Boolean("Scanned, check digits valid", readonly=True)
    is_foreign = fields.Boolean(compute="_compute_is_foreign", store=True)
    checkin_date = fields.Date("Checked in", required=True)
    checkout_date = fields.Date("Checked out", related="reservation_id.checked_out_date", store=True)
    room_names = fields.Char("Rooms", compute="_compute_room_names")
    captured_by = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
    # the copy itself: front office and GM only, every view is logged
    passport_copy = fields.Binary("Passport copy", attachment=True, groups=PASSPORT_GROUP)
    passport_copy_name = fields.Char(groups=PASSPORT_GROUP)
    has_copy = fields.Boolean("Copy on file", readonly=True)
    copy_deleted_on = fields.Date("Copy deleted on", readonly=True)
    delete_after = fields.Date("Copy deleted automatically on", compute="_compute_delete_after")
    access_ids = fields.One2many("hms.passport.access", "registration_id", "Access log", readonly=True,
                                 groups=PASSPORT_GROUP)

    @api.depends("country_id")
    def _compute_is_foreign(self):
        lk = self.env.ref("base.lk", raise_if_not_found=False)
        for reg in self:
            reg.is_foreign = bool(reg.country_id) and reg.country_id != lk

    def _compute_room_names(self):
        for reg in self:
            reg.room_names = ", ".join(reg.reservation_id.room_ids.mapped("name"))

    @api.depends("checkout_date", "has_copy")
    def _compute_delete_after(self):
        for reg in self:
            months = reg.reservation_id.company_id.hms_passport_months or self.env.company.hms_passport_months
            reg.delete_after = reg.checkout_date + relativedelta(months=months) if reg.has_copy and reg.checkout_date else False

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for reg in records:
            if reg.sudo().passport_copy:
                reg.sudo().has_copy = True
                reg._log_access("captured", self.env._("Captured at check-in"))
        return records

    def _log_access(self, action, note=False):
        self.env["hms.passport.access"].sudo().create([
            {"registration_id": reg.id, "action": action, "note": note} for reg in self
        ])

    def action_view_copy(self):
        self.ensure_one()
        if not self.env.user.has_group(PASSPORT_GROUP):
            raise AccessError(self.env._("Only the front office and the GM can open passport copies."))
        if not self.has_copy:
            raise UserError(self.env._("There is no passport copy on file."))
        self._log_access("viewed")
        attachment = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", self._name), ("res_id", "=", self.id), ("res_field", "=", "passport_copy"),
        ], limit=1)
        return {"type": "ir.actions.act_url", "target": "new",
                "url": f"/web/content/{attachment.id}?access_token={attachment.sudo().generate_access_token()[0]}"}

    def action_delete_copy(self):
        if not self.env.user.has_group("cassandra_hotel.group_hms_gm"):
            raise AccessError(self.env._("Only the GM deletes passport copies early."))
        self._purge_copy(self.env._("Deleted by %s", self.env.user.name))
        return True

    def _purge_copy(self, note):
        for reg in self.filtered("has_copy"):
            reg.sudo().write({"passport_copy": False, "passport_copy_name": False,
                              "has_copy": False, "copy_deleted_on": self.env.company._hms_today()})
            reg._log_access("deleted", note)

    @api.model
    def _cron_passport_retention(self):
        today = self.env.company._hms_today()
        due = self.sudo().search([("has_copy", "=", True), ("checkout_date", "!=", False)]).filtered(
            lambda r: r.delete_after and r.delete_after <= today)
        due._purge_copy(self.env._("Retention rule: deleted automatically"))
        return len(due)


class PassportAccess(models.Model):
    _name = "hms.passport.access"
    _description = "Passport copy access log"
    _order = "id desc"

    registration_id = fields.Many2one("hms.guest.registration", required=True, ondelete="cascade", index=True)
    user_id = fields.Many2one("res.users", default=lambda self: self.env.user, required=True)
    date = fields.Datetime(default=fields.Datetime.now, required=True)
    action = fields.Selection([("captured", "Captured"), ("viewed", "Viewed"), ("deleted", "Deleted")], required=True)
    note = fields.Char()
