{
    "name": "Cassandra HMS - Night audit",
    "summary": "End-of-day close: posts tonight's room charges, marks no-shows (with no-show fee), flags late departures, "
               "sets occupied rooms dirty, runs the passport retention job and moves the business date on",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_folio"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "wizard/night_audit_wizard_views.xml",
        "views/night_audit_views.xml",
        "views/reservation_views.xml",
        "report/night_audit_report.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
