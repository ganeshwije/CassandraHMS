{
    "name": "Cassandra HMS Branding",
    "summary": "Cassandra HMS look and name; hides upstream upsell and phone-home features",
    "version": "19.0.1.0.0",
    "category": "Hidden",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["web", "mail", "mail_bot", "base_setup"],
    "data": [
        "data/branding_data.xml",
        "views/webclient_templates.xml",
        "views/mail_templates.xml",
    ],
    "assets": {
        "web._assets_primary_variables": [
            ("before", "web/static/src/scss/primary_variables.scss",
             "cassandra_branding/static/src/scss/primary_variables.scss"),
        ],
        "web.assets_backend": [
            "cassandra_branding/static/src/scss/branding.scss",
            "cassandra_branding/static/src/js/*.js",
            "cassandra_branding/static/src/js/*.xml",
        ],
        "web.assets_frontend": [
            "cassandra_branding/static/src/scss/login.scss",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
}
