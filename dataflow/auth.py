"""Authentication: email/password (Flask-Login) and GitHub OAuth (Authlib)."""
import re

from flask import (Blueprint, flash, jsonify, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required, login_user, logout_user

from .extensions import db, oauth
from .models import User
from .seed import seed_demo_flow

auth_bp = Blueprint("auth", __name__)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def github_configured():
    from flask import current_app
    return bool(current_app.config.get("GITHUB_CLIENT_ID") and current_app.config.get("GITHUB_CLIENT_SECRET"))


def _wants_json():
    return request.is_json or request.path.startswith("/api/")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        if current_user.is_authenticated:
            return redirect(url_for("index"))
        return render_template("login.html", github_enabled=github_configured())

    data = request.get_json(silent=True) or request.form
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    user = User.query.filter_by(email=email).first()
    if user is None or not user.check_password(password):
        if _wants_json():
            return jsonify({"error": "Invalid email or password"}), 401
        flash("Invalid email or password", "error")
        return render_template("login.html", github_enabled=github_configured()), 401
    login_user(user, remember=True)
    if _wants_json():
        return jsonify({"user": user.to_dict()})
    return redirect(url_for("index"))


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        if current_user.is_authenticated:
            return redirect(url_for("index"))
        return render_template("register.html", github_enabled=github_configured())

    data = request.get_json(silent=True) or request.form
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    name = (data.get("name") or "").strip() or email.split("@")[0]

    error = None
    if not EMAIL_RE.match(email):
        error = "Please enter a valid email address"
    elif len(password) < 8:
        error = "Password must be at least 8 characters"
    elif User.query.filter_by(email=email).first():
        error = "An account with this email already exists"
    if error:
        if _wants_json():
            return jsonify({"error": error}), 400
        flash(error, "error")
        return render_template("register.html", github_enabled=github_configured()), 400

    user = User(email=email, name=name)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    login_user(user, remember=True)
    if _wants_json():
        return jsonify({"user": user.to_dict()}), 201
    return redirect(url_for("index"))


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    logout_user()
    if _wants_json() and request.method == "POST":
        return jsonify({"ok": True})
    return redirect(url_for("auth.login"))


@auth_bp.get("/api/auth/me")
@login_required
def me():
    return jsonify({"user": current_user.to_dict()})


# ---------------------------------------------------------------- GitHub OAuth
@auth_bp.get("/auth/github")
def github_login():
    if not github_configured():
        flash("GitHub sign-in is not configured. Set GITHUB_CLIENT_ID and "
              "GITHUB_CLIENT_SECRET in your .env (see README), or use email/password.", "error")
        return redirect(url_for("auth.login"))
    redirect_uri = url_for("auth.github_callback", _external=True)
    return oauth.github.authorize_redirect(redirect_uri)


@auth_bp.get("/auth/github/callback")
def github_callback():
    if not github_configured():
        return redirect(url_for("auth.login"))
    try:
        token = oauth.github.authorize_access_token()
        profile = oauth.github.get("user", token=token).json()
        email = profile.get("email")
        if not email:
            emails = oauth.github.get("user/emails", token=token).json()
            primary = next((e for e in emails if e.get("primary") and e.get("verified")), None)
            email = (primary or (emails[0] if emails else {})).get("email")
    except Exception:  # noqa: BLE001 - any OAuth failure returns to login
        flash("GitHub sign-in failed. Please try again.", "error")
        return redirect(url_for("auth.login"))

    github_id = str(profile.get("id"))
    user = User.query.filter_by(github_id=github_id).first()
    if user is None and email:
        user = User.query.filter_by(email=email.lower()).first()
        if user is not None:
            user.github_id = github_id
    if user is None:
        email = (email or f"{profile.get('login', github_id)}@users.noreply.github.com").lower()
        user = User(email=email, name=profile.get("name") or profile.get("login") or "",
                    github_id=github_id)
        db.session.add(user)
    db.session.commit()
    login_user(user, remember=True)
    return redirect(url_for("index"))
