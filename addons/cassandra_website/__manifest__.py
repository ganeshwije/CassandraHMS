{
    "name": "Cassandra HMS - Website content",
    "summary": "Lets staff edit the public website from the HMS: news, events and offers, gallery photos, "
               "room photos and wording, and the front-page texts. The website reads them over a public "
               "JSON route, so changes appear without touching code.",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_booking_api"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/website_data.xml",
        "views/website_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
