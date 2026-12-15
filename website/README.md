# Cassandra Culture Resort public website

A static redesign of cassandraresorts.com. No build step: `public/` is served as is.

## What is here
- `public/index.html`: one-page site (rooms, dining and menu highlights, experiences, gallery, book direct, contact).
- `public/img/`: photos taken from the current site. They are screen-size copies; swap in the
  original full-size photos from the hotel before going live.
- `deploy/nginx-cassandra.conf`: Nginx config to serve this site and the HMS on one server.

## Booking flow
The "Book direct" form asks for dates, guests (with children's ages), room type and guest details.
On `cassandraresorts.com` (or `localhost`) it talks to Cassandra HMS through `/api/booking/`; anywhere
else, such as the design preview, it uses the sample rates on the page and sends nothing.

| Call | Purpose |
|---|---|
| `GET /api/booking/availability?arrival=&departure=&adults=&children=` | Free room categories with code, name, rooms left, rooms needed, BB nightly rate and total (LKR, incl. service charge and VAT) |
| `POST /api/booking/request` (JSON) | Creates a draft "Website" reservation for Front Office Manager then Accountant approval; returns a reference such as `R1004` |

The request body sends `children` as a list of ages, `country` as a two-letter ISO code, and the empty
honeypot field `website_url`. Errors come back as `{"ok":false,"error":"..."}` and the message is shown
to the guest. HMS category codes are mapped to photos in `meta` inside `index.html`
(DGV, DPV, DRV, SBD, JS, S). The HMS side is in the HMS repo's website booking PR; formats are in
`docs/ARCHITECTURE.md` under "Website booking". No card details are taken on the website.

## Content edited by staff
On the live domain the page also loads `GET /api/site/content` from the HMS **Website** app (PR #12):
headline, intro, front photo, notice banner, contact details, rooms (name, label, text, photo and the
gross from-price), gallery, and published news, events and offers. If the call fails, the page keeps the
built-in texts and photos. Staff need the "Website editor" access (General Managers have it).

## Hosting next to the HMS
One Linux VPS (Ubuntu 24.04, 4 GB RAM or more) runs Docker for Odoo + PostgreSQL and Nginx on the host:
1. Copy `public/` to `/var/www/cassandra-website`.
2. Set `proxy_mode = True` in the Odoo config, so the HMS sees real guest addresses for its rate limits.
3. Install `deploy/nginx-cassandra.conf` in `/etc/nginx/sites-enabled/` and run `certbot --nginx`.
4. Point DNS: `cassandraresorts.com` and `www` to the VPS; `hms.cassandraresorts.com` to the same VPS.
5. Keep the old host's email (MX records) unchanged when moving the website.
