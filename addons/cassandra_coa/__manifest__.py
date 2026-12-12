{
    "name": "Cassandra HMS - Chart of accounts",
    "summary": "Sri Lanka chart of accounts with hotel (USALI-style) accounts, 10% service charge, 18% VAT and cost centres",
    "version": "19.0.1.0.0",
    "category": "Accounting/Localizations",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["account", "analytic", "l10n_lk", "cassandra_hotel"],
    "data": [
        "views/res_company_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
}
