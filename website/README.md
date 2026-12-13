# Cassandra Culture Resort public website

A static redesign of cassandraresorts.com. No build step: `public/` is served as is.

## What is here
- `public/index.html`: one-page site (rooms, dining and menu highlights, experiences, gallery, book direct, contact).
- `public/img/`: photos taken from the current site. They are screen-size copies; swap in the
  original full-size photos from the hotel before going live.
- `deploy/nginx-cassandra.conf`: Nginx config to serve this site and the HMS on one server.

## Booking flow
The "Book direct" form asks for dates, guests, room type and guest details. In the preview nothing is
sent. In production the page will call two HMS endpoints through `/api/booking/`:

| Call | Purpose |
|---|---|
| `GET /api/booking/availability?arrival=YYYY-MM-DD&departure=YYYY-MM-DD&adults=2&children=0` | Free room types and the direct (FIT) rate per night |
| `POST /api/booking/request` (JSON) | Creates a draft direct reservation in Cassandra HMS, source "Website", for Front Office Manager then Accountant approval; returns a reference |

The HMS emails the guest when the reservation is confirmed. No card details are taken on the website.

## Hosting next to the HMS
One Linux VPS (Ubuntu 24.04, 4 GB RAM or more) runs Docker for Odoo + PostgreSQL and Nginx on the host:
1. Copy `public/` to `/var/www/cassandra-website`.
2. Install `deploy/nginx-cassandra.conf` in `/etc/nginx/sites-enabled/` and run `certbot --nginx`.
3. Point DNS: `cassandraresorts.com` and `www` to the VPS; `hms.cassandraresorts.com` to the same VPS.
4. Keep the old host's email (MX records) unchanged when moving the website.
