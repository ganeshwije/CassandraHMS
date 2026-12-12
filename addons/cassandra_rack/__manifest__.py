{
    "name": "Cassandra HMS - Room rack and availability",
    "summary": "Room rack with drag-and-drop room moves, unallocated bookings, and room availability by day",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_reservation", "cassandra_housekeeping"],
    "data": [
        "security/ir.model.access.csv",
        "wizard/availability_views.xml",
        "views/rack_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "cassandra_rack/static/src/**/*",
        ],
    },
    "installable": True,
}
