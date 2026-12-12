"""Sales report built from posted customer bills and payments.

Reservation values and advance deposits are not sales: only posted customer
invoices, credit notes and receipts count. Department comes from the income
account the line is posted to.
"""
import base64
import io
from collections import defaultdict
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

DEPARTMENTS = {
    "402100": "Rooms",
    "403100": "Restaurant 1",
    "403110": "Restaurant 2",
    "403120": "Bar",
    "403130": "Room service",
    "404100": "Minibar",
    "404110": "Laundry",
    "404120": "Spa",
    "404130": "Transport",
}
DISCOUNT_ACCOUNTS = ("402110", "402120")   # FoC allowance, discounts allowed
RETURN_ACCOUNTS = ("402130",)              # sales returns and allowances
COLUMNS = [
    ("gross", "Gross sales"),
    ("disc", "Discounts / FoC"),
    ("refund", "Refunds / credit notes"),
    ("net", "Net sales"),
    ("sc", "Service charge"),
    ("vat", "VAT"),
    ("total", "Total billed"),
]
SALE_TYPES = ("out_invoice", "out_refund", "out_receipt")
LIVE_PAYMENT_STATES = ("in_process", "paid")


def fmt(value):
    return "{:,.2f}".format(value or 0.0)


def _blank():
    return dict.fromkeys(("gross", "disc", "refund", "net", "sc", "vat", "total"), 0.0)


class SalesReportWizard(models.TransientModel):
    _name = "hms.sales.report.wizard"
    _description = "Sales report"

    period = fields.Selection(
        [("day", "One day"), ("month", "One month"), ("range", "Date range")],
        default="day", required=True)
    date_from = fields.Date("From", required=True,
                            default=lambda self: fields.Date.context_today(self) - timedelta(days=1))
    date_to = fields.Date("To", required=True,
                          default=lambda self: fields.Date.context_today(self) - timedelta(days=1))
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    preview_html = fields.Html(compute="_compute_preview_html", sanitize=False)
    can_export = fields.Boolean(compute="_compute_can_export")
    xlsx_file = fields.Binary(attachment=False, readonly=True)
    xlsx_name = fields.Char(readonly=True)

    @api.depends("period")
    def _compute_display_name(self):
        for wiz in self:
            wiz.display_name = self.env._("Sales report")

    def _compute_can_export(self):
        allowed = self.env.user.has_group("cassandra_sales_report.group_hms_sales_export")
        for wiz in self:
            wiz.can_export = allowed

    @api.onchange("period", "date_from")
    def _onchange_period(self):
        if not self.date_from:
            return
        if self.period == "day":
            self.date_to = self.date_from
        elif self.period == "month":
            self.date_from = self.date_from.replace(day=1)
            self.date_to = self.date_from + relativedelta(months=1, days=-1)
        elif self.date_to and self.date_to < self.date_from:
            self.date_to = self.date_from

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for wiz in self:
            if wiz.date_to < wiz.date_from:
                raise UserError(self.env._("'To' must be on or after 'From'."))
            if (wiz.date_to - wiz.date_from).days > 366:
                raise UserError(self.env._("Choose a period of one year or less."))

    # ------------------------------------------------------------------ data
    def _dept_for(self, account):
        code = account.code or ""
        if code in DEPARTMENTS:
            return DEPARTMENTS[code]
        return self.env._("Other")

    def _sales_data(self):
        """Everything the screen, PDF and Excel show, in company currency."""
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group("cassandra_sales_report.group_hms_sales_view")):
            raise AccessError(self.env._("You are not allowed to see the sales report."))
        company = self.company_id
        env = self.sudo().with_company(company).env  # staff need no accounting rights to read totals
        sc_taxes = company.hms_sc_tax_id
        moves = env["account.move"].search([
            ("company_id", "=", company.id),
            ("state", "=", "posted"),
            ("move_type", "in", SALE_TYPES),
            ("date", ">=", self.date_from),
            ("date", "<=", self.date_to),
        ], order="date, name")

        dept = defaultdict(_blank)
        users = defaultdict(lambda: {"billed": 0.0, "collected": 0.0})
        bills = []
        for move in moves:
            is_refund = move.move_type == "out_refund"
            products = move.line_ids.filtered(lambda l: l.display_type == "product")
            taxes = move.line_ids.filtered(lambda l: l.display_type == "tax")
            # positive = sale
            sc_total = -sum(taxes.filtered(lambda l: l.tax_line_id in sc_taxes).mapped("balance"))
            vat_total = -sum(taxes.filtered(lambda l: l.tax_line_id not in sc_taxes).mapped("balance"))

            # department of the bill = the one with most revenue (discount lines join it)
            by_dept = defaultdict(float)
            for line in products:
                if line.account_id.code not in DISCOUNT_ACCOUNTS + RETURN_ACCOUNTS:
                    by_dept[self._dept_for(line.account_id)] += -line.balance
            main = max(by_dept, key=lambda k: abs(by_dept[k])) if by_dept else self.env._("Rooms")

            line_dept = {}
            for line in products:
                amount = -line.balance
                code = line.account_id.code
                name = main if code in DISCOUNT_ACCOUNTS + RETURN_ACCOUNTS else self._dept_for(line.account_id)
                line_dept[line] = name
                row = dept[name]
                if is_refund or code in RETURN_ACCOUNTS:
                    row["refund"] += amount
                elif code in DISCOUNT_ACCOUNTS:
                    row["disc"] += amount
                elif line.discount and line.discount < 100:
                    gross = amount / (1 - line.discount / 100.0)
                    row["gross"] += gross
                    row["disc"] += amount - gross
                else:
                    row["gross"] += amount
                row["net"] += amount

            # share the bill's real SC and VAT over the lines that carry the tax
            for total, key, wanted in ((sc_total, "sc", True), (vat_total, "vat", False)):
                if not total:
                    continue
                carriers = products.filtered(
                    lambda l: any((t in sc_taxes) == wanted for t in l.tax_ids)) or products
                base = sum(-l.balance for l in carriers)
                if not base:
                    dept[main][key] += total
                    continue
                for line in carriers:
                    dept[line_dept[line]][key] += total * (-line.balance) / base

            net = sum(-l.balance for l in products)
            total = net + sc_total + vat_total
            user = (move.invoice_user_id or move.create_uid).name or self.env._("System")
            users[user]["billed"] += total
            bills.append({
                "date": move.date, "name": move.name, "partner": move.partner_id.display_name or "",
                "dept": ", ".join(sorted(set(line_dept.values()))) or main,
                "kind": self.env._("Credit note") if is_refund else self.env._("Bill"),
                "net": net, "sc": sc_total, "vat": vat_total, "total": total, "user": user,
            })
        for row in dept.values():
            row["total"] = row["net"] + row["sc"] + row["vat"]

        payments = env["account.payment"].search([
            ("company_id", "=", company.id),
            ("partner_type", "=", "customer"),
            ("state", "in", LIVE_PAYMENT_STATES),
            ("date", ">=", self.date_from),
            ("date", "<=", self.date_to),
        ], order="date")
        methods = defaultdict(lambda: {"bills": 0.0, "advance": 0.0, "refund": 0.0})
        collected = advances = refunds_paid = 0.0
        for pay in payments:
            amount = pay.amount_company_currency_signed
            row = methods[pay.journal_id.name]
            if amount < 0:
                row["refund"] += amount
                refunds_paid += amount
            elif pay.reconciled_invoice_ids:
                row["bills"] += amount
                collected += amount
            else:
                row["advance"] += amount
                advances += amount
            users[(pay.create_uid.name or self.env._("System"))]["collected"] += amount

        dept_rows = sorted(dept.items(), key=lambda kv: -kv[1]["total"])
        totals = _blank()
        for _name, row in dept_rows:
            for key in totals:
                totals[key] += row[key]
        open_credit = sum(m.amount_residual_signed for m in moves if m.move_type != "out_refund")
        return {
            "company": company,
            "currency": company.currency_id,
            "date_from": self.date_from,
            "date_to": self.date_to,
            "columns": COLUMNS,
            "departments": dept_rows,
            "totals": totals,
            "summary": [
                (self.env._("Earned: total billed in the period"), totals["total"]),
                (self.env._("Collected against bills (cash, card, bank)"), collected),
                (self.env._("Still owed on these bills (guest or city ledger)"), open_credit),
                (self.env._("Advance deposits and payments on account (not sales)"), advances),
                (self.env._("Refunds paid out"), refunds_paid),
            ],
            "methods": sorted(methods.items()),
            "users": sorted(users.items()),
            "bills": bills,
            "printed_by": self.env.user.name,
            "printed_on": fields.Datetime.context_timestamp(self, fields.Datetime.now()),
        }

    @api.depends("date_from", "date_to", "company_id")
    def _compute_preview_html(self):
        for wiz in self:
            if not (wiz.date_from and wiz.date_to) or wiz.date_to < wiz.date_from:
                wiz.preview_html = False
                continue
            wiz.preview_html = self.env["ir.qweb"]._render(
                "cassandra_sales_report.sales_report_body", {"d": wiz._sales_data(), "screen": True, "fmt": fmt})

    # --------------------------------------------------------------- outputs
    def _check_export(self):
        if not self.env.user.has_group("cassandra_sales_report.group_hms_sales_export"):
            raise AccessError(self.env._(
                "Printing and export need the 'Print and export the sales report' permission "
                "(GM, Front Office Manager and Accountant have it)."))

    def _period_label(self):
        self.ensure_one()
        if self.date_from == self.date_to:
            return str(self.date_from)
        return f"{self.date_from} to {self.date_to}"

    def action_print_pdf(self):
        self.ensure_one()
        self._check_export()
        return self.env.ref("cassandra_sales_report.action_report_sales").report_action(self)

    def action_export_xlsx(self):
        self.ensure_one()
        self._check_export()
        self.write({
            "xlsx_file": base64.b64encode(self._build_xlsx()),
            "xlsx_name": f"sales-report-{self.date_from}-to-{self.date_to}.xlsx",
        })
        return {
            "type": "ir.actions.act_url",
            "target": "self",
            "url": f"/web/content?model={self._name}&id={self.id}&field=xlsx_file"
                   f"&filename_field=xlsx_name&download=true",
        }

    def _build_xlsx(self):
        import xlsxwriter  # shipped with Odoo

        d = self._sales_data()
        out = io.BytesIO()
        book = xlsxwriter.Workbook(out, {"in_memory": True})
        bold = book.add_format({"bold": True})
        title = book.add_format({"bold": True, "font_size": 14})
        money = book.add_format({"num_format": "#,##0.00"})
        money_b = book.add_format({"num_format": "#,##0.00", "bold": True, "top": 1})
        head = book.add_format({"bold": True, "bg_color": "#1d5c47", "font_color": "#ffffff", "text_wrap": True})
        cur = d["currency"].name

        ws = book.add_worksheet("Sales by department")
        ws.write(0, 0, f"Sales report {self._period_label()}", title)
        ws.write(1, 0, d["company"].name)
        ws.write(2, 0, "Built from posted bills and credit notes only. Reservation values and advance deposits are not sales.")
        ws.write_row(4, 0, ["Department"] + [label for _k, label in COLUMNS], head)
        r = 5
        for name, row in d["departments"]:
            ws.write(r, 0, name)
            for c, (key, _label) in enumerate(COLUMNS, start=1):
                ws.write_number(r, c, row[key], money)
            r += 1
        ws.write(r, 0, f"Total {cur}", bold)
        for c, (key, _label) in enumerate(COLUMNS, start=1):
            ws.write_number(r, c, d["totals"][key], money_b)
        r += 2
        for label, value in d["summary"]:
            ws.write(r, 0, label)
            ws.write_number(r, 1, value, money)
            r += 1
        ws.set_column(0, 0, 44)
        ws.set_column(1, len(COLUMNS), 16)

        ws = book.add_worksheet("Payments and users")
        ws.write_row(0, 0, ["Payment method", "Against bills", "Advances / on account", "Refunds paid"], head)
        r = 1
        for name, row in d["methods"]:
            ws.write(r, 0, name)
            ws.write_number(r, 1, row["bills"], money)
            ws.write_number(r, 2, row["advance"], money)
            ws.write_number(r, 3, row["refund"], money)
            r += 1
        r += 1
        ws.write_row(r, 0, ["Cashier / user", "Billed", "Collected"], head)
        r += 1
        for name, row in d["users"]:
            ws.write(r, 0, name)
            ws.write_number(r, 1, row["billed"], money)
            ws.write_number(r, 2, row["collected"], money)
            r += 1
        ws.set_column(0, 0, 30)
        ws.set_column(1, 3, 18)

        ws = book.add_worksheet("Bills")
        ws.write_row(0, 0, ["Date", "Number", "Type", "Guest / company", "Department", "Net", "Service charge", "VAT", "Total", "User"], head)
        for r, bill in enumerate(d["bills"], start=1):
            ws.write(r, 0, str(bill["date"]))
            ws.write(r, 1, bill["name"])
            ws.write(r, 2, bill["kind"])
            ws.write(r, 3, bill["partner"])
            ws.write(r, 4, bill["dept"])
            for c, key in enumerate(("net", "sc", "vat", "total"), start=5):
                ws.write_number(r, c, bill[key], money)
            ws.write(r, 9, bill["user"])
        ws.set_column(0, 2, 12)
        ws.set_column(3, 4, 26)
        ws.set_column(5, 8, 15)
        ws.set_column(9, 9, 20)
        book.close()
        return out.getvalue()


class SalesReportPdf(models.AbstractModel):
    _name = "report.cassandra_sales_report.report_sales"
    _description = "Sales report PDF"

    @api.model
    def _get_report_values(self, docids, data=None):
        wizards = self.env["hms.sales.report.wizard"].browse(docids)
        wizards._check_export()
        return {
            "doc_ids": docids,
            "doc_model": "hms.sales.report.wizard",
            "docs": wizards,
            "reports": [w._sales_data() for w in wizards],
            "fmt": fmt,
        }
