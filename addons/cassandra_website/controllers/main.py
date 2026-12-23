import logging

from odoo import fields, http
from odoo.http import request

_logger = logging.getLogger(__name__)

# key in the image URL -> (model, field, width, "is it public?" field)
IMAGES = {
    "site": ("hms.web.site", "hero_image", 2048, None),
    "post": ("hms.web.post", "image", 1600, "is_published"),
    "photo": ("hms.web.photo", "image", 2048, "is_published"),
    "room": ("hms.web.room", "image", 1600, "is_published"),
}


def _img(key, record, field):
    if not record[field]:
        return None
    unique = fields.Datetime.to_string(record.write_date).replace(" ", "T").replace(":", "")
    return f"/api/site/image/{key}/{record.id}/{unique}.jpg"


def _iso(value):
    return fields.Datetime.to_string(value).replace(" ", "T") if value else None


class WebsiteContent(http.Controller):

    def _content(self):
        env = request.env
        company = env.company.sudo()
        site = env["hms.web.site"]._for_company(company)
        today = company._hms_today()
        banner = None
        if site.banner and (not site.banner_until or site.banner_until >= today):
            banner = {"text": site.banner, "link": site.banner_link or None}
        rooms = env["hms.web.room"].sudo().search([("is_published", "=", True),
                                                   ("category_id.on_sale", "=", True)])
        posts = env["hms.web.post"]._live(company)
        photos = env["hms.web.photo"].sudo().search([("company_id", "=", company.id), ("is_published", "=", True)])
        return {
            "ok": True,
            "site": {
                "headline": site.headline,
                "intro": site.intro or "",
                "hero_image": _img("site", site, "hero_image"),
                "banner": banner,
                "phone": site.phone or "",
                "whatsapp": site.whatsapp or "",
                "email": site.email or "",
                "address": site.address or "",
            },
            "rooms": [{
                "code": r.code,
                "name": r.name,
                "tag": r.tag or "",
                "text": r.description or "",
                "image": _img("room", r, "image"),
                "max_guests": r.category_id.max_pax,
                "from_rate": r._from_rate(company),
                "currency": company.currency_id.name,
                "includes": "breakfast, service charge and VAT",
            } for r in rooms],
            "posts": [{
                "id": p.id,
                "kind": p.kind,
                "title": p.name,
                "summary": p.summary,
                "body": p.body or "",
                "image": _img("post", p, "image"),
                "date": fields.Date.to_string(p.publish_date),
                "start": _iso(p.event_start),
                "end": _iso(p.event_end),
                "location": p.location or "",
                "link": p.link_url or None,
                "link_label": p.link_label or "",
                "pinned": p.is_pinned,
            } for p in posts],
            "gallery": [{"image": _img("photo", ph, "image"), "caption": ph.name} for ph in photos],
        }

    @http.route("/api/site/content", type="http", auth="public", methods=["GET"], csrf=False, save_session=False)
    def content(self, **_kw):
        try:
            payload, status = self._content(), 200
        except Exception:
            _logger.exception("Website content failed")
            payload, status = {"ok": False, "error": "The website content is not available right now."}, 500
        response = request.make_json_response(payload, status=status)
        response.headers["Cache-Control"] = "public, max-age=120" if status == 200 else "no-store"
        return response

    @http.route("/api/site/image/<string:key>/<int:rec_id>/<string:unique>.jpg", type="http", auth="public",
                methods=["GET"], csrf=False, save_session=False)
    def image(self, key, rec_id, unique, **_kw):
        if key not in IMAGES:
            raise request.not_found()
        model, field, width, public = IMAGES[key]
        record = request.env[model].sudo().browse(rec_id).exists()
        if not record or (public and not record[public]) or not record[field]:
            raise request.not_found()
        if key == "post" and record not in request.env["hms.web.post"]._live(record.company_id):
            raise request.not_found()
        stream = request.env["ir.binary"]._get_image_stream_from(record, field, width=width, height=width)
        return stream.get_response(max_age=31536000, immutable=True)
