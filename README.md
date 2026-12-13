# Cassandra HMS

Hotel management system for **Cassandra Culture Resort, Sigiriya** (Villa Cassandra (Pvt) Ltd).

Phase 1 covers reservations, the two-stage booking approval, travel-agent contract
rates, housekeeping room status, and the chart of accounts.
The clickable prototype and the design document are the functional spec.

Cassandra HMS is built as a set of add-on modules on the open-source **Odoo 19 Community**
framework (LGPL v3). See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Modules (`addons/`)

| Module | What it does |
|---|---|
| `cassandra_branding` | Cassandra HMS name, logo, colours, sign-in page and e-mail footers. Hides paid upstream features and vendor links. |
| `cassandra_hotel` | Buildings, the real 45-room list, room categories, meal plans, agents/companies, hotel roles and policies (SC, VAT, child policy). |
| `cassandra_agent_contract` | Seasonal travel-agent rates per agent, category (incl. Open Category), occupancy and meal plan. Maker-checker approval, no overlapping periods. |
| `cassandra_reservation` | Night-by-night reservations, voucher versions, FoC for agents, upgrade and room-move requests, automatic contract/rack rates, gross-to-net SC + VAT, children and extra beds, DO NOT MOVE, two-stage FOM → Accountant approval where any amendment resets both. |
| `cassandra_housekeeping` | Room status board. Only Housekeeping Supervisors/Managers change status, with reasons and full history. |
| `cassandra_rack` | Room rack with drag-and-drop room moves (DO NOT MOVE and category changes go to the FOM) and a room availability chart for any period up to a year. |
| `cassandra_frontdesk` | Arrivals, in house and departures for the business date; check-in only into Ready rooms with passport scan (MRZ), registration cards, passport copies with access log and automatic deletion, key card numbers from the hotel's lock program (extra and lost cards), room moves in house, check-out with early departure. |
| `cassandra_folio` | Guest folio: room nights, charges, discounts and voids (FOM/GM, by reversal), deposits, card pre-auth, refunds; split bill windows A (guest) / B (agent, city ledger, in the booking currency); cashier shifts with blind count and supervisor check; check-out issues the invoices and reconciles the payments. |
| `cassandra_night_audit` | End-of-day close (FOM, night auditor, GM): posts tonight's room charges, marks unarrived bookings as no-shows (rooms released, first night charged when guaranteed), lists late departures, sets occupied rooms dirty, runs the passport retention job, moves the business date on, and keeps a day report (occupancy, ADR, RevPAR, revenue by department, money received) with a PDF. |
| `cassandra_einvoice` | IRD e-invoicing (RAMIS VAT invoice data): every customer invoice (Schedule 01) and credit note (Schedule 04) is checked and recorded as Accepted, Queued or Failed; Fix and resend for buyer VAT numbers; queued records retried every 10 minutes; CSV file for manual upload; sent invoices are locked (corrections by credit note). |
| `cassandra_purchase` | Purchase requisitions per department (cost centre), approved by the F&B Manager up to the limit (LKR 50,000) or the GM, never by the requester; the approver can amend items with remarks, and the history keeps original and revised lines; the requester or GM edits or cancels while waiting or rejected. Purchase orders from approved requisitions are approved automatically within 10% of the estimate; others go to the F&B Manager or GM, can be rejected back for editing, and only approved POs can be printed, shared on WhatsApp or received. The approved PDF is kept unchanged and every print or share is logged. |
| `cassandra_stores` | Stores: goods issues to departments at average cost (kitchen, bar and housekeeping stores, maintenance expensed), returns to stores inspected by the storekeeper (only accepted quantity goes back), wastage and breakage posted at once within the limits (LKR 5,000 and 10 units) or approved by a department manager, stock write-offs approved by the Financial Controller or GM with a witnessed disposal, purchase returns against the goods received note with the credit set against the supplier bill, reversals by the Financial Controller (never edit or delete), stock on hand, all stock movements, and items and suppliers that can only be archived once used. |
| `cassandra_booking_api` | Online booking for the hotel website: `GET /api/booking/availability` (free room types with the direct BB rate including service charge and VAT) and `POST /api/booking/request` (creates a draft FIT reservation under "Hotel website (direct)" for the FOM and Accountant to approve; the guest is e-mailed when it is confirmed). Public JSON, validated, rate-limited, never takes card data. |
| `cassandra_themes` | Six colour themes (Sigiriya, Light, Dark, Pastel colourful, Pool, Sunset) with the Sigiriya art in the top bar. Each user picks one under user menu → Theme or My Preferences. |
| `cassandra_sales_report` | Sales report by department, payment method, cashier and bill, from posted bills only. PDF and Excel for permitted roles. |
| `cassandra_coa` | Official Sri Lanka chart of accounts plus the hotel accounts, a 10% service-charge tax (VAT 18% charged on top) and 14 cost centres. |

## Run it on your computer

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
docker compose up -d
# first time only: create the database with all Cassandra modules
docker compose run --rm hms odoo -d cassandra -i cassandra_stores,cassandra_night_audit,cassandra_einvoice,cassandra_sales_report,cassandra_themes --stop-after-init
docker compose restart hms
```

Open http://localhost:8069 and sign in as `admin` / `admin`. **Change the password straight away.**

## Run the tests

```bash
scripts/run-tests.sh            # all Cassandra modules
scripts/run-tests.sh cassandra_reservation
```

The same tests run on every pull request (GitHub Actions).

## Screenshots

| Sign-in | Reservation | Room status board |
|---|---|---|
| ![](docs/screenshots/login.jpg) | ![](docs/screenshots/reservation.jpg) | ![](docs/screenshots/room-status-board.jpg) |

![Themes](docs/screenshots/themes.jpg)

| Room rack | Room availability | Sales report |
|---|---|---|
| ![](docs/screenshots/room-rack.jpg) | ![](docs/screenshots/availability.jpg) | ![](docs/screenshots/sales-report.jpg) |

| Night audit | Day closed | IRD e-invoicing |
|---|---|---|
| ![](docs/screenshots/night-audit.jpg) | ![](docs/screenshots/night-audit-day.jpg) | ![](docs/screenshots/einvoice-fix.jpg) |

| Requisition review | Approved purchase order |
|---|---|
| ![](docs/screenshots/requisition-review.jpg) | ![](docs/screenshots/purchase-order.jpg) |

| Goods issue | Return inspected | Stock movements |
|---|---|---|
| ![](docs/screenshots/goods-issue.jpg) | ![](docs/screenshots/goods-return.jpg) | ![](docs/screenshots/stock-movements.jpg) |

## Licence

Cassandra HMS modules: LGPL v3. Built on Odoo Community (LGPL v3); upstream copyright
notices are kept and shown on the About page.
