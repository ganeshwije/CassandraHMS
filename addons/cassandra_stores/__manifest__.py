{
    "name": "Cassandra HMS - Stores",
    "summary": "Goods issues to departments, returns to stores with inspection, wastage and breakage with limits, "
               "stock write-off with approval and witnessed disposal, purchase returns with the supplier bill "
               "effect, reversals by the Financial Controller, stock on hand and all stock movements",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_purchase"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/sequence.xml",
        "data/reasons.xml",
        "wizard/stores_wizard_views.xml",
        "views/stock_document_views.xml",
        "views/stores_views.xml",
        "views/menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
}
