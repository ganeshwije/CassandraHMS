{
    "name": "Cassandra HMS - Housekeeping",
    "summary": "Room status board; only Housekeeping Supervisors and Managers change room status",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_hotel"],
    "data": [
        "security/ir.model.access.csv",
        "wizard/room_status_wizard_views.xml",
        "views/housekeeping_views.xml",
    ],
    "installable": True,
}
