import base64
import csv
import io

from odoo import fields, models
from odoo.exceptions import UserError

from ..models.einvoice import VAT_FORMAT


class EInvoiceFixWizard(models.TransientModel):
    _name = "hms.einvoice.fix.wizard"
    _description = "Fix the buyer's VAT number and send again"

    einvoice_id = fields.Many2one("hms.einvoice", required=True, readonly=True)
    partner_id = fields.Many2one(related="einvoice_id.partner_id")
    last_error = fields.Char(related="einvoice_id.last_error")
    buyer_vat = fields.Char("Buyer VAT number", help="Like 123456789-7000")
    not_vat_registered = fields.Boolean("The buyer is not VAT-registered")

    def action_resend(self):
        self.ensure_one()
        record = self.einvoice_id
        if record.state == "accepted":
            raise UserError(self.env._("Accepted records are corrected with a credit note."))
        vat = (self.buyer_vat or "").strip()
        if vat and not VAT_FORMAT.match(vat):
            raise UserError(self.env._("Write the VAT number like 123456789-7000."))
        if not vat and not self.not_vat_registered:
            raise UserError(self.env._("Give the VAT number, or tick that the buyer is not VAT-registered."))
        # only the buyer's VAT details change; amounts are never edited here
        self.partner_id.sudo().write({"vat": vat or False, "hms_not_vat_registered": self.not_vat_registered and not vat})
        record.sudo()._hms_refresh()
        record.sudo().with_context(hms_einvoice_system=True).write({"state": "queued", "last_error": False})
        if record.company_id.hms_ramis_mode == "check":
            record.sudo()._hms_send()
        return {"type": "ir.actions.act_window_close"}


class EInvoiceExportWizard(models.TransientModel):
    _name = "hms.einvoice.export.wizard"
    _description = "VAT invoice data file for the RAMIS e-Service"

    date_from = fields.Date(required=True, default=lambda self: fields.Date.context_today(self).replace(day=1))
    date_to = fields.Date(required=True, default=fields.Date.context_today)
    schedule = fields.Selection([("01", "Schedule 01 · invoices"), ("04", "Schedule 04 · credit and debit notes")],
                                required=True, default="01")
    include_failed = fields.Boolean("Include records that failed the check")
    file = fields.Binary(readonly=True)
    file_name = fields.Char()

    def _rows(self):
        domain = [("schedule", "=", self.schedule), ("invoice_date", ">=", self.date_from),
                  ("invoice_date", "<=", self.date_to), ("company_id", "=", self.env.company.id)]
        if not self.include_failed:
            domain.append(("state", "!=", "failed"))
        return self.env["hms.einvoice"].search(domain, order="invoice_date, invoice_number")

    def action_export(self):
        self.ensure_one()
        records = self._rows()
        if not records:
            raise UserError(self.env._("Nothing to export for these dates."))
        out = io.StringIO()
        writer = csv.writer(out)
        header = ["Invoice date", "Invoice number", "Buyer VAT number", "Buyer name",
                  "Value excluding VAT (LKR)", "Service charge (LKR)", "VAT (LKR)", "Total (LKR)"]
        if self.schedule == "04":
            header.insert(2, "Original invoice number")
        writer.writerow(header)
        for rec in records:
            row = [rec.invoice_date, rec.invoice_number, rec.buyer_vat or "", rec.partner_id.name or "",
                   f"{rec.value:.2f}", f"{rec.service_charge:.2f}", f"{rec.vat_amount:.2f}", f"{rec.total:.2f}"]
            if self.schedule == "04":
                row.insert(2, rec.original_number or "")
            writer.writerow(row)
        self.write({"file": base64.b64encode(out.getvalue().encode("utf-8-sig")),
                    "file_name": f"VAT-schedule-{self.schedule}-{self.date_from}-{self.date_to}.csv"})
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "view_mode": "form", "target": "new"}
