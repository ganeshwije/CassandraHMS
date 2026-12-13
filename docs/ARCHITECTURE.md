# Architecture and decisions

## Stack
- **Odoo 19 Community** (LGPL v3) as the framework, with our own `cassandra_*` add-ons.
  No Enterprise code and no Odoo.sh: Odoo.sh requires Enterprise.
- **Self-hosted** on our own cloud server (Docker: `odoo:19.0` + PostgreSQL 16). Server size
  and provider are not decided yet.
- Accounting: Community "Invoicing" plus the official Sri Lanka localisation (`l10n_lk`:
  chart, VAT, WHT, VAT001/WHT001 forms). Full accounting reports (P&L, balance sheet, aged
  balances, assets, budgets) will come from **OCA** modules (`account-financial-reporting`,
  `account-financial-tools`, `mis-builder`, `account-budgeting`) when their 19.0 versions are
  ready, or our own modules where they are not. Not in this first PR.

## Branding rule
The product is **Cassandra HMS** everywhere users look: browser title, icon, sign-in page,
navbar colours, e-mail footers, system bot name. Odoo is credited in one place: the
**About Cassandra HMS** dialog in the user menu (plus the stock version/copyright block at the
bottom of Settings, which the LGPL notice requires us to keep).

Hidden upstream commercial features (`cassandra_branding`):
- Paid modules never listed in Apps; the Apps menu is technical (debug) mode only; vendor
  app/theme store links removed.
- Settings entries marked "Enterprise" or using the upgrade toggle are hidden, as are the
  vendor documentation "?" links and the IAP credits block.
- User menu: vendor "Support" and "My Odoo.com account" removed.
- No vendor onboarding chat bot; the weekly "publisher warranty" call home is switched off.
- `list_db = False`: the stock database manager page is not exposed.
- Public sign-up is off (`b2b`): staff accounts are created by the hotel.

Where a hidden feature is needed, we build our own module.

## Business rules implemented in Phase 1 (first PR)
- 45 rooms, 4 buildings, 6 categories + Open Category (from the owner's requirements 1.2).
- Rates: SC 10% on net, VAT 18% on (net + SC). Gross entry backs both out
  (net = gross / 1.298).
- Currencies LKR/USD/EUR; a booking keeps its currency and records its exchange rate.
- Children: 0–5 free, 6–12 50% of an adult's share, older = adult; extra beds per night.
  All configurable in Setup → Hotel policies.
- TA bookings: rates loaded per night from approved contracts (exact category first, then
  Open Category), across period boundaries. Missing price = manual rate the FOM checks.
- OTA/FIT: voucher rate typed, rooms must be allocated at booking, auto DO NOT MOVE.
- Tour No unique among live bookings.
- Approval: Reservation Officer sends → FOM (stage 1) → Accountant (stage 2) → Confirmed.
  Booking made/amended by FOM or GM skips stage 1. Nobody approves a version they made;
  one person cannot give both approvals. Accountant can return for correction.
  Any change to booking details, nights, rates, children, rooms, currency, terms creates a
  new version and resets both approvals (history kept). Approvals can only change through
  the buttons (also enforced on the server API).
- `_check_can_check_in()` blocks check-in without both approvals (used by Phase 2 check-in).
- Housekeeping: only HK Supervisor/Manager change status; OOO/OOS/Under maintenance need a
  reason; every change is logged.

## Business rules added in the second Phase 1 PR
- Room rack (Reservations → Room rack): rooms down the side, nights across, free rooms per
  category at the top, unallocated bookings in a tray. Drag a booking to another room or an
  unallocated booking onto a room. Dates never change on the rack. Blocked (OOO, OOS, under
  maintenance) rooms, clashes and rooms too small for the occupancy are refused with a reason.
- Moving a DO NOT MOVE booking, or putting a booking in a different category than it was
  booked in, needs the FOM: a Reservation Officer's move becomes a request (RR-xxxxx) with a
  reason, and nothing changes until the FOM approves. The requester cannot approve it.
  A move by the FOM applies at once and is recorded as auto-approved.
- Room availability (Reservations → Room availability): per night, total rooms, out of
  order/service, booked with a room, booked without a room yet, available. Any range up to 366
  days, with previous/next period.
- Vouchers: original voucher, amended vouchers, rooming lists, other documents, each with a
  version label. Nothing is overwritten or deleted. An amended voucher needs a comment and
  resets both approvals. TA/OTA/FIT bookings cannot be sent for approval without a voucher
  unless "Send without a voucher" is ticked with a reason (who ticked it is recorded).
- FoC: per agent "1 free for every N paying" (default 15 → the 16th guest free), an optional
  cap per booking, applied per night as a room-revenue deduction (FoC allowance).
- Upgrades: room type and rate change from a night onwards with an optional extra per room per
  night. A Reservation Officer's upgrade is a request to the FOM; the FOM's applies at once.
  Applying it creates a new booking version (both approvals start again).
- Sales report (Reports → Sales report): one day, a month or a range. By department (rooms,
  each restaurant, bar, room service, minibar, laundry, spa, transport, other): gross,
  discounts/FoC, refunds/credit notes, net, service charge, VAT, total. Plus earned vs
  collected, payments by method (against bills, advances, refunds), by cashier/user, and every
  bill. Built only from posted bills and credit notes, never from reservations. PDF and Excel
  need "Print and export the sales report" (GM, FOM and Accountant have it); "See the sales
  report" alone shows the screen. It fills up once Phase 2 folios and POS post bills.

## Front desk (Phase 2, PR 3)
- Business date on the company (Hotel policies). Only the night audit moves it on; arrivals,
  departures, the rack's "today" and retention use it.
- Check-in: today's arrivals only, both approvals, all rooms allocated, every room Ready (vacant
  clean or inspected). A room that is not Ready is flagged "rush cleaning" for housekeeping.
  Pay-on-departure guests need a guarantee (deposit, card pre-auth, or FOM/GM override).
- Passport reader / pasted MRZ (ICAO TD3) fills the registration card; check digits, expiry before
  departure or within 6 months, nationality and surname mismatches are flagged.
- Passport copies: only the Receptionist/FOM/GM group can open them; captured, viewed and deleted
  are logged; deleted automatically N months after check-out (default 6, Hotel policies); the GM can
  delete early. The passport number stays on the card. Police report = foreign guests in house.
- Key cards (decided 13 Dec 2026): the hotel's RF locks are unbranded and cards are made in the
  "IEDL Management System V06.04" lock program (encoder on COM3, LockDB.mdb), which has no SDK or
  supplier support. Cassandra HMS does not drive the encoder. The desk makes the cards in the lock
  program and types or scans each card number at check-in (required for every room); each card is
  kept against room, guest and stay with who issued it and when. "Key cards" records an extra card or
  the cards for a new room after a move; "Lost card" cancels the room's active cards and records the
  replacement. A card number cannot be active twice. Room moves cancel the old room's cards; check-out
  cancels all.
- In-house changes (room moves, early departure) are logged but do not send the booking back for
  approval. In-house bookings cannot be cancelled.
- Check-out: rooms to vacant dirty, keys cancelled; leaving early takes the nights not stayed off.
  Billing checks (folio balance) are added by the folio module.
- Optional rule (GM): same-day allocation only into Ready rooms.

## Guest folio and billing (Phase 2, PR 5)
- Folio lines are LKR; room nights keep the booking-currency amount too. Lines are never edited or
  deleted: a void is a reversing line (FOM/GM, with a reason). Discounts are FOM/GM only.
- SC 10% on the net, VAT 18% on net + SC (exempt bookings: SC only), per line.
- Room nights (rooms, FoC deduction, children, extra beds) post per night: at check-out now, and at
  the night audit once that PR lands.
- Window A = guest, window B = agent/company on the city ledger. "Room charges to the agent" routes
  room nights, FoC, children and extra beds to B; any line can be moved by hand. Window B is invoiced
  in the booking currency at the booking's rate when it is all room charges.
- Payments are taken by the Front office cashier (Receptionists cannot), each is an accounting payment
  in Cash / Card terminal (card clearing 101400) / Bank. Foreign cash keeps the USD/EUR amount.
- Cashier shifts: open with a float (or automatically at the first payment), blind count at close, note
  needed above the tolerance (LKR 500, Hotel policies), checked by someone else (FOM/Accountant);
  difference posts to 662900 Cash over and short.
- Check-out (Settle and check out): posts the last nights, settles the window A balance (cash, card,
  bank, pre-auth capture or city ledger; refunds an overpayment), issues the invoice(s), reconciles
  deposits and payments, checks the agent's credit limit (GM can override), then checks out.
- Accounting records (invoices, payments, entries) are visible only to users with invoicing rights;
  the hotel Accountant gets them.

## Night audit (Phase 2, PR 6)
- Run from Hotel → Night audit by anyone with "Run the night audit" (FOM and GM). One run per business
  date; everything happens in one transaction. With "Night audit only once the day has started" on
  (default), the business date can never be moved past today's calendar date.
- Steps: post tonight's room nights for every in-house booking; mark tentative/confirmed bookings with
  arrival on or before the business date as No-show (the auditor ticks that they checked the list);
  list guests still in house after their departure date (no charge is posted past departure; the desk
  extends or checks them out); set occupied clean rooms to occupied dirty; delete passport copies past
  retention; warn about open cashier shifts; store the day figures; move the business date on.
- No-show: rooms are released, the booking stays on record (cannot be cancelled). With "Charge a no-show
  fee" on, a guaranteed booking (deposit or pre-auth) pays the first night's room charge on window A; a
  booking with an agent/company and no guest guarantee is charged on window B. The cashier settles it
  with the normal Settle dialog ("Settle no-show bill"), which invoices without checking anyone in.
- Day figures: rooms in hotel, out of order/service, occupied, occupancy on sellable rooms, ADR (room
  nights only, so no-show fees do not inflate it), RevPAR, revenue by department with SC and VAT,
  money received by method. Closed days are never edited or deleted.

## IRD e-invoicing (Phase 2, PR 6)
- Basis: IRD notice SEC/PN/VAT/2026-03 (4 May 2026): VAT invoice data goes to RAMIS from the
  business's own system in real time through a web API; pilot now, full integration expected by the
  end of 2026; failed API records can be uploaded by CSV/Excel or the e-Service; API records cannot be
  edited or deleted (corrections by credit/debit note). The API field specification is given to
  participants; it is not public, so the sender is provisional and the payload is plain JSON.
- Every posted customer invoice (Schedule 01) and credit note (Schedule 04) gets one record. Modes
  (Hotel policies): Off; Check only (default: validates and marks Accepted with a CHECKED reference);
  Send to RAMIS (queued, sent by a cron every 10 minutes or "Send queued now").
- Checks: hotel VAT number like 123456789-7000; Sri Lankan buyer VAT in that format; a Sri Lankan
  company needs a VAT number unless marked "Not VAT-registered"; a credit note must name the original.
- Outage or HTTP 5xx/408/429 → stays Queued and is retried; other refusals → Failed with the reason.
  Fix and resend changes only the buyer's VAT details. An invoice that is Accepted or Queued cannot be
  reset to draft. CSV export per schedule and period for the e-Service.

## Purchasing (Phase 2, PR 7)
- Built on the standard purchase and stock apps (suppliers, items, receipts, 3-way bill matching), shown
  under Hotel → Purchasing. Roles: Raise purchase requisitions, Storekeeper, Purchasing Officer, F&B Manager;
  the GM has all of them.
- Requisition: department = cost centre; estimate from the item cost. Requesters see only their own.
  Approval by value: F&B Manager up to "F&B Manager approval limit" (Hotel policies, LKR 50,000), GM above;
  nobody approves their own. The approver may change quantities, items and prices while reviewing; the
  remarks are required, the limit is re-checked on the amended value, and the history stores the lines as
  requested and as approved. Requester or GM can take it back (Edit) or cancel it while waiting or rejected.
- Purchase order from an approved requisition carries its cost centre on every line. Within "PO may exceed
  its requisition by" (10%) it is approved on confirm by that requisition; otherwise it waits for the F&B
  Manager (up to the limit) or the GM, never the person who sent it. Reject sends it back to draft with
  the reason. Receipts exist only for approved POs, and receiving checks it again.
- Approved PO: PDF snapshot kept as "<PO> original.pdf"; Print / PDF and Share on WhatsApp (wa.me with a
  link to the PO PDF; local 07x numbers become 947x) are logged in "Printed and shared".

## Stores (Phase 2, PR 10)
- Module `cassandra_stores`, under Hotel → Stores. One register (`hms.stock.document`) for goods issues
  (GIN), returns to stores (GRT), wastage and breakage (WST), stock write-offs (WO), purchase returns (PRT)
  and reversals (REV). A document that has left draft is never edited or deleted; the Financial Controller
  (or GM) reverses it, which posts a new REV document undoing the stock and the journal entry.
- Valuation: the company is set to perpetual valuation at average cost, with the main store account
  142100 on every item category, so supplier bills put stock value in 142100. Stores: Main (142100),
  Kitchen (142200), Bar (142300), Housekeeping (661000, expensed on issue). Departments say which store
  they keep stock in, or which expense account is charged when they have none (Maintenance 661500).
  Every stores document posts its own journal entry at the item's average cost, with the department's
  cost centre on expense lines. Do not use Odoo's periodic stock closing: these entries are the record.
- GIN: storekeeper only; refuses to issue more than the store holds. GRT: raised by the department against
  the GIN (only what is still returnable); nothing moves until the storekeeper inspects; only the accepted
  quantity goes back, and a rejected part needs an inspection note. A GIN with a standing return cannot be
  reversed until the return is reversed.
- WST: anyone with requisition rights reports; posts at once when at or under both wastage limits
  (LKR 5,000 and 10 units, Stores → Setup → Wastage limits, FC or GM); above, a department manager
  (F&B Manager, HK Manager, FC, GM) approves, never the reporter. Expense 661600 on the department's cost
  centre. WO: storekeeper requests, FC or GM approves (stock leaves, expense 661700 on the store's cost
  centre), storekeeper records the disposal method and a witness.
- PRT: against a done goods received note of a purchase order, using the standard return so the PO's
  received quantity drops. Bill not yet posted: no entry, the bill must match received less returned.
  Bill posted: a vendor credit note is posted at once and set against the bill if it is still open; if
  paid, it stays as an amount the supplier owes. The supplier's own credit note number and date are
  recorded on the PRT. Reversal re-receives the goods and reverses the credit note.
- Items and suppliers: delete is refused once used (stock, orders, requisitions, bills); archive instead.
- Stock on hand and All stock movements screens for the storekeeper and FC.

## Website booking (PR 11)
Module `cassandra_booking_api`, for the public website (served by Nginx, which proxies `/api/booking/` to
the HMS).

- `GET /api/booking/availability?arrival=YYYY-MM-DD&departure=YYYY-MM-DD&adults=2&children=1` returns
  `{"ok": true, "arrival", "departure", "nights", "room_types": [{"code", "name", "max_guests",
  "rooms_needed", "rooms_left", "meal_plan", "currency", "nightly_rate", "total", "includes"}]}`.
  Free rooms come from the same count as the Room availability screen (total less blocked, allocated and
  unallocated bookings) and must be free on every night. Rate = category rack rate + meal plan supplement
  (BB by default), grossed up by 10% SC and 18% VAT, in LKR. The site maps on `code`.
- `POST /api/booking/request` with JSON `{"room_type", "arrival", "departure", "adults", "children": [ages],
  "name", "email", "phone", "country": "DE", "airport_transfer": true, "notes"}` returns
  `{"ok": true, "reference": "R1004", "status": "received", "total", "currency"}`. It creates a draft
  FIT reservation (agent/company "Hotel website (direct)", rates typed gross, no voucher needed), which the
  front office allocates and sends through the normal FOM then Accountant approval. When it is confirmed the
  guest gets the "Website booking confirmed" e-mail once.
- Errors: `{"ok": false, "error": "<message for the guest>"}` with 400 (invalid), 413 (body over 10 kB),
  429 (rate limit: 60 availability searches a minute and 5 requests an hour per address, per server
  process; Nginx `limit_req` should sit in front too) or 500. A hidden `website_url` field is a honeypot.
  Card numbers in the name or notes are refused. Turn online booking off, or change the longest stay
  (30 nights), days ahead (366) and meal plan, in Hotel policies.
- Run the HMS with `proxy_mode = True` behind Nginx so the rate limit sees the visitor's address.

## Not yet (next PRs)
Room allocation per stay segment (category changing night by night), walk-in check-in,
assets, POS. Allotment release and group-block cut-off in the night audit come with allotments.
