from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError


class AvailabilityWizard(models.TransientModel):
    _name = "hms.availability.wizard"
    _description = "Room availability"

    date_from = fields.Date("From", required=True, default=lambda self: self.env.company._hms_today())
    date_to = fields.Date("To", required=True,
                          default=lambda self: self.env.company._hms_today() + timedelta(days=29))
    line_ids = fields.One2many("hms.availability.line", "wizard_id")

    @api.depends("date_from", "date_to")
    def _compute_display_name(self):
        for wiz in self:
            wiz.display_name = self.env._("Room availability")

    @api.constrains("date_from", "date_to")
    def _check_range(self):
        for wiz in self:
            if wiz.date_to < wiz.date_from:
                raise UserError(self.env._("'To' is before 'From'."))
            if (wiz.date_to - wiz.date_from).days > 365:
                raise UserError(self.env._("Show at most 366 days at a time."))

    def _shift(self, days):
        span = (self.date_to - self.date_from).days + 1
        self.write({"date_from": self.date_from + timedelta(days=days * span),
                    "date_to": self.date_to + timedelta(days=days * span)})
        return self.action_compute()

    def action_previous(self):
        return self._shift(-1)

    def action_next(self):
        return self._shift(1)

    def action_compute(self):
        self.ensure_one()
        self.line_ids.unlink()
        categories, data = self.env["hms.reservation"]._hms_availability(self.date_from, self.date_to)
        vals = []
        for day, info in sorted(data.items()):
            total = blocked = allocated = unallocated = 0
            for c in categories:
                x = info["categories"][c.id]
                total += x["total"]
                blocked += x["blocked"]
                allocated += x["allocated"]
                unallocated += x["unallocated"]
            unallocated += info["open_unallocated"]
            vals.append({
                "wizard_id": self.id, "date": day, "total": total, "blocked": blocked,
                "allocated": allocated, "unallocated": unallocated,
                "available": total - blocked - allocated - unallocated,
            })
        self.env["hms.availability.line"].create(vals)
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Room availability"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }


class AvailabilityLine(models.TransientModel):
    _name = "hms.availability.line"
    _description = "Room availability per night"
    _order = "date"

    wizard_id = fields.Many2one("hms.availability.wizard", required=True, ondelete="cascade")
    date = fields.Date("Night", required=True)
    weekday = fields.Char(compute="_compute_weekday")
    total = fields.Integer("Rooms")
    blocked = fields.Integer("Out of order / service")
    allocated = fields.Integer("Booked, room allocated")
    unallocated = fields.Integer("Booked, no room yet")
    available = fields.Integer("Available to sell")

    @api.depends("date")
    def _compute_weekday(self):
        for line in self:
            line.weekday = line.date.strftime("%a") if line.date else ""
