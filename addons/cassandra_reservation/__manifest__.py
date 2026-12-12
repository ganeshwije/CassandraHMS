{
    "name": "Cassandra HMS - Reservations",
    "summary": "Night-by-night reservations, two-stage FOM and Accountant approval, contract rates",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_hotel", "cassandra_agent_contract", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "security/reservation_rules.xml",
        "data/sequence.xml",
        "wizard/return_wizard_views.xml",
        "views/reservation_views.xml",
        "views/menus.xml",
        "data/user_data.xml",
    ],
    "installable": True,
}
