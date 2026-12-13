{
    "name": "Cassandra HMS - Website booking",
    "summary": "Public JSON routes for the hotel website: room availability with the direct rate, and booking "
               "requests that arrive as draft reservations for the Front Office Manager and Accountant to "
               "approve. Rate-limited, validated, no card data. The guest is e-mailed once the booking is confirmed.",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_rack", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "data/booking_data.xml",
        "views/booking_views.xml",
    ],
    "installable": True,
}
