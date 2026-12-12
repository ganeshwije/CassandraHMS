{
    "name": "Cassandra HMS - IRD e-invoicing (RAMIS)",
    "summary": "Sends every customer invoice and credit note to the IRD (RAMIS VAT invoice data), with a queue, "
               "retries, fix-and-resend and a CSV file for manual upload",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_coa", "account"],
    "data": [
        "security/ir.model.access.csv",
        "data/cron.xml",
        "wizard/einvoice_wizard_views.xml",
        "views/einvoice_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
