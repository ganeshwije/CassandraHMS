from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

SUMMARY_MAX = 300


class WebSite(models.Model):
    _name = "hms.web.site"
    _description = "Website front-page texts"
    _rec_name = "company_id"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company,
                                 ondelete="cascade")
    headline = fields.Char("Headline", required=True, default="Wake up facing Sigiriya Rock",
                           help="The large title on the first screen of the website.")
    intro = fields.Text("Introduction", help="One or two sentences under the headline.")
    hero_image = fields.Image("Front-page photo", max_width=2048, max_height=2048,
                              help="Wide landscape photo behind the headline.")
    banner = fields.Char("Notice banner", help="A short notice shown in a strip at the top of every page, "
                                               "for example a seasonal offer. Leave empty for none.")
    banner_link = fields.Char("Banner link", help="Optional web address the banner opens.")
    banner_until = fields.Date("Show the banner until", help="Leave empty to keep it until you clear it.")
    phone = fields.Char("Reservations phone")
    whatsapp = fields.Char("WhatsApp number")
    email = fields.Char("Reservations e-mail")
    address = fields.Char("Address")
    write_date_public = fields.Datetime(related="write_date", string="Last changed")

    _company_uniq = models.Constraint("unique(company_id)", "Each hotel has one set of front-page texts.")

    def _compute_display_name(self):
        for site in self:
            site.display_name = self.env._("Front page")

    @api.model
    def _for_company(self, company=None):
        company = company or self.env.company
        site = self.sudo().search([("company_id", "=", company.id)], limit=1)
        return site or self.sudo().create({"company_id": company.id})

    def action_open(self):
        site = self._for_company()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Front page"),
            "res_model": self._name,
            "res_id": site.id,
            "view_mode": "form",
            "target": "current",
        }


class WebPost(models.Model):
    _name = "hms.web.post"
    _description = "Website news, event or offer"
    _order = "is_pinned desc, publish_date desc, id desc"

    name = fields.Char("Title", required=True)
    kind = fields.Selection(string="Type", selection=[("news", "News"), ("event", "Event"), ("offer", "Special offer")],
                            required=True, default="news")
    summary = fields.Text("Short text", required=True,
                          help=f"Shown on the card, up to {SUMMARY_MAX} characters.")
    body = fields.Html("Full story", sanitize=True, sanitize_overridable=False,
                       help="Optional. Opens when a guest clicks Read more.")
    image = fields.Image("Photo", max_width=1600, max_height=1600)
    publish_date = fields.Date("Show from", required=True, default=fields.Date.context_today)
    unpublish_date = fields.Date("Show until",
                                 help="Leave empty to keep it on the site. Events also drop off by themselves "
                                      "once they are over.")
    event_start = fields.Datetime("Starts")
    event_end = fields.Datetime("Ends")
    location = fields.Char("Where", help="For example: Poolside, Main restaurant.")
    link_url = fields.Char("Button link", help="Optional web address, for example a booking or menu page.")
    link_label = fields.Char("Button text", default="Find out more")
    is_published = fields.Boolean("Published", default=False, copy=False)
    is_pinned = fields.Boolean("Pin to the top")
    status = fields.Selection([("draft", "Not published"), ("scheduled", "Scheduled"), ("live", "On the website"),
                               ("ended", "Ended")], compute="_compute_status")
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    active = fields.Boolean(default=True)

    @api.constrains("summary")
    def _check_summary(self):
        for post in self:
            if post.summary and len(post.summary) > SUMMARY_MAX:
                raise ValidationError(self.env._("Keep the short text to %s characters; put the rest in the "
                                                 "full story.", SUMMARY_MAX))

    @api.constrains("kind", "event_start", "event_end", "publish_date", "unpublish_date")
    def _check_dates(self):
        for post in self:
            if post.kind == "event" and not post.event_start:
                raise ValidationError(self.env._("An event needs a start date and time."))
            if post.event_start and post.event_end and post.event_end < post.event_start:
                raise ValidationError(self.env._("The event must end after it starts."))
            if post.unpublish_date and post.unpublish_date < post.publish_date:
                raise ValidationError(self.env._("'Show until' must be on or after 'Show from'."))

    def _ends_on(self):
        """Last day the post stays on the website, or None."""
        self.ensure_one()
        days = [d for d in (self.unpublish_date,) if d]
        if self.kind == "event" and self.event_start:
            days.append(fields.Date.to_date(self.event_end or self.event_start))
        return min(days) if days else None

    @api.depends("is_published", "publish_date", "unpublish_date", "event_start", "event_end", "kind")
    def _compute_status(self):
        for post in self:
            today = post.company_id._hms_today() if post.company_id else fields.Date.today()
            end = post._ends_on()
            if not post.is_published:
                post.status = "draft"
            elif end and end < today:
                post.status = "ended"
            elif post.publish_date and post.publish_date > today:
                post.status = "scheduled"
            else:
                post.status = "live"

    @api.model
    def _live(self, company):
        today = company._hms_today()
        posts = self.sudo().search([("company_id", "=", company.id), ("is_published", "=", True),
                                    ("publish_date", "<=", today)])
        return posts.filtered(lambda p: not p._ends_on() or p._ends_on() >= today)

    def action_publish(self):
        self.is_published = True

    def action_unpublish(self):
        self.is_published = False


class WebPhoto(models.Model):
    _name = "hms.web.photo"
    _description = "Website gallery photo"
    _order = "sequence, id"

    name = fields.Char("Caption", required=True)
    image = fields.Image("Photo", required=True, max_width=2048, max_height=2048)
    sequence = fields.Integer(default=10)
    is_published = fields.Boolean("On the website", default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)


class WebRoom(models.Model):
    _name = "hms.web.room"
    _description = "Room category as shown on the website"
    _order = "sequence, id"

    category_id = fields.Many2one("hms.room.category", "Room category", required=True, ondelete="cascade",
                                  domain=[("is_open_category", "=", False)])
    code = fields.Char(related="category_id.code")
    name = fields.Char("Name on the website", required=True)
    tag = fields.Char("Short label", help="A few words above the name, for example: Rock view, top floor.")
    description = fields.Text("Description")
    image = fields.Image("Photo", max_width=1600, max_height=1600)
    sequence = fields.Integer(default=10)
    is_published = fields.Boolean("On the website", default=True)

    currency_id = fields.Many2one(related="category_id.currency_id")
    rack_rate = fields.Monetary(
        "Room rate (BB, per room per night)", currency_field="currency_id",
        compute="_compute_rack_rate", inverse="_inverse_rack_rate",
        help="The HMS rack rate of this room category, before service charge and VAT. It is the same "
             "rate as under Hotel > Setup > Room categories: changing it here changes it there.")
    guest_price = fields.Monetary(
        "Price on the website", currency_field="currency_id", compute="_compute_guest_price",
        help="What guests see per night: the rate plus the breakfast supplement, service charge and VAT.")
    can_edit_rate = fields.Boolean(compute="_compute_can_edit_rate")
    rate_changed_by = fields.Many2one("res.users", "Rate last changed by", readonly=True)
    rate_changed_on = fields.Datetime("Rate last changed on", readonly=True)

    _category_uniq = models.Constraint("unique(category_id)", "Each room category is shown once.")

    @api.depends("category_id.rack_rate")
    def _compute_rack_rate(self):
        for room in self:
            room.rack_rate = room.category_id.rack_rate

    def _inverse_rack_rate(self):
        if not self.env.su and not self.env.user.has_group("cassandra_website.group_hms_web_rates"):
            raise AccessError(self.env._("Only users with 'Manage website room prices' can change room rates."))
        for room in self:
            if room.rack_rate < 0:
                raise ValidationError(self.env._("A room rate can't be negative."))
            if room.category_id.rack_rate != room.rack_rate:
                room.category_id.sudo().rack_rate = room.rack_rate
                room.sudo().write({"rate_changed_by": self.env.uid, "rate_changed_on": fields.Datetime.now()})

    @api.depends("rack_rate")
    def _compute_guest_price(self):
        company = self.env.company
        for room in self:
            room.guest_price = room._from_rate(company) or 0.0

    @api.depends_context("uid")
    def _compute_can_edit_rate(self):
        allowed = self.env.user.has_group("cassandra_website.group_hms_web_rates")
        for room in self:
            room.can_edit_rate = allowed

    @api.onchange("category_id")
    def _onchange_category(self):
        if self.category_id and not self.name:
            self.name = self.category_id.name

    def _from_rate(self, company):
        """Lowest direct nightly price for one room, as the booking routes quote it (gross, with breakfast)."""
        cat = self.category_id
        rate = self.rack_rate
        if not rate or not cat.on_sale or not cat.active:
            return None
        meal = company.hms_web_meal_plan_id
        factor = (1 + company.hms_service_charge / 100.0) * (1 + company.hms_vat / 100.0)
        return company.currency_id.round((rate + (meal.supplement or 0.0)) * factor)
