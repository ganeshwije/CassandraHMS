"""IRD VAT invoice data (RAMIS e-invoicing).

The IRD notice SEC/PN/VAT/2026-03 asks VAT-registered businesses to send invoice data to RAMIS from their
own system in real time, through a secure web API. The API field list is given to each business when it
joins the pilot, so the live sender below posts a plain JSON record and is meant to be adjusted to the
IRD's specification once the hotel has it. Until then the hotel works in "Check only" mode: every record is
checked and kept, and a CSV file can be uploaded on the RAMIS e-Service.

Records sent to RAMIS are never edited or deleted: a mistake in an amount is corrected with a credit note.
"""
import json
import logging
import re

import requests

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

VAT_FORMAT = re.compile(r"^\d{9}-\d{4}$")
STATES = [("queued", "Queued"), ("accepted", "Accepted"), ("failed", "Failed")]
SCHEDULES = [("01", "Schedule 01 · invoices"), ("04", "Schedule 04 · credit and debit notes")]


class RamisOutage(Exception):
    """RAMIS could not be reached: the record stays queued and is sent again later."""


class ResCompany(models.Model):
    _inherit = "res.company"

    hms_ramis_mode = fields.Selection(
        [("off", "Off"), ("check", "Check only (no connection yet)"), ("live", "Send to RAMIS")],
        "IRD e-invoicing", default="check", required=True,
        help="Check only: every invoice is checked and kept for the CSV upload. "
             "Send to RAMIS: invoices are sent to the IRD web API every few minutes.")
    hms_ramis_endpoint = fields.Char("RAMIS API address", groups="base.group_system")
    hms_ramis_user = fields.Char("RAMIS API user", groups="base.group_system")
    hms_ramis_key = fields.Char("RAMIS API key", groups="base.group_system")


class ResPartner(models.Model):
    _inherit = "res.partner"

    hms_not_vat_registered = fields.Boolean(
        "Not VAT-registered", help="A Sri Lankan company without a VAT number. Its invoices go to the IRD without one.")


class AccountMove(models.Model):
    _inherit = "account.move"

    hms_einvoice_ids = fields.One2many("hms.einvoice", "move_id", readonly=True)
    hms_einvoice_state = fields.Selection(STATES, "IRD e-invoice", compute="_compute_hms_einvoice_state")

    @api.depends("hms_einvoice_ids.state")
    def _compute_hms_einvoice_state(self):
        for move in self:
            move.hms_einvoice_state = move.sudo().hms_einvoice_ids[:1].state or False

    def _post(self, soft=True):
        posted = super()._post(soft)
        to_send = posted.filtered(lambda m: m.move_type in ("out_invoice", "out_refund")
                                  and m.company_id.hms_ramis_mode != "off")
        if to_send:
            self.env["hms.einvoice"].sudo()._hms_queue(to_send)
        return posted

    def button_draft(self):
        sent = self.filtered(lambda m: m.sudo().hms_einvoice_ids.filtered(lambda e: e.state in ("accepted", "queued")))
        if sent:
            raise UserError(self.env._(
                "%s has gone to the IRD (or is about to). It cannot be changed: issue a credit note instead.",
                ", ".join(sent.mapped("name"))))
        return super().button_draft()


class EInvoice(models.Model):
    """One invoice or credit note as sent to RAMIS."""
    _name = "hms.einvoice"
    _description = "IRD e-invoice record"
    _order = "id desc"
    _rec_name = "invoice_number"

    move_id = fields.Many2one("account.move", "Invoice", required=True, ondelete="restrict", index=True, readonly=True)
    company_id = fields.Many2one(related="move_id.company_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    schedule = fields.Selection(SCHEDULES, required=True, readonly=True)
    state = fields.Selection(STATES, default="queued", required=True, readonly=True, index=True)
    invoice_number = fields.Char("Number", readonly=True)
    invoice_date = fields.Date(readonly=True)
    partner_id = fields.Many2one("res.partner", "Buyer", readonly=True)
    buyer_vat = fields.Char("Buyer VAT number", readonly=True)
    value = fields.Monetary("Value excl. VAT", readonly=True, help="Net plus service charge, LKR")
    service_charge = fields.Monetary(readonly=True)
    vat_amount = fields.Monetary("VAT", readonly=True)
    total = fields.Monetary(readonly=True)
    original_number = fields.Char("Original invoice", readonly=True, help="For credit notes")
    attempts = fields.Integer(readonly=True)
    last_error = fields.Char("Problem", readonly=True)
    sent_on = fields.Datetime(readonly=True)
    ird_reference = fields.Char("IRD reference", readonly=True)
    payload = fields.Text("Data sent", readonly=True)

    _move_unique = models.Constraint("UNIQUE(move_id)", "This invoice already has an e-invoice record.")

    def write(self, vals):
        if not self.env.context.get("hms_einvoice_system"):
            raise UserError(self.env._("E-invoice records are kept as sent. Use Fix and resend."))
        return super().write(vals)

    def unlink(self):
        raise UserError(self.env._("E-invoice records are never deleted."))

    # ------------------------------------------------------------ building the record
    @api.model
    def _hms_queue(self, moves):
        records = self
        for move in moves:
            record = self.search([("move_id", "=", move.id)], limit=1)
            if not record:
                record = self.create({"move_id": move.id, "schedule": "04" if move.move_type == "out_refund" else "01"})
            records |= record
        records._hms_refresh()
        records.filtered(lambda r: r.company_id.hms_ramis_mode == "check")._hms_send()
        return records

    def _hms_amounts(self):
        move = self.move_id
        company = move.company_id
        sign = -1 if move.move_type == "out_refund" else 1
        tax_lines = move.line_ids.filtered("tax_line_id")
        sc = -sum(tax_lines.filtered(lambda l: l.tax_line_id == company.hms_sc_tax_id).mapped("balance")) * sign
        vat = -sum(tax_lines.filtered(lambda l: l.tax_line_id != company.hms_sc_tax_id).mapped("balance")) * sign
        net = abs(move.amount_untaxed_signed)
        return net, sc, vat

    def _hms_refresh(self):
        for rec in self:
            move = rec.move_id
            buyer = move.commercial_partner_id
            net, sc, vat = rec._hms_amounts()
            rec.with_context(hms_einvoice_system=True).write({
                "invoice_number": move.name, "invoice_date": move.invoice_date, "partner_id": buyer.id,
                "buyer_vat": (buyer.vat or "").strip() or False,
                "value": net + sc, "service_charge": sc, "vat_amount": vat, "total": net + sc + vat,
                "original_number": move.reversed_entry_id.name or False,
            })
            rec.with_context(hms_einvoice_system=True).payload = json.dumps(rec._hms_payload(), indent=1)

    def _hms_payload(self):
        self.ensure_one()
        move, company = self.move_id, self.move_id.company_id
        return {
            "schedule": self.schedule,
            "seller_vat": company.vat or "",
            "seller_name": company.name,
            "invoice_number": self.invoice_number,
            "invoice_date": str(self.invoice_date or ""),
            "original_invoice_number": self.original_number or "",
            "buyer_vat": self.buyer_vat or "",
            "buyer_name": self.partner_id.name or "",
            "buyer_country": self.partner_id.country_id.code or "",
            "invoice_currency": move.currency_id.name,
            "value_excl_vat_lkr": round(self.value, 2),
            "service_charge_lkr": round(self.service_charge, 2),
            "vat_lkr": round(self.vat_amount, 2),
            "total_lkr": round(self.total, 2),
            "lines": [
                {"description": line.name, "quantity": line.quantity,
                 "value_lkr": round(abs(line.balance), 2)}
                for line in move.invoice_line_ids.filtered(lambda l: l.display_type == "product")
            ],
        }

    def _hms_problem(self):
        """Why the IRD would refuse this record, in words the accountant can act on."""
        self.ensure_one()
        company, buyer = self.company_id, self.partner_id
        if not company.vat or not VAT_FORMAT.match(company.vat.strip()):
            return self.env._("The hotel's own VAT number is missing or not like 123456789-7000 (company settings).")
        if self.buyer_vat:
            local = not buyer.country_id or buyer.country_id.code == "LK"
            if local and not VAT_FORMAT.match(self.buyer_vat):
                return self.env._("Buyer VAT number %s is not like 123456789-7000.", self.buyer_vat)
        elif buyer.is_company and buyer.country_id.code == "LK" and not buyer.hms_not_vat_registered:
            return self.env._("Buyer VAT number missing for %s (a Sri Lankan company).", buyer.name)
        if self.schedule == "04" and not self.original_number:
            return self.env._("A credit note must name the original invoice.")
        return False

    # ------------------------------------------------------------ sending
    def _hms_send(self):
        for rec in self.filtered(lambda r: r.state != "accepted"):
            vals = {"attempts": rec.attempts + 1, "sent_on": fields.Datetime.now()}
            problem = rec._hms_problem()
            if problem:
                vals.update(state="failed", last_error=problem)
            else:
                try:
                    reference = rec._hms_transport()
                    vals.update(state="accepted", last_error=False, ird_reference=reference)
                except RamisOutage as err:
                    vals.update(state="queued", last_error=str(err))
                except UserError as err:
                    vals.update(state="failed", last_error=err.args[0])
            rec.with_context(hms_einvoice_system=True).write(vals)
        return True

    def _hms_transport(self):
        """Hand the record to RAMIS and return the IRD reference."""
        self.ensure_one()
        company = self.company_id.sudo()
        if company.hms_ramis_mode == "check":
            return self.env._("CHECKED-%s", self.invoice_number)
        if not company.hms_ramis_endpoint:
            raise RamisOutage(self.env._("The RAMIS API address is not set yet."))
        try:
            reply = requests.post(company.hms_ramis_endpoint, data=self.payload, timeout=20,
                                  headers={"Content-Type": "application/json"},
                                  auth=(company.hms_ramis_user or "", company.hms_ramis_key or ""))
        except requests.RequestException as err:
            raise RamisOutage(self.env._("RAMIS could not be reached: %s", err)) from err
        if reply.status_code >= 500 or reply.status_code in (408, 429):
            raise RamisOutage(self.env._("RAMIS is busy (HTTP %s).", reply.status_code))
        if reply.status_code >= 400:
            raise UserError(self.env._("RAMIS refused the record (HTTP %(c)s): %(t)s",
                                       c=reply.status_code, t=reply.text[:300]))
        try:
            body = reply.json()
        except ValueError:
            body = {}
        return str(body.get("reference") or body.get("id") or reply.status_code)

    def action_send_queued(self):
        """List button: send the selected records, or every queued one."""
        records = self.filtered(lambda r: r.state == "queued") or self.search([("state", "=", "queued")])
        records.sudo()._hms_send()
        return True

    @api.model
    def _cron_send_queued(self):
        queued = self.sudo().search([("state", "=", "queued")], limit=500)
        queued._hms_send()
        return len(queued)

    def action_open_fix(self):
        self.ensure_one()
        if self.state == "accepted":
            raise UserError(self.env._("Accepted records are corrected with a credit note."))
        return {
            "type": "ir.actions.act_window", "name": self.env._("Fix and resend"),
            "res_model": "hms.einvoice.fix.wizard", "view_mode": "form", "target": "new",
            "context": {"default_einvoice_id": self.id, "default_buyer_vat": self.buyer_vat},
        }
