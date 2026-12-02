# Expense Tracker

A Flask web app for recording personal expenses and managing monthly budgets, built as a graduation project.

## Features

- Account registration, login, and logout, with hashed passwords.
- Expenses and budgets scoped to the signed-in account.
- Overview with monthly and all-time totals, budget progress, and five recent expenses.
- Dedicated expense history with month/category filters and note search.
- Add, edit, and delete expenses with input validation and action messages.
- Monthly and category budgets with remaining balances and overspending indicators.
- Responsive desktop and phone layouts with a warm cream and terracotta theme.
- English, Japanese, Simplified Chinese, Korean, and Burmese interface choices, remembered in the browser.

Amounts are recorded in whole Japanese yen. Changing the interface language does not translate user-written notes or convert currencies.

## Stack

Python, Flask, SQLite, HTML, CSS, and JavaScript. No frontend build step is required.

## Run locally

Use Python 3.10 or newer. In the project directory:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export FLASK_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python app.py
```

Open http://127.0.0.1:5000/login in your browser.

`FLASK_SECRET_KEY` is required. The example sets it in the current terminal. Reuse a stable, private key for a persistent installation; changing the key invalidates existing login sessions. Local `.env` files are ignored by Git but are not automatically loaded by this app.

The database is created beside `app.py`. Initialization creates or updates the tables without deleting existing expenses. Legacy expenses without an assigned owner remain hidden until explicitly assigned to the correct account.

For phone testing, connect the phone and computer to the same Wi-Fi and open the computer's LAN address on port 5000. Keep the local server running.

## Tests

From the project directory with the virtual environment active:

```bash
python -m unittest discover -s tests -v
```

Optional JavaScript interaction checks require Node.js:

```bash
node tests/test_interactions.cjs
```

The Python tests use temporary databases, covering account isolation, budgets, navigation, form validation, and the five interface languages.

## Deployment

Set a private, stable `FLASK_SECRET_KEY` in the hosting environment. A WSGI server can start the app with:

```bash
gunicorn app:app
```

Use persistent storage for `expenses.db` and back up that database. Ephemeral hosting filesystems can lose local SQLite data on redeployment. The included Flask development server is for local use.

Do not commit databases, backup files, environment secrets, or the local virtual environment.

## Planned additions

- Spending charts and monthly comparisons.
- AI-assisted expense entry with review before saving.
