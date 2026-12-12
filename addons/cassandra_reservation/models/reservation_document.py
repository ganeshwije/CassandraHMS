from odoo import api, fields, models
from odoo.exceptions import UserError

DOC_TYPES = [
    ("original", "Original booking voucher"),
    ("amended", "Amended voucher"),
    ("rooming", "Rooming list"),
    ("other", "Other document"),
]


class ReservationDocument(models.Model):
    """Booking vouchers and other documents, append-only.

    Nothing is overwritten: a revised voucher is a new "Amended voucher" record and the
    earlier ones stay. An amended voucher sends the booking back for both approvals.
    """

    _name = "hms.reservation.document"
    _description = "Reservation document / voucher"
    _order = "id desc"

    reservation_id = fields.Many2one("hms.reservation", required=True, ondelete="cascade", index=True)
    doc_type = fields.Selection(DOC_TYPES, "Document type", required=True, default="original")
    file = fields.Binary("File", attachment=True, required=True)
    filename = fields.Char()
    ref_no = fields.Char("Voucher / reference no.")
    issue_date = fields.Date("Issue date on the document")
    comment = fields.Char("Description, or reason for the amendment")
    version_label = fields.Char("Version", readonly=True)
    is_current_voucher = fields.Boolean("Current voucher", compute="_compute_is_current_voucher")

    @api.depends("reservation_id.document_ids", "doc_type")
    def _compute_is_current_voucher(self):
        for doc in self:
            vouchers = doc.reservation_id.document_ids.filtered(lambda d: d.doc_type in ("original", "amended"))
            doc.is_current_voucher = bool(vouchers) and doc == vouchers.sorted("id")[-1:]

    def _summary(self):
        self.ensure_one()
        return f"{dict(DOC_TYPES)[self.doc_type]} {self.version_label or ''} {self.filename or ''}".strip()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("doc_type") == "amended" and not (vals.get("comment") or "").strip():
                raise UserError(self.env._("Give the reason for the amended voucher."))
        docs = super().create(vals_list)
        for doc in docs:
            same = doc.reservation_id.document_ids.filtered(lambda d: d.doc_type == doc.doc_type)
            n = len(same)
            label = self.env._("Amendment %s", n) if doc.doc_type == "amended" else (
                self.env._("Original") if n == 1 else f"#{n}")
            doc.sudo().version_label = label
            res = doc.reservation_id
            if doc.doc_type in ("original", "amended") and res.no_voucher:
                res.with_context(hms_no_bump=True).write({"no_voucher": False})
            if (
                doc.doc_type == "amended"
                and res.state in ("tentative", "confirmed")
                and not self.env.context.get("hms_no_bump")
            ):
                res._bump(self.env._("Revised voucher: %s", doc.comment), [f"New {doc._summary()}"])
        return docs

    def write(self, vals):
        if not self.env.su:
            raise UserError(self.env._("Documents are never changed. Upload a new version instead."))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise UserError(self.env._("Documents are never deleted: the history is kept."))
        return super().unlink()
