BRAND = "Cassandra HMS"


def post_init_hook(env):
    """Brand values that live in records other modules create."""
    icp = env["ir.config_parameter"].sudo()
    icp.set_param("web.web_app_name", BRAND)
    # Stop the weekly "publisher warranty" call home to the upstream vendor.
    cron = env.ref("mail.ir_cron_module_update_notification", raise_if_not_found=False)
    if cron:
        cron.active = False
