from . import models


def post_init_hook(env):
    for company in env["res.company"].search([("parent_id", "=", False)]):
        company._hms_setup_accounting()
