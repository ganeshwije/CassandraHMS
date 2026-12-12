{
    "name": "Cassandra HMS - Themes",
    "summary": "Colour themes each user picks for themselves: Sigiriya, Light, Dark, Pastel, Pool and Sunset",
    "version": "19.0.1.0.0",
    "category": "Hidden",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_branding"],
    "data": ["views/res_users_views.xml"],
    "assets": {
        "web.assets_backend": [
            "cassandra_themes/static/src/themes.scss",
            "cassandra_themes/static/src/themes.js",
            "cassandra_themes/static/src/themes.xml",
        ],
    },
    "installable": True,
    "auto_install": True,
}
