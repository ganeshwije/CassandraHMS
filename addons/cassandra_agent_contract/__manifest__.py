{
    "name": "Cassandra HMS - Travel agent contracts",
    "summary": "Seasonal contract rates per agent, category, occupancy and meal plan, with maker-checker approval",
    "version": "19.0.1.0.0",
    "category": "Hotel",
    "author": "Cassandra HMS",
    "license": "LGPL-3",
    "depends": ["cassandra_hotel", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "data/sequence.xml",
        "views/agent_contract_views.xml",
    ],
    "installable": True,
}
