import base64
from datetime import date

from odoo import Command
from odoo.exceptions import UserError

from odoo.tests import tagged

from .test_reservation import ReservationCase

PDF = base64.b64encode(b"%PDF-1.4 test")


@tagged("post_install", "-at_install")
class TestVouchersFocUpgrades(ReservationCase):
    def test_voucher_required_or_exception(self):
        res = self._ta_booking(document_ids=[], tour_no="WT-V1")
        with self.assertRaises(UserError):
            res.action_submit()
        res.no_voucher = True
        with self.assertRaises(UserError):
            res.action_submit()  # reason missing
        res.no_voucher_reason = "Agent e-mail only, voucher follows"
        self.assertEqual(res.no_voucher_user_id, self.rso)
        res.action_submit()
        self.assertEqual(res.state, "tentative")

    def test_amended_voucher_resets_approvals_and_history_is_kept(self):
        res = self._ta_booking(tour_no="WT-V2")
        res.action_submit()
        res.with_user(self.fom).action_approve_fom()
        res.with_user(self.acc).action_approve_acc()
        Doc = self.env["hms.reservation.document"].with_user(self.rso)
        with self.assertRaises(UserError):
            Doc.create({"reservation_id": res.id, "doc_type": "amended", "file": PDF, "filename": "v2.pdf"})
        Doc.create({"reservation_id": res.id, "doc_type": "rooming", "file": PDF, "filename": "rooming.xlsx"})
        self.assertEqual(res.state, "confirmed", "a rooming list is only recorded")
        Doc.create({"reservation_id": res.id, "doc_type": "amended", "file": PDF, "filename": "v2.pdf",
                    "comment": "Agent added one night"})
        self.assertEqual((res.state, res.fom_state, res.acc_state, res.version), ("tentative", "pending", "pending", 2))
        vouchers = res.document_ids.filtered(lambda d: d.doc_type in ("original", "amended")).sorted("id")
        self.assertEqual(vouchers.mapped("version_label"), ["Original", "Amendment 1"])
        self.assertTrue(vouchers[-1].is_current_voucher)
        with self.assertRaises(UserError):
            vouchers[0].with_user(self.rso).write({"comment": "x"})
        with self.assertRaises(UserError):
            vouchers[0].with_user(self.rso).unlink()

    def test_foc_sixteenth_guest(self):
        self.agent.write({"hms_foc_every": 15, "hms_foc_free": 1, "hms_foc_cap": 2})
        res = self._ta_booking(tour_no="WT-F1")
        res.line_ids.write({"rooms": 8})  # 16 adults a night in double rooms
        self.assertEqual(res.foc_guests, 1)
        # one adult's share = rate / 2; nights 18-19 at 95, 20-21 at 125
        self.assertAlmostEqual(res.amount_foc, -(95 / 2 * 2 + 125 / 2 * 2))
        self.assertAlmostEqual(res.amount_net, res.amount_rooms + res.amount_foc)

    def test_upgrade_needs_fom(self):
        res = self.env["hms.reservation"].with_user(self.rso).create({
            "source": "walkin", "guest_name": "Silva", "country_id": self.lk.id,
            "arrival_date": date(2026, 12, 24), "departure_date": date(2026, 12, 26), "rate_entry": "net",
            "line_ids": [Command.create({"date": date(2026, 12, 24 + i), "category_id": self.dgv.id,
                                         "meal_plan_id": self.bb.id}) for i in range(2)],
        })
        res.action_submit()
        out = res.with_user(self.rso).hms_request_upgrade(self.dpv, date(2026, 12, 25), 4000.0, "Anniversary")
        self.assertEqual(out["status"], "requested")
        self.assertEqual(res.line_ids.mapped("category_id"), self.dgv, "nothing changes before approval")
        req = res.change_request_ids
        with self.assertRaises(UserError):
            req.with_user(self.rso).action_approve()
        req.with_user(self.fom).action_approve()
        self.assertEqual(req.state, "approved")
        last = res.line_ids.sorted("date")[-1]
        self.assertEqual((last.category_id, last.rate), (self.dpv, 34000.0))
        self.assertEqual(res.line_ids.sorted("date")[0].category_id, self.dgv)
        self.assertEqual(res.version, 2)
        # the FOM upgrades directly
        out = res.with_user(self.fom).hms_request_upgrade(self.dpv, date(2026, 12, 24), 0.0, "Complimentary")
        self.assertEqual(out["status"], "done")
        self.assertTrue(res.change_request_ids.filtered("auto_approved"))

    def test_room_moves(self):
        Res = self.env["hms.reservation"].with_user(self.rso)
        r112, r114, r201 = (self.env.ref(f"cassandra_hotel.room_{n}") for n in (112, 114, 201))
        base = {"source": "ota", "partner_id": self.ota.id, "country_id": self.lk.id,
                "arrival_date": date(2026, 12, 24), "departure_date": date(2026, 12, 26),
                "no_voucher": True, "no_voucher_reason": "extranet",
                "line_ids": [Command.create({"date": date(2026, 12, 24 + i), "category_id": self.dpv.id,
                                             "meal_plan_id": self.bb.id, "rate_input": 12980.0}) for i in range(2)]}
        a = Res.create(dict(base, tour_no="BDC-A", guest_name="A", room_ids=[Command.link(r112.id)]))
        b = Res.create(dict(base, tour_no="BDC-B", guest_name="B"))
        self.assertTrue(a.do_not_move)
        # allocate b: 112 is taken, 114 is free
        with self.assertRaises(UserError):
            b.hms_assign_room(r112.id)
        self.assertEqual(b.hms_assign_room(r114.id)["status"], "done")
        # moving a DO NOT MOVE booking: the officer can only ask
        with self.assertRaises(UserError):
            a.hms_assign_room(r201.id, r112.id)  # no reason given
        out = a.hms_assign_room(r201.id, r112.id, "Guest wants garden view")
        self.assertEqual(out["status"], "requested")
        self.assertEqual(a.room_ids, r112)
        req = a.change_request_ids
        req.with_user(self.fom).action_approve()
        self.assertEqual(a.room_ids, r201)
        self.assertEqual(a.arrival_date, date(2026, 12, 24), "dates never change")
