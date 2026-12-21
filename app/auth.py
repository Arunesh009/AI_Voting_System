import secrets

from flask import Blueprint, render_template, request, redirect, url_for, flash, session, abort
from flask_login import UserMixin, LoginManager, login_user, logout_user, login_required
from werkzeug.security import check_password_hash

from database import get_connection


auth_bp = Blueprint("auth", __name__, url_prefix="/admin")

login_manager = LoginManager()
login_manager.login_view = "auth.login"


class AdminUser(UserMixin):
    def __init__(self, admin_id, username, password_hash):
        self.id = admin_id
        self.username = username
        self.password_hash = password_hash


@login_manager.user_loader
def load_user(admin_id):
    connection = get_connection()

    admin = connection.execute(
        "SELECT * FROM admins WHERE id = ?",
        (admin_id,)
    ).fetchone()

    connection.close()

    if admin:
        return AdminUser(
            admin["id"],
            admin["username"],
            admin["password_hash"]
        )

    return None


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        saved_token = session.get("admin_login_csrf", "")
        if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
            abort(400, description="Invalid or expired login security token. Refresh the page.")

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        connection = get_connection()

        admin = connection.execute(
            "SELECT * FROM admins WHERE username = ?",
            (username,)
        ).fetchone()

        connection.close()

        if admin and check_password_hash(
            admin["password_hash"], password
        ):
            user = AdminUser(
                admin["id"],
                admin["username"],
                admin["password_hash"]
            )

            login_user(user)
            session.pop("admin_login_csrf", None)
            session.pop("admin_logout_csrf", None)
            session["admin_logout_csrf"] = secrets.token_urlsafe(32)
            return redirect(url_for("admin.dashboard"))

        flash("Invalid username or password.", "error")

    csrf_token = session.get("admin_login_csrf")
    if not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["admin_login_csrf"] = csrf_token

    return render_template("admin/login.html", csrf_token=csrf_token)


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_logout_csrf", "")

    if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
        abort(400, description="Invalid or expired logout security token.")

    session.pop("admin_logout_csrf", None)
    logout_user()
    return redirect(url_for("auth.login"))
