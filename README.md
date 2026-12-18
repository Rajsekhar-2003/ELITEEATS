# ELITE EATS

A local Flask restaurant ordering app with separate customer, admin, and owner dashboards.

## Features

- Customer: browse menu, search/filter, cart, checkout, order tracking
- Admin: manage orders, update order status, add/edit/hide menu items
- Owner: sales/profit overview, 7-day sales chart, best sellers, expenses, admin access control
- Security: CSRF protection, login rate-limiting, password hashing, role-based access, safe redirects

## Setup

1. Create a virtual environment and install dependencies:

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

2. Create owner/admin accounts (optional but recommended):

```bash
python app.py create-users
```

3. Start the app:

```bash
python app.py
```

Open `http://127.0.0.1:5000`.

For production, run behind a proper WSGI server and set a stable secret:

```bash
export ELITE_EATS_SECRET="a-long-random-secret"
export ELITE_EATS_ENV="production"
```

## Project structure

- `app.py` — Flask routes, SQLite schema, business logic
- `templates/` — Jinja templates for all pages
- `static/css/style.css` — design system and styles
- `static/js/app.js` — cart behavior and UI interactions
- `database.db` — local SQLite database (created automatically)
- `requirements.txt` — Python dependencies

This project is intended for a trusted private Wi-Fi / local use.
