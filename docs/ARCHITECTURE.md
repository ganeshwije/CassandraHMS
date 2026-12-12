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

## Not yet (next PRs)
Availability/rack chart, room allocation per stay segment and drag-and-drop moves, voucher
versions, FoC (16th guest) on bookings, rate-change requests for upgrades, sales report,
check-in/out, folio, night audit, IRD e-invoicing, stores, POS.
