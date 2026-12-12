from odoo import api, fields, models
from odoo.exceptions import UserError


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_noshow_fee = fields.Boolean(
        "Charge a no-show fee", default=True,
        help="A guaranteed booking (deposit, card pre-auth or an agent / company) that does not arrive "
             "is charged the first night's room rate.")
    hms_audit_date_guard = fields.Boolean(
        "Night audit only once the day has started", default=True,
        help="Stops the night audit from moving the business date past today's calendar date.")
    hms_last_audit_id = fields.Many2one("hms.night.audit", "Last night audit", readonly=True)


class HotelReservation(models.Model):
    _inherit = "hms.reservation"

    state = fields.Selection(selection_add=[("no_show", "No-show"), ("cancelled",)],
                             ondelete={"no_show": "set default"})
    noshow_date = fields.Date("No-show on", readonly=True, copy=False)
    noshow_rooms = fields.Char("Rooms released", readonly=True, copy=False)
    noshow_settled = fields.Boolean("No-show bill settled", readonly=True, copy=False)

    def _hms_mark_no_show(self):
        """Night audit: the guest did not arrive. Rooms go back on sale; a guaranteed booking pays the first night."""
        for res in self:
            company = res.company_id
            fee_lines = self.env["hms.folio.line"]
            guaranteed = res._hms_has_guarantee()
            if company.hms_noshow_fee and (guaranteed or res.partner_id):
                # without a guest guarantee the agent / company pays (window B)
                window = "A" if guaranteed and not res.route_to_agent else ("B" if res.partner_id else "A")
                for name, dept, orig in res._hms_night_charges(res.arrival_date):
                    if dept != "room" or not orig:
                        continue
                    lkr = company.currency_id.round(orig * (res.fx_rate or 1.0))
                    fee_lines |= res._hms_post(self.env._("No-show fee · %s", name), "room", lkr, window=window,
                                               orig_currency_id=res.currency_id.id, orig_net=orig,
                                               date=company._hms_today())
            rooms = res.room_ids
            res.with_context(hms_no_bump=True).sudo().write({
                "state": "no_show",
                "room_ids": [fields.Command.clear()],
                "noshow_date": company._hms_today(),
                "noshow_rooms": ", ".join(rooms.mapped("name")) or False,
                "noshow_settled": not (fee_lines or res.folio_payment_ids),
            })
            fee = sum(fee_lines.mapped("gross"))
            res._hms_log(self.env._("No-show (night audit). Rooms released: %(r)s. No-show fee LKR %(f)s.",
                                    r=res.noshow_rooms or self.env._("none allocated"), f=f"{fee:,.2f}"))
        return True

    # settle the no-show bill with the normal check-out wizard, without checking anyone out
    def _hms_can_settle(self):
        if self.state == "no_show":
            return not self.noshow_settled
        return super()._hms_can_settle()

    def _hms_after_settle(self):
        if self.state == "no_show":
            self.sudo().noshow_settled = True
            self._hms_log(self.env._("No-show bill settled by %s.", self.env.user.name))
            return True
        return super()._hms_after_settle()

    def action_open_checkout_wizard(self):
        if self.state == "no_show":
            self.ensure_one()
            return {
                "type": "ir.actions.act_window", "name": self.env._("Settle no-show bill"),
                "res_model": "hms.checkout.wizard", "view_mode": "form", "target": "new",
                "context": {"default_reservation_id": self.id},
            }
        return super().action_open_checkout_wizard()

    def action_cancel(self):
        if self.filtered(lambda r: r.state == "no_show"):
            raise UserError(self.env._("A no-show stays on record. Settle its bill instead."))
        return super().action_cancel()
