from . import models, wizard


def post_init_hook(env):
    env["res.company"].search([])._hms_stores_setup()
