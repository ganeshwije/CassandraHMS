from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.cassandra_folio.models.folio import DEPARTMENTS, METHODS, ROOM_DEPTS

FNB_DEPTS = ("restaurant1", "restaurant2", "bar", "room_service")


class NightAudit(models.Model):
    """One closed business day. Created only by the night audit, never edited."""
    _name = "hms.night.audit"
    _description = "Night audit"
    _order = "business_date desc"


    name = fields.Char(compute="_compute_name", store=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    business_date = fields.Date("Business date closed", required=True, readonly=True)
    next_date = fields.Date("New business date", readonly=True)
    user_id = fields.Many2one("res.users", "Run by", default=lambda self: self.env.user, readonly=True)
    run_on = fields.Datetime("Run on", default=fields.Datetime.now, readonly=True)
    rooms_total = fields.Integer("Rooms in the hotel", readonly=True)
    rooms_out = fields.Integer("Out of order / service", readonly=True)
    rooms_sold = fields.Integer("Rooms occupied tonight", readonly=True)
    guests = fields.Integer("Guests in house", readonly=True)
    occupancy = fields.Float("Occupancy %", readonly=True, digits=(5, 1))
    adr = fields.Monetary("Average room rate (net)", readonly=True)
    revpar = fields.Monetary("Revenue per available room", readonly=True)
    room_net = fields.Monetary("Room revenue (net)", readonly=True)
    fnb_net = fields.Monetary("Food and beverage (net)", readonly=True)
    other_net = fields.Monetary("Other revenue (net)", readonly=True)
    total_net = fields.Monetary("Total net", readonly=True)
    total_sc = fields.Monetary("Service charge", readonly=True)
    total_vat = fields.Monetary("VAT", readonly=True)
    total_gross = fields.Monetary("Total with SC and VAT", readonly=True)
    payments_total = fields.Monetary("Money received", readonly=True)
    arrivals = fields.Integer("Checked in today", readonly=True)
    departures = fields.Integer("Checked out today", readonly=True)
    nights_posted = fields.Integer("Room nights posted", readonly=True)
    noshow_ids = fields.Many2many("hms.reservation", "hms_night_audit_noshow_rel", string="No-shows", readonly=True)
    late_ids = fields.Many2many("hms.reservation", "hms_night_audit_late_rel", string="Late departures", readonly=True)
    open_shifts = fields.Integer("Cashier shifts still open", readonly=True)
    passports_deleted = fields.Integer("Passport copies deleted", readonly=True)
    line_ids = fields.One2many("hms.night.audit.line", "audit_id", readonly=True)
    note = fields.Text("Audit log", readonly=True)

    _business_date_unique = models.Constraint(
        "UNIQUE(company_id, business_date)", "This business date has already been closed.")

    @api.depends("business_date")
    def _compute_name(self):
        for audit in self:
            audit.name = self.env._("Night audit %s", audit.business_date.strftime("%d %b %Y")) if audit.business_date else False

    def write(self, vals):
        if not self.env.context.get("hms_audit_system"):
            raise UserError(self.env._("A closed day is never changed."))
        return super().write(vals)

    def unlink(self):
        raise UserError(self.env._("A closed day is never deleted."))

    def action_print(self):
        return self.env.ref("cassandra_night_audit.action_report_night_audit").report_action(self)

    @api.model
    def _hms_figures(self, company, day):
        """Revenue, payments and room statistics for one business date."""
        Line = self.env["hms.folio.line"].sudo()
        lines = Line.search([("company_id", "=", company.id), ("date", "=", day)])
        pays = self.env["hms.folio.payment"].sudo().search([("company_id", "=", company.id), ("date", "=", day)])
        rooms = self.env["hms.room"].sudo().search([])
        out = rooms.filtered(lambda r: r.hk_status in ("ooo", "oos"))
        in_house = self.env["hms.reservation"].sudo().search([
            ("company_id", "=", company.id), ("state", "=", "in_house"),
            ("arrival_date", "<=", day), ("departure_date", ">", day)])
        sold = len(in_house.mapped("room_ids"))
        sellable = max(len(rooms) - len(out), 0)
        room_net = sum(lines.filtered(lambda l: l.department in ROOM_DEPTS + ("discount",)).mapped("net"))
        fnb_net = sum(lines.filtered(lambda l: l.department in FNB_DEPTS).mapped("net"))
        dept_label = dict(DEPARTMENTS)
        method_label = dict(METHODS)
        rows = []
        for dept, _label in DEPARTMENTS:
            dl = lines.filtered(lambda l: l.department == dept)
            if dl:
                rows.append({"kind": "revenue", "name": dept_label[dept], "count": len(dl),
                             "net": sum(dl.mapped("net")), "sc": sum(dl.mapped("sc")),
                             "vat": sum(dl.mapped("vat")), "gross": sum(dl.mapped("gross"))})
        for method, _label in METHODS:
            pl = pays.filtered(lambda p: p.method == method)
            if pl:
                rows.append({"kind": "payment", "name": method_label[method], "count": len(pl),
                             "gross": sum(pl.mapped("amount"))})
        total_net = sum(lines.mapped("net"))
        return {
            "rooms_total": len(rooms), "rooms_out": len(out), "rooms_sold": sold,
            "guests": sum(in_house.mapped("adult_count")) + sum(in_house.mapped("child_count")),
            "occupancy": round(100.0 * sold / sellable, 1) if sellable else 0.0,
            "adr": sum(lines.filtered(lambda l: l.night == day).mapped("net")) / sold if sold else 0.0,
            "revpar": room_net / sellable if sellable else 0.0,
            "room_net": room_net, "fnb_net": fnb_net, "other_net": total_net - room_net - fnb_net,
            "total_net": total_net, "total_sc": sum(lines.mapped("sc")), "total_vat": sum(lines.mapped("vat")),
            "total_gross": sum(lines.mapped("gross")), "payments_total": sum(pays.mapped("amount")),
            "line_ids": [fields.Command.create(r) for r in rows],
        }


class NightAuditLine(models.Model):
    _name = "hms.night.audit.line"
    _description = "Night audit figure"
    _order = "kind desc, id"

    audit_id = fields.Many2one("hms.night.audit", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="audit_id.currency_id")
    kind = fields.Selection([("revenue", "Revenue"), ("payment", "Money received")], required=True)
    name = fields.Char("Department / method", required=True)
    count = fields.Integer("Postings")
    net = fields.Monetary()
    sc = fields.Monetary("SC")
    vat = fields.Monetary("VAT")
    gross = fields.Monetary("Total")
