{
    "name": "Cassandra HMS - Purchasing",
    "summary": "Purchase requisitions with approval by value (review, amend, remarks, history), purchase orders "
               "from requisitions with the 10% rule, PO approval by the F&B Manager or GM, rejected POs back "
               "for editing, approved-PO snapshot, print and WhatsApp share",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_coa", "purchase_stock"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/sequence.xml",
        "wizard/purchase_wizard_views.xml",
        "views/requisition_views.xml",
        "views/purchase_order_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
