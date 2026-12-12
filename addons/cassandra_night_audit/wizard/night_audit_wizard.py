from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

GROUP = "cassandra_night_audit.group_hms_night_audit"


class NightAuditWizard(models.TransientModel):
    _name = "hms.night.audit.wizard"
    _description = "Run the night audit"

    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, readonly=True)
    business_date = fields.Date(compute="_compute_preview")
    next_date = fields.Date(compute="_compute_preview")
    in_house_count = fields.Integer("Guests to charge tonight", compute="_compute_preview")
    noshow_ids = fields.Many2many("hms.reservation", compute="_compute_preview", string="Will become no-shows")
    late_ids = fields.Many2many("hms.reservation", compute="_compute_preview", string="Due out but still in house")
    open_shift_count = fields.Integer("Cashier shifts still open", compute="_compute_preview")
    blocker = fields.Char(compute="_compute_preview")
    confirm_noshows = fields.Boolean("I have checked the arrivals: mark them as no-shows")

    @api.depends("company_id")
    def _compute_preview(self):
        for wiz in self:
            data = wiz._hms_preview()
            wiz.business_date = data["today"]
            wiz.next_date = data["today"] + timedelta(days=1)
            wiz.in_house_count = len(data["in_house"])
            wiz.noshow_ids = data["noshows"]
            wiz.late_ids = data["late"]
            wiz.open_shift_count = len(data["shifts"])
            wiz.blocker = data["blocker"]

    def _hms_preview(self):
        company = self.company_id or self.env.company
        today = company._hms_today()
        Res = self.env["hms.reservation"].sudo()
        base = [("company_id", "=", company.id)]
        blocker = False
        if company.hms_audit_date_guard and today > fields.Date.context_today(self):
            blocker = self.env._(
                "The business date %(b)s is already ahead of today's date. Run the audit after midnight or "
                "late in the evening of %(b)s.", b=today)
        if self.env["hms.night.audit"].sudo().search_count(base + [("business_date", "=", today)]):
            blocker = self.env._("%s has already been closed.", today)
        return {
            "today": today,
            "blocker": blocker,
            "in_house": Res.search(base + [("state", "=", "in_house"), ("departure_date", ">", today)]),
            "noshows": Res.search(base + [("state", "in", ("tentative", "confirmed")), ("arrival_date", "<=", today)]),
            "late": Res.search(base + [("state", "=", "in_house"), ("departure_date", "<=", today)]),
            "shifts": self.env["hms.cashier.shift"].sudo().search([("state", "=", "open")]),
        }

    def action_run(self):
        self.ensure_one()
        if not self.env.user.has_group(GROUP):
            raise UserError(self.env._("Only the Front Office Manager, the night auditor or the GM runs the night audit."))
        data = self._hms_preview()
        if data["blocker"]:
            raise UserError(data["blocker"])
        if data["noshows"] and not self.confirm_noshows:
            raise UserError(self.env._(
                "%s booking(s) have not arrived. Check them, then tick the box to mark them as no-shows.",
                len(data["noshows"])))
        audit = self.env["hms.night.audit"]._hms_run(self.company_id or self.env.company, self.env.user)
        return {
            "type": "ir.actions.act_window", "name": self.env._("Night audit"), "res_model": "hms.night.audit",
            "res_id": audit.id, "view_mode": "form", "target": "current",
        }


class NightAudit(models.Model):
    _inherit = "hms.night.audit"

    @api.model
    def _hms_run(self, company, user):
        """Close the business date. Everything runs in one transaction: it all happens or nothing does."""
        today = company._hms_today()
        wiz = self.env["hms.night.audit.wizard"].with_company(company).new({"company_id": company.id})
        data = wiz._hms_preview()
        if data["blocker"]:
            raise UserError(data["blocker"])
        log = []
        Line = self.env["hms.folio.line"].sudo()
        before = Line.search_count([("company_id", "=", company.id), ("night", "=", today)])
        # 1. tonight's room charges
        data["in_house"]._hms_post_nights(today + timedelta(days=1))
        posted = Line.search_count([("company_id", "=", company.id), ("night", "=", today)]) - before
        log.append(self.env._("Room nights posted for %(d)s: %(n)s charge line(s) for %(g)s booking(s).",
                              d=today, n=posted, g=len(data["in_house"])))
        # 2. no-shows
        if data["noshows"]:
            data["noshows"].with_user(user)._hms_mark_no_show()
            log.append(self.env._("No-shows: %s.", ", ".join(data["noshows"].mapped("name"))))
        # 3. late departures stay in house; the front desk extends or checks them out
        if data["late"]:
            log.append(self.env._("Still in house after their departure date: %s. Extend the stay or check out.",
                                  ", ".join(data["late"].mapped("name"))))
        # 4. occupied rooms become dirty for tomorrow's service
        occupied = data["in_house"].mapped("room_ids").filtered(lambda r: r.hk_status == "oc")
        occupied._hms_set_status("od")
        log.append(self.env._("%s occupied room(s) set to occupied dirty.", len(occupied)))
        # 5. passport copies past the retention period
        deleted = self.env["hms.guest.registration"].sudo().with_company(company)._cron_passport_retention()
        if deleted:
            log.append(self.env._("Passport copies deleted under the retention rule: %s.", deleted))
        if data["shifts"]:
            log.append(self.env._("Warning: %s cashier shift(s) still open.", len(data["shifts"])))
        # 6. figures, then move the date on
        figures = self._hms_figures(company, today)
        arrivals = self.env["hms.reservation"].sudo().search_count([
            ("company_id", "=", company.id), ("arrival_date", "=", today), ("state", "in", ("in_house", "checked_out"))])
        departures = self.env["hms.reservation"].sudo().search_count([
            ("company_id", "=", company.id), ("checked_out_date", "=", today)])
        audit = self.sudo().create(dict(
            figures, company_id=company.id, business_date=today, next_date=today + timedelta(days=1),
            user_id=user.id, nights_posted=posted, arrivals=arrivals, departures=departures,
            noshow_ids=[fields.Command.set(data["noshows"].ids)], late_ids=[fields.Command.set(data["late"].ids)],
            open_shifts=len(data["shifts"]), passports_deleted=deleted or 0, note="\n".join(log)))
        company.sudo().write({"hms_business_date": today + timedelta(days=1), "hms_last_audit_id": audit.id})
        return audit
