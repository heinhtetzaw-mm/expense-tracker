import os
import secrets
import sqlite3
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from translations import LANGUAGES, MESSAGES

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]

BASE_DIR = Path(__file__).resolve().parent
DATABASE = BASE_DIR / "expenses.db"
EXPENSE_CATEGORIES = ("Food", "Transport", "Shopping", "Other")


def current_language():
    language = request.cookies.get("language", "en")
    return language if language in LANGUAGES else "en"


def translate(message, **values):
    text = MESSAGES[current_language()].get(message, message)
    return text.format(**values) if values else text


@app.context_processor
def language_context():
    if "language_csrf" not in session:
        session["language_csrf"] = secrets.token_urlsafe(32)
    language = current_language()
    return {
        "_": translate,
        "language": language,
        "html_language": "zh-Hans" if language == "zh" else language,
        "languages": LANGUAGES,
        "ui_translations": MESSAGES[language],
    }


@app.post("/language")
def set_language():
    token = session.get("language_csrf", "")
    if not token or not secrets.compare_digest(
        token.encode("utf-8"), request.form.get("csrf_token", "").encode("utf-8")
    ):
        abort(400, description=translate("The form expired. Reload the page and try again."))
    language = request.form.get("language", "")
    if language not in LANGUAGES:
        abort(400, description=translate("Unsupported language."))

    try:
        target = urlsplit(request.form.get("return_to", "/"))
    except ValueError:
        target = urlsplit("/")
    known_paths = {"/", "/expenses", "/budgets", "/add", "/login", "/register"}
    is_edit = target.path.startswith("/edit/") and target.path[6:].isdigit()
    if target.scheme or target.netloc or not (target.path in known_paths or is_edit):
        destination = url_for("home")
    else:
        destination = urlunsplit(("", "", target.path, target.query, ""))
    response = redirect(destination)
    response.set_cookie(
        "language", language, max_age=31536000,
        httponly=True, samesite="Lax", secure=request.is_secure,
    )
    return response


@app.errorhandler(400)
def bad_request(error):
    return render_template(
        "error.html", heading=translate("Check your request"),
        description=error.description,
    ), 400


@app.errorhandler(404)
def not_found(error):
    return render_template(
        "error.html", heading=translate("Page not found"),
        description=translate("This page or expense is unavailable."),
    ), 404


def validate_amount(raw_amount):
    try:
        amount = Decimal(raw_amount)
    except InvalidOperation:
        raise ValueError(translate('Enter a valid amount.'))

    if not amount.is_finite():
        raise ValueError(translate('Enter a valid amount.'))

    if amount <= 0 or amount != amount.to_integral_value():
        raise ValueError(translate('Amount must be a positive whole number.'))

    if amount > 999999999999:
        raise ValueError(translate('Amount is too large.'))

    return int(amount)


def validate_category_and_date(category, expense_date):
    if category not in EXPENSE_CATEGORIES:
        raise ValueError(translate('Select a valid category.'))

    try:
        parsed_date = date.fromisoformat(expense_date)
    except ValueError:
        raise ValueError(translate('Enter a valid date.'))

    if parsed_date.isoformat() != expense_date:
        raise ValueError(translate('Date must use YYYY-MM-DD format.'))

    return category, expense_date


def get_db_connection():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            amount REAL NOT NULL,
            category TEXT NOT NULL,
            date TEXT NOT NULL,
            note TEXT
        )
    """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL
        )
        """
    )

    # Existing records remain unassigned until their owner is chosen explicitly.
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(expenses)")}
    if "user_id" not in columns:
        conn.execute(
            "ALTER TABLE expenses "
            "ADD COLUMN user_id INTEGER REFERENCES users(id)"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_expenses_user_id ON expenses(user_id)"
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            month TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            amount INTEGER NOT NULL CHECK(amount > 0),
            UNIQUE(user_id, month, category)
        )
        """
    )

    conn.commit()
    conn.close()

def budget_snapshot(amount, spent):
    """Calculate a limit's balance without counting category limits as spending."""
    if amount is None:
        return {
            "amount": None, "spent": spent, "remaining": None,
            "percent": 0, "progress": 0, "status": "unset",
        }
    remaining = amount - spent
    percent = spent / amount * 100
    if remaining < 0:
        status = "over"
    elif remaining == 0:
        status = "reached"
    elif percent >= 80:
        status = "near"
    else:
        status = "within"
    return {
        "amount": amount, "spent": spent, "remaining": remaining,
        "percent": percent, "progress": min(percent, 100), "status": status,
    }


def load_budgets(conn, user_id, period):
    limits = {
        row["category"]: row["amount"]
        for row in conn.execute(
            "SELECT category, amount FROM budgets WHERE user_id = ? AND month = ?",
            (user_id, period),
        )
    }
    spending = {
        row["category"]: row["spent"]
        for row in conn.execute(
            "SELECT category, SUM(amount) AS spent FROM expenses "
            "WHERE user_id = ? AND date LIKE ? GROUP BY category",
            (user_id, period + "-%"),
        )
    }
    monthly = budget_snapshot(limits.get(""), sum(spending.values()))
    categories = [
        {"category": category, **budget_snapshot(limits.get(category), spending.get(category, 0))}
        for category in EXPENSE_CATEGORIES
    ]
    return limits, monthly, categories


@app.before_request
def require_login():
    if request.endpoint is None or request.endpoint in {"login", "register", "static", "set_language"}:
        return

    user_id = session.get("user_id")
    if user_id is not None:
        conn = get_db_connection()
        try:
            user = conn.execute(
                "SELECT id FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        finally:
            conn.close()
        if user is not None:
            return

    session.clear()
    return redirect("/login")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")

        if not 3 <= len(username) <= 30:
            flash(translate('Username must contain 3–30 characters.'), "error")
            return render_template("register.html", username=username)

        if not 8 <= len(password) <= 128:
            flash(translate('Password must contain 8–128 characters.'), "error")
            return render_template("register.html", username=username)

        if password != confirmation:
            flash(translate('Passwords do not match.'), "error")
            return render_template("register.html", username=username)

        password_hash = generate_password_hash(password)

        conn = get_db_connection()

        try:
            conn.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, password_hash),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            flash(translate('That username is already taken.'), "error")
            return render_template("register.html", username=username)
        finally:
            conn.close()

        flash(translate('Account created. Please log in.'), "added")
        return redirect("/login")

    return render_template("register.html", username="")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        conn = get_db_connection()
        try:
            user = conn.execute(
                "SELECT * FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        finally:
            conn.close()

        if user is None or not check_password_hash(
            user["password_hash"], password
        ):
            flash(translate('Incorrect username or password.'), "error")
            return render_template("login.html")

        session.clear()
        session["user_id"] = user["id"]

        return redirect("/")

    return render_template("login.html")

def expense_page_data(limit=None):
    """Load account-scoped spending data for overview and history pages."""
    selected_category = request.args.get("category", "")
    search = request.args.get("q", "").strip()
    if len(search) > 200:
        abort(400, description=translate('Search must contain no more than 200 characters.'))
    month_filter = request.args.get("month_filter", "all")

    selected_year = request.args.get("year")
    selected_month = request.args.get("month")

    now = datetime.now(ZoneInfo("Asia/Tokyo"))

    try:
        selected_year = int(selected_year) if selected_year else now.year
        selected_month = int(selected_month) if selected_month else now.month

        if not 1 <= selected_year <= 9999:
            raise ValueError

        if not 1 <= selected_month <= 12:
            raise ValueError

    except ValueError:
        abort(400, description=translate('Enter a valid year and month.'))

    month_prefix = f"{selected_year:04d}-{selected_month:02d}"

    if month_filter != "all":
        month_filter = month_prefix

    user_id = session["user_id"]
    conditions = ["user_id = ?"]
    parameters = [user_id]

    if selected_category:
        conditions.append("category = ?")
        parameters.append(selected_category)
    if month_filter != "all":
        conditions.append("date LIKE ?")
        parameters.append(month_prefix + "%")

    if search:
        conditions.append("note LIKE ? ESCAPE '\\'")
        literal_search = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        parameters.append("%" + literal_search + "%")

    where_clause = " AND ".join(conditions)
    conn = get_db_connection()
    try:
        query = f"SELECT * FROM expenses WHERE {where_clause} ORDER BY date DESC, id DESC"
        if limit is not None:
            query += " LIMIT ?"
            parameters.append(limit)
        expenses = conn.execute(query, parameters).fetchall()
        total_all = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total "
            "FROM expenses WHERE user_id = ?",
            (user_id,),
        ).fetchone()["total"]
        total_month = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total "
            "FROM expenses WHERE user_id = ? AND date LIKE ?",
            (user_id, month_prefix + "%"),
        ).fetchone()["total"]
        _, monthly_budget, _ = load_budgets(conn, user_id, month_prefix)
    finally:
        conn.close()

    prev_year = selected_year
    prev_month = selected_month - 1
    if prev_month == 0:
        prev_month = 12
        prev_year -= 1

    next_year = selected_year
    next_month = selected_month + 1
    if next_month == 13:
        next_month = 1
        next_year += 1

    return {
        "expenses": expenses,
        "selected_category": selected_category,
        "search": search,
        "total_all": total_all,
        "total_month": total_month,
        "selected_year": selected_year,
        "selected_month": selected_month,
        "prev_year": prev_year,
        "prev_month": prev_month,
        "next_year": next_year,
        "next_month": next_month,
        "month_filter": month_filter,
        "monthly_budget": monthly_budget,
    }


@app.get("/")
def home():
    return render_template("index.html", **expense_page_data(limit=5))


@app.get("/expenses")
def expenses():
    data = expense_page_data()
    data["return_context"] = {
        "return_year": data["selected_year"],
        "return_month": data["selected_month"],
        "return_category": data["selected_category"],
        "return_month_filter": data["month_filter"],
        "return_q": data["search"],
    }
    return render_template("expenses.html", **data)


def expense_return_context():
    return {
        "return_" + key: request.values["return_" + key]
        for key in ("year", "month", "category", "month_filter", "q")
        if request.values.get("return_" + key)
    }


def expense_return_url():
    # Build an internal URL from known filter names; never redirect to supplied URLs.
    filters = {
        key.removeprefix("return_"): value
        for key, value in expense_return_context().items()
    }
    return url_for("expenses", **filters)


@app.route("/budgets", methods=["GET", "POST"])
def budgets():
    source = request.form if request.method == "POST" else request.args
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    try:
        year = int(source.get("year", now.year))
        month = int(source.get("month", now.month))
        if not 1 <= year <= 9999 or not 1 <= month <= 12:
            raise ValueError
    except ValueError:
        abort(400, description=translate('Enter a valid year and month.'))
    period = f"{year:04d}-{month:02d}"
    fields = [("", "monthly"), *((category, category) for category in EXPENSE_CATEGORIES)]
    if "budget_csrf" not in session:
        session["budget_csrf"] = secrets.token_urlsafe(32)

    error = None
    entered = None
    if request.method == "POST":
        if not secrets.compare_digest(
            request.form.get("csrf_token", "").encode("utf-8"),
            session["budget_csrf"].encode("utf-8"),
        ):
            abort(400, description=translate('The form expired. Reload the page and try again.'))
        entered = {category: request.form.get(field, "").strip() for category, field in fields}
        validated = {}
        for category, _ in fields:
            raw = entered[category]
            try:
                validated[category] = validate_amount(raw) if raw else None
            except ValueError as exc:
                error = f"{translate(category or 'Monthly budget')}: {exc}"
                break

        if error is None:
            conn = get_db_connection()
            try:
                with conn:
                    for category, amount in validated.items():
                        if amount is None:
                            conn.execute(
                                "DELETE FROM budgets WHERE user_id = ? AND month = ? AND category = ?",
                                (session["user_id"], period, category),
                            )
                        else:
                            conn.execute(
                                "INSERT INTO budgets (user_id, month, category, amount) VALUES (?, ?, ?, ?) "
                                "ON CONFLICT(user_id, month, category) DO UPDATE SET amount = excluded.amount",
                                (session["user_id"], period, category, amount),
                            )
            finally:
                conn.close()
            flash(translate('Budgets saved.'), "edited")
            return redirect(f"/budgets?year={year}&month={month}")

    conn = get_db_connection()
    try:
        limits, monthly, categories = load_budgets(conn, session["user_id"], period)
    finally:
        conn.close()
    values = entered if entered is not None else {category: limits.get(category, "") for category, _ in fields}
    return render_template(
        "budgets.html", selected_year=year, selected_month=month, period=period,
        monthly_budget=monthly, category_budgets=categories, values=values, error=error,
    ), 400 if error else 200


@app.route("/add", methods=["GET", "POST"])
def add_expense():
    if request.method == "GET":
        return render_template(
            "add.html", categories=EXPENSE_CATEGORIES, values={},
            return_context=expense_return_context(), return_url=expense_return_url(),
        )
    try:
        amount = validate_amount(request.form.get("amount", ""))
        category, date = validate_category_and_date(
            request.form.get("category", ""),
            request.form.get("date", ""),
        )
    except ValueError as error:
        flash(str(error), "error")
        return render_template(
            "add.html", categories=EXPENSE_CATEGORIES, values=request.form,
            return_context=expense_return_context(), return_url=expense_return_url(),
        ), 400

    note = request.form.get("note", "").strip()

    conn = get_db_connection()
    conn.execute(
        "INSERT INTO expenses (amount, category, date, note, user_id) "
        "VALUES (?, ?, ?, ?, ?)",
        (amount, category, date, note, session["user_id"]),
    )
    conn.commit()
    conn.close()

    flash(translate('Expense added ✅'), "added")

    return redirect(expense_return_url())


@app.post("/delete/<int:expense_id>")
def delete_expense(expense_id):
    conn = get_db_connection()
    result = conn.execute(
        "DELETE FROM expenses WHERE id = ? AND user_id = ?",
        (expense_id, session["user_id"]),
    )
    conn.commit()
    conn.close()

    if result.rowcount == 0:
        abort(404)

    flash(translate('Expense deleted 🗑️'), "deleted")

    return redirect(expense_return_url())


@app.get("/edit/<int:expense_id>")
def edit_page(expense_id):
    conn = get_db_connection()
    expense = conn.execute(
        "SELECT * FROM expenses WHERE id = ? AND user_id = ?",
        (expense_id, session["user_id"]),
    ).fetchone()
    conn.close()

    if expense is None:
        abort(404)

    return render_template(
        "edit.html", expense=expense,
        return_context=expense_return_context(), return_url=expense_return_url(),
    )


@app.post("/edit/<int:expense_id>")
def edit_expense(expense_id):
    conn = get_db_connection()
    try:
        expense = conn.execute(
            "SELECT * FROM expenses WHERE id = ? AND user_id = ?",
            (expense_id, session["user_id"]),
        ).fetchone()
    finally:
        conn.close()
    if expense is None:
        abort(404)

    try:
        amount = validate_amount(request.form.get("amount", ""))
        category, date = validate_category_and_date(
            request.form.get("category", ""),
            request.form.get("date", ""),
        )
    except ValueError as error:
        flash(str(error), "error")
        entered = dict(request.form)
        entered["id"] = expense_id
        return render_template(
            "edit.html", expense=entered,
            return_context=expense_return_context(), return_url=expense_return_url(),
        ), 400

    note = request.form.get("note", "").strip()

    conn = get_db_connection()
    result = conn.execute(
        """
        UPDATE expenses
        SET amount = ?, category = ?, date = ?, note = ?
        WHERE id = ? AND user_id = ?
        """,
        (amount, category, date, note, expense_id, session["user_id"]),
    )
    conn.commit()
    conn.close()

    if result.rowcount == 0:
        abort(404)

    flash(translate('Expense updated ✏️'), "edited")

    return redirect(expense_return_url())

@app.post("/logout")
def logout():
    session.clear()
    return redirect("/login")

init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
