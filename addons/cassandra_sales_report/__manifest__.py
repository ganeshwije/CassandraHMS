{
    "name": "Cassandra HMS - Sales report",
    "summary": "Sales by department (gross, discounts and FoC, refunds, net, service charge, VAT), payments, users and bills, as PDF and Excel",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_coa"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "report/sales_report.xml",
        "views/sales_report_views.xml",
    ],
    "installable": True,
}
