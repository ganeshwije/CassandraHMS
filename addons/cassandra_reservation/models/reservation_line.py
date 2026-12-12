from odoo import api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.cassandra_agent_contract.models.agent_contract import OCCUPANCY, OCCUPANCY_ADULTS


class HotelReservationLine(models.Model):
    """One row of the night-by-night grid.

    A night can have several rows (e.g. 6 rooms BB and 4 rooms HB). The rate is
    loaded automatically (agent contract or rack rate) unless a price is typed in
    "Price typed", which is how OTA/FIT voucher rates and manual rates are entered.
    """

    _name = "hms.reservation.line"
    _description = "Reservation night row"
    _order = "date, id"

    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="cascade", index=True)
    currency_id = fields.Many2one(related="reservation_id.currency_id")
    source = fields.Selection(related="reservation_id.source")
    date = fields.Date("Night", required=True)
    category_id = fields.Many2one("hms.room.category", "Room category", ondelete="restrict")
    meal_plan_id = fields.Many2one(
        "hms.meal.plan", "Meal plan", required=True, ondelete="restrict",
        default=lambda self: self.env.ref("cassandra_hotel.meal_plan_bb", raise_if_not_found=False),
    )
    occupancy = fields.Selection(OCCUPANCY, required=True, default="dbl")
    occupancy_adults = fields.Integer(compute="_compute_occupancy_adults")
    rooms = fields.Integer(required=True, default=1)
    adults = fields.Integer(compute="_compute_adults", store=True, help="Occupancy × rooms")
    rate_input = fields.Monetary(
        "Price typed",
        help="Leave empty to use the contract or rack rate. For OTA and FIT bookings type the "
        "voucher price (gross or net, as set on the booking).",
    )
    rate = fields.Monetary(
        "Net rate per room", compute="_compute_rate", store=True,
        help="Before service charge and VAT, in the booking currency.",
    )
    rate_gross = fields.Monetary("Gross rate per room", compute="_compute_rate", store=True)
    rate_source = fields.Char("Rate source", compute="_compute_rate", store=True)
    rate_manual = fields.Boolean(compute="_compute_rate", store=True)
    contract_id = fields.Many2one("hms.agent.contract", compute="_compute_rate", store=True)
    amount = fields.Monetary("Net amount", compute="_compute_amount", store=True)

    @api.depends("occupancy")
    def _compute_occupancy_adults(self):
        for line in self:
            line.occupancy_adults = OCCUPANCY_ADULTS.get(line.occupancy, 0)

    @api.depends("occupancy", "rooms")
    def _compute_adults(self):
        for line in self:
            line.adults = OCCUPANCY_ADULTS.get(line.occupancy, 0) * line.rooms

    @api.depends(
        "rate_input", "date", "category_id", "meal_plan_id", "occupancy",
        "reservation_id.source", "reservation_id.partner_id", "reservation_id.currency_id",
        "reservation_id.fx_rate", "reservation_id.rate_entry", "reservation_id.vat_status",
    )
    def _compute_rate(self):
        Contract = self.env["hms.agent.contract"]
        for line in self:
            res = line.reservation_id
            factor = res._gross_factor() if res else 1.0
            cur = res.currency_id or self.env.company.currency_id
            line.contract_id = False
            line.rate_manual = bool(line.rate_input)
            if line.rate_input:
                net = line.rate_input / factor if res.rate_entry == "gross" else line.rate_input
                if res.source in ("ota", "fit"):
                    line.rate_source = self.env._("Voucher rate")
                else:
                    line.rate_source = self.env._("Manual rate: FOM checks it at approval")
            elif res.source == "ta":
                contract, rate = Contract._find_rate(
                    res.partner_id, line.date, line.category_id, line.occupancy, line.meal_plan_id
                )
                net = 0.0
                if contract and rate is not None:
                    net = contract.currency_id._convert(
                        rate, cur, res.company_id, line.date or fields.Date.today(), round=False
                    ) if contract.currency_id != cur else rate
                    line.contract_id = contract
                    line.rate_source = self.env._("Contract %s", contract.name)
                elif contract:
                    line.rate_source = self.env._(
                        "No %(occ)s %(mp)s price in %(c)s: type it",
                        occ=dict(OCCUPANCY)[line.occupancy], mp=line.meal_plan_id.code or "", c=contract.name,
                    )
                else:
                    line.rate_source = self.env._("No approved contract for this night: type the rate")
            elif res.source in ("ota", "fit"):
                net = 0.0
                line.rate_source = self.env._("Type the voucher rate")
            elif line.category_id and not line.category_id.is_open_category:
                lkr = line.category_id.rack_rate + line.meal_plan_id.supplement
                net = res._from_company_currency(lkr) if res else lkr
                line.rate_source = self.env._("Rack rate") if res.source != "corporate" else self.env._("Corporate (rack rate)")
            else:
                net = 0.0
                line.rate_source = self.env._("Choose a room category")
            line.rate = cur.round(net)
            line.rate_gross = cur.round(net * factor)

    @api.depends("rate", "rooms")
    def _compute_amount(self):
        for line in self:
            line.amount = line.rate * line.rooms

    @api.constrains("rooms")
    def _check_rooms(self):
        for line in self:
            if line.rooms < 1:
                raise ValidationError(self.env._("Each row needs at least one room."))

    def _summary(self):
        self.ensure_one()
        return (
            f"{self.date.strftime('%d %b') if self.date else '?'} {self.category_id.code or '—'} "
            f"×{self.rooms} {self.meal_plan_id.code or ''} {dict(OCCUPANCY).get(self.occupancy, '')} "
            f"@ {self.rate:.2f}"
        )

    def _copy_values(self):
        self.ensure_one()
        return {
            "category_id": self.category_id.id,
            "meal_plan_id": self.meal_plan_id.id,
            "occupancy": self.occupancy,
            "rooms": self.rooms,
            "rate_input": self.rate_input,
        }

    # A change to a row of a booking that was sent for approval is an amendment.
    def _bump_parents(self, changes_by_res):
        if self.env.context.get("hms_no_bump"):
            return
        for res, changes in changes_by_res.items():
            if res.state in ("tentative", "confirmed") and changes:
                res._bump(self.env.context.get("amendment_reason"), changes)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        changes = {}
        for line in lines:
            changes.setdefault(line.reservation_id, []).append(f"Added: {line._summary()}")
        lines._bump_parents(changes)
        return lines

    def write(self, vals):
        before = {line.id: line._summary() for line in self}
        result = super().write(vals)
        changes = {}
        for line in self:
            after = line._summary()
            if after != before[line.id]:
                changes.setdefault(line.reservation_id, []).append(f"Changed: {before[line.id]} → {after}")
        self._bump_parents(changes)
        return result

    def unlink(self):
        changes = {}
        for line in self:
            changes.setdefault(line.reservation_id, []).append(f"Removed: {line._summary()}")
        result = super().unlink()
        self.browse()._bump_parents({r: c for r, c in changes.items() if r.exists()})
        return result
