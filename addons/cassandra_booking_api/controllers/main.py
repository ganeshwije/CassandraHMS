import json
import logging
import threading
import time
from collections import defaultdict, deque

from odoo import http
from odoo.http import request

from ..models.booking import BookingError

_logger = logging.getLogger(__name__)

# (requests, seconds) allowed per visitor address. Kept in memory per server process: enough to stop a
# script hammering the form; Nginx limit_req in front of it is the second line.
LIMITS = {"availability": (60, 60), "request": (5, 3600)}
MAX_BODY = 10_000
_hits = defaultdict(deque)
_lock = threading.Lock()


def _allowed(kind, address):
    count, window = LIMITS[kind]
    now = time.monotonic()
    with _lock:
        hits = _hits[kind, address]
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= count:
            return False
        hits.append(now)
        return True


def _reply(payload, status=200):
    response = request.make_json_response(payload, status=status)
    response.headers["Cache-Control"] = "no-store"
    return response


class BookingApi(http.Controller):

    def _run(self, kind, func):
        address = request.httprequest.remote_addr or "?"
        if not _allowed(kind, address):
            return _reply({"ok": False, "error": "Too many requests. Please wait a little and try again."}, 429)
        try:
            return _reply({"ok": True, **func(request.env["hms.reservation"].sudo())})
        except BookingError as e:
            return _reply({"ok": False, "error": e.args[0]}, 400)
        except Exception:
            _logger.exception("Website booking %s failed", kind)
            return _reply({"ok": False, "error": "Something went wrong. Please e-mail the hotel."}, 500)

    @http.route("/api/booking/availability", type="http", auth="public", methods=["GET"], csrf=False, save_session=False)
    def availability(self, arrival=None, departure=None, adults=2, children=0, **_kw):
        return self._run("availability", lambda m: m.hms_web_availability(arrival, departure, adults, children))

    @http.route("/api/booking/request", type="http", auth="public", methods=["POST"], csrf=False, save_session=False)
    def booking_request(self, **_kw):
        raw = request.httprequest.get_data(cache=False)
        if len(raw) > MAX_BODY:
            return _reply({"ok": False, "error": "The request is too large."}, 413)
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            return _reply({"ok": False, "error": "Send the booking as JSON."}, 400)
        return self._run("request", lambda m: m.hms_web_create_request(data))
