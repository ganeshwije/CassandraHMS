from odoo import api, fields, models

THEMES = [
    ("sigiriya", "Sigiriya (forest green)"),
    ("light", "Light"),
    ("dark", "Dark"),
    ("pastel", "Pastel colourful"),
    ("pool", "Pool (blue)"),
    ("sunset", "Sunset (terracotta)"),
]


class ResUsers(models.Model):
    _inherit = "res.users"

    hms_theme = fields.Selection(THEMES, "Theme", default="sigiriya", required=True)

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ["hms_theme"]

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + ["hms_theme"]

    @api.model
    def hms_set_theme(self, theme):
        if theme not in dict(THEMES):
            theme = "sigiriya"
        self.env.user.sudo().hms_theme = theme
        return theme


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        info = super().session_info()
        if self.env.user and not self.env.user._is_public():
            info["hms_theme"] = self.env.user.hms_theme
            info["hms_themes"] = THEMES
        return info
