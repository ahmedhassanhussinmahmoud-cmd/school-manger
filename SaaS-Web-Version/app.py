# -*- coding: utf-8 -*-
"""نظام إدارة المدرسة — نسخة الويب SaaS.

- يفتح على شاشة الدخول مباشرة: لا ترخيص ولا شبكة محلية.
- البيانات في Supabase، وكل استعلام محدود بمدرسة المستخدم وفرعه.
- لوحة المطوّر على /dev-admin بكلمة مرور رئيسية من ملف .env.

تشغيل التطوير:
    python app.py
تشغيل الإنتاج (Render):
    gunicorn app:app --bind 0.0.0.0:$PORT --workers 2
"""
from __future__ import annotations

import csv
import hmac
import io
import logging
import os
import secrets
import time

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

import db_service
from config import Config

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
logger = logging.getLogger("school.saas")

PUBLIC_ENDPOINTS = {"login", "healthz", "static"}

# من ينشئ ويعدّل: المشاهدة فقط لا تكتب
WRITE_ROLES = {"super_admin", "school_admin", "branch_manager", "accountant"}

# حد بسيط لمحاولات الدخول: 8 محاولات كل 10 دقائق لكل عنوان
_FAILED_LOGINS: dict[str, list[float]] = {}
_LOGIN_WINDOW = 600
_LOGIN_MAX = 8


def create_app() -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    app.json.ensure_ascii = False

    if not app.config["SECRET_KEY"]:
        raise RuntimeError("SECRET_KEY غير مضبوط. أضفه إلى متغيرات البيئة.")

    # ===== الفلاتر =====
    @app.template_filter("money")
    def money(value) -> str:
        try:
            number = float(value or 0)
        except (TypeError, ValueError):
            return "0"
        return f"{number:,.0f}"

    @app.template_filter("num")
    def num(value) -> str:
        try:
            return f"{int(value or 0):,}"
        except (TypeError, ValueError):
            return "0"

    @app.template_filter("initials")
    def initials(name: str | None) -> str:
        parts = [p for p in str(name or "").split() if p]
        return "".join(p[0] for p in parts[:2]) or "؟"

    # ===== الحالة العامة =====
    @app.before_request
    def load_context() -> None:
        g.user = session.get("user")
        g.demo = db_service.is_demo()

    @app.context_processor
    def inject_globals() -> dict:
        return {
            "app_name": app.config["APP_NAME"],
            "app_version": app.config["APP_VERSION"],
            "currency_symbol": app.config["CURRENCY_SYMBOL"],
            "demo_mode": db_service.is_demo(),
            "role_labels": db_service.ROLE_LABELS,
            "current_user": g.get("user"),
            "csrf_token": _csrf_token,
        }

    # ===== حراسة الدخول =====
    @app.before_request
    def require_login():
        if request.endpoint in PUBLIC_ENDPOINTS or request.endpoint is None:
            return None
        if not g.get("user"):
            return redirect(url_for("login", next=request.path))
        if request.method == "POST":
            expected = session.get("csrf_token", "")
            sent = request.form.get("_csrf_token", "")
            if not expected or not hmac.compare_digest(expected, sent):
                abort(400, description="انتهت صلاحية النموذج. حدّث الصفحة ثم أعد المحاولة.")
        return None

    # ===== الصفحات =====
    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "demo": db_service.is_demo()}

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.get("user"):
            return redirect(url_for("dashboard"))
        error = None
        username = ""
        if request.method == "POST":
            # رمز الجلسة مطلوب حتى في صفحة الدخول (منع CSRF)
            expected = session.get("csrf_token", "")
            sent = request.form.get("_csrf_token", "")
            if not expected or not hmac.compare_digest(expected, sent):
                return render_template("login.html", username="", error=None,
                                       page_title="تسجيل الدخول"), 400

            username = (request.form.get("username") or "").strip()
            password = request.form.get("password") or ""

            client = (request.headers.get("X-Forwarded-For") or request.remote_addr or "?").split(",")[0].strip()
            now = time.time()
            recent = [t for t in _FAILED_LOGINS.get(client, []) if now - t < _LOGIN_WINDOW]
            if len(recent) >= _LOGIN_MAX:
                _FAILED_LOGINS[client] = recent
                return render_template(
                    "login.html", username=username,
                    error="محاولات دخول كثيرة. انتظر عشر دقائق ثم أعد المحاولة.",
                    page_title="تسجيل الدخول",
                ), 429

            user, error = db_service.login(username, password)
            if not user:
                recent.append(now)
                _FAILED_LOGINS[client] = recent
            else:
                _FAILED_LOGINS.pop(client, None)
            if user:
                session.clear()
                session.permanent = True
                session["user"] = {
                    "id": user["id"],
                    "username": user["username"],
                    "full_name": user["full_name"],
                    "role": user["role"],
                    "school_id": user.get("school_id"),
                    "branch_id": user.get("branch_id"),
                }
                session["csrf_token"] = secrets.token_urlsafe(32)
                logger.info("دخول ناجح: %s (%s)", user["username"], user["role"])
                target = request.args.get("next")
                if not target or not target.startswith("/") or target.startswith("//"):
                    target = url_for("dashboard")
                return redirect(target)
        return render_template("login.html", username=username, error=error, page_title="تسجيل الدخول")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def dashboard():
        if not g.get("user"):
            return redirect(url_for("login"))
        data = db_service.dashboard(g.user)
        return render_template(
            "dashboard.html",
            page_title="لوحة التحكم",
            data=data,
            active="dashboard",
        )

    # ===== لوحة المطوّر =====
    def dev_unlocked() -> bool:
        user = g.get("user") or {}
        return bool(session.get("dev_admin")) or user.get("role") == "super_admin"

    @app.route("/dev-admin", methods=["GET", "POST"])
    def dev_admin():
        if not dev_unlocked():
            error = None
            if request.method == "POST":
                expected = app.config["DEV_ADMIN_MASTER_PASSWORD"]
                supplied = request.form.get("master_password") or ""
                if not expected:
                    error = "كلمة المرور الرئيسية غير مضبوطة على الخادم (DEV_ADMIN_MASTER_PASSWORD)."
                elif not hmac.compare_digest(expected, supplied):
                    error = "كلمة المرور الرئيسية غير صحيحة."
                    logger.warning("محاولة دخول فاشلة إلى لوحة المطوّر من %s", request.remote_addr)
                else:
                    session["dev_admin"] = True
                    return redirect(url_for("dev_admin"))
            return render_template("dev_gate.html", page_title="دخول المطوّر", error=error), (
                401 if error else 200
            )

        schools = db_service.dev_schools()
        return render_template(
            "dev_admin.html",
            page_title="لوحة المطوّر",
            schools=schools,
            branches=db_service.dev_branches(),
            users=db_service.dev_users(),
            active="dev",
        )

    @app.post("/dev-admin/lock")
    def dev_lock():
        session.pop("dev_admin", None)
        flash("تم قفل لوحة المطوّر.", "success")
        return redirect(url_for("dashboard"))

    @app.post("/dev-admin/schools/new")
    def dev_create_school():
        if not dev_unlocked():
            abort(403)
        try:
            school = db_service.create_school(
                request.form.get("name", ""),
                request.form.get("region", ""),
                request.form.get("slug", ""),
            )
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash(f"أُنشئت المدرسة «{school['name']}» بنجاح.", "success")
        return redirect(url_for("dev_admin") + "#schools")

    @app.post("/dev-admin/branches/new")
    def dev_create_branch():
        if not dev_unlocked():
            abort(403)
        try:
            branch = db_service.create_branch(
                request.form.get("school_id", ""),
                request.form.get("name", ""),
                request.form.get("city", ""),
                request.form.get("code", ""),
            )
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash(f"أُنشئ الفرع «{branch['name']}» بنجاح.", "success")
        return redirect(url_for("dev_admin") + "#branches")

    @app.post("/dev-admin/users/new")
    def dev_create_user():
        if not dev_unlocked():
            abort(403)
        try:
            user = db_service.create_user(
                request.form.get("username", ""),
                request.form.get("full_name", ""),
                request.form.get("email", ""),
                request.form.get("password", ""),
                request.form.get("role", "accountant"),
                request.form.get("school_id") or None,
                request.form.get("branch_id") or None,
            )
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash(f"أُنشئ المستخدم «{user['username']}» بدور {db_service.ROLE_LABELS.get(user['role'], user['role'])}.", "success")
        return redirect(url_for("dev_admin") + "#users")

    @app.post("/dev-admin/logo/<school_id>")
    def dev_upload_logo(school_id):
        if not dev_unlocked():
            abort(403)
        upload = request.files.get("logo")
        try:
            if upload is None or not upload.filename:
                raise db_service.ServiceError("اختر ملف الشعار أولًا.")
            db_service.set_logo(school_id, upload.read(), upload.filename)
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash("تم رفع الشعار وتثبيته. تعديله مقفل على مديري المدارس.", "success")
        return redirect(url_for("dev_admin") + "#schools")

    @app.post("/dev-admin/logo-lock/<school_id>")
    def dev_logo_lock(school_id):
        if not dev_unlocked():
            abort(403)
        locked = request.form.get("locked") == "1"
        db_service.toggle_logo_lock(school_id, locked)
        flash("تم تحديث قفل الشعار." if locked else "تم فتح تعديل الشعار.", "success")
        return redirect(url_for("dev_admin") + "#schools")

    # ===== الطلاب =====
    def can_write() -> bool:
        return bool(g.get("user")) and g.user.get("role") in WRITE_ROLES

    @app.get("/students")
    def students():
        page = request.args.get("page", 1, type=int)
        data = db_service.students_page(
            g.user,
            q=request.args.get("q", ""),
            branch_id=request.args.get("branch", ""),
            status=request.args.get("status", ""),
            page=page,
            per_page=15,
        )
        return render_template(
            "students.html",
            page_title="الطلاب",
            active="students",
            data=data,
            branches=db_service.branch_options(g.user),
            statuses=db_service.STUDENT_STATUS,
            can_edit=can_write(),
        )

    @app.route("/students/new", methods=["GET", "POST"])
    def student_new():
        if not can_write():
            abort(403)
        if request.method == "POST":
            try:
                db_service.student_save(g.user, request.form)
            except db_service.ServiceError as exc:
                flash(str(exc), "danger")
            else:
                flash("أُضيف الطالب بنجاح.", "success")
                return redirect(url_for("students"))
        return render_template(
            "student_form.html",
            page_title="إضافة طالب",
            active="students",
            student=None,
            form=request.form,
            branches=db_service.branch_options(g.user),
            statuses=db_service.STUDENT_STATUS,
        )

    @app.route("/students/<student_id>/edit", methods=["GET", "POST"])
    def student_edit(student_id):
        if not can_write():
            abort(403)
        try:
            student = db_service.student_get(g.user, student_id)
        except db_service.ServiceError as exc:
            abort(404, description=str(exc))
        if request.method == "POST":
            try:
                db_service.student_save(g.user, request.form, student_id=student_id)
            except db_service.ServiceError as exc:
                flash(str(exc), "danger")
            else:
                flash("حُفظت بيانات الطالب.", "success")
                return redirect(url_for("student_profile", student_id=student_id))
        return render_template(
            "student_form.html",
            page_title="تعديل طالب",
            active="students",
            student=student,
            form=request.form if request.method == "POST" else student,
            branches=db_service.branch_options(g.user),
            statuses=db_service.STUDENT_STATUS,
        )

    @app.get("/students/<student_id>")
    def student_profile(student_id):
        try:
            data = db_service.student_statement(g.user, student_id)
        except db_service.ServiceError as exc:
            abort(404, description=str(exc))
        return render_template(
            "student_profile.html",
            page_title="كشف حساب الطالب",
            active="students",
            data=data,
            can_edit=can_write(),
            methods=db_service.PAYMENT_METHODS,
            statuses=db_service.INSTALLMENT_STATUS,
        )

    @app.post("/students/<student_id>/delete")
    def student_delete(student_id):
        if not can_write():
            abort(403)
        try:
            db_service.student_delete(g.user, student_id)
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("student_profile", student_id=student_id))
        flash("حُذف الطالب وكل أقساطه.", "success")
        return redirect(url_for("students"))

    @app.post("/students/<student_id>/installments/new")
    def installment_new(student_id):
        if not can_write():
            abort(403)
        form = dict(request.form)
        form["student_id"] = student_id
        try:
            db_service.installment_create(g.user, form)
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash("أُضيف القسط.", "success")
        return redirect(url_for("student_profile", student_id=student_id))

    @app.post("/installments/<installment_id>/delete")
    def installment_delete(installment_id):
        if not can_write():
            abort(403)
        back = request.form.get("student_id") or url_for("students")
        try:
            db_service.installment_delete(g.user, installment_id)
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash("حُذف القسط.", "success")
        return redirect(back)

    @app.post("/students/<student_id>/payments/new")
    def payment_new(student_id):
        if not can_write():
            abort(403)
        try:
            payment = db_service.payment_create(g.user, request.form)
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash(f"سُجلت دفعة {payment['amount']:,.0f} — سند {payment['receipt_no']}.", "success")
        return redirect(url_for("student_profile", student_id=student_id))

    # ===== المدفوعات =====
    @app.get("/payments")
    def payments():
        data = db_service.payments_page(
            g.user,
            date_from=request.args.get("from", ""),
            date_to=request.args.get("to", ""),
            branch_id=request.args.get("branch", ""),
            page=request.args.get("page", 1, type=int),
        )
        return render_template(
            "payments.html",
            page_title="المدفوعات",
            active="payments",
            data=data,
            branches=db_service.branch_options(g.user),
            can_edit=can_write(),
        )

    @app.post("/payments/<payment_id>/cancel")
    def payment_cancel(payment_id):
        if not can_write():
            abort(403)
        try:
            db_service.payment_cancel(g.user, payment_id)
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash("أُلغيت الدفعة وأُعيد المتبقي إلى القسط.", "success")
        return redirect(url_for("payments"))

    @app.get("/payments/export.csv")
    def payments_export():
        rows = db_service.payments_export(
            g.user,
            date_from=request.args.get("from", ""),
            date_to=request.args.get("to", ""),
            branch_id=request.args.get("branch", ""),
        )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["رقم السند", "التاريخ", "الطالب", "رقم الطالب", "المبلغ", "الطريقة", "ملغاة"])
        for row in rows:
            writer.writerow([
                row.get("receipt_no", ""),
                row.get("payment_date", ""),
                row.get("student_name", ""),
                row.get("student_no", ""),
                row.get("amount", ""),
                row.get("method_label", ""),
                "نعم" if row.get("is_cancelled") else "لا",
            ])
        return _csv_response(buffer.getvalue(), "payments.csv")

    # ===== التقارير =====
    @app.get("/reports")
    def reports():
        data = db_service.reports(
            g.user,
            date_from=request.args.get("from", ""),
            date_to=request.args.get("to", ""),
        )
        return render_template(
            "reports.html", page_title="التقارير", active="reports", data=data
        )

    @app.get("/reports/export.csv")
    def reports_export():
        data = db_service.reports(
            g.user,
            date_from=request.args.get("from", ""),
            date_to=request.args.get("to", ""),
        )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["المدرسة", "الفرع", "الطلاب", "الرسوم", "المسدد", "المتأخر", "محصّل خلال الفترة"])
        for branch in data["branches"]:
            writer.writerow([
                branch.get("school_name", ""), branch.get("branch_name", ""),
                branch.get("total_students", 0), branch.get("total_fees", 0),
                branch.get("total_paid", 0), branch.get("outstanding", 0),
                branch.get("period_collected", 0),
            ])
        writer.writerow([])
        writer.writerow(["الإجمالي", "", data["totals"]["students"], data["totals"]["fees"],
                         data["totals"]["all_paid"], data["totals"]["outstanding"],
                         data["totals"]["period_collected"]])
        return _csv_response(buffer.getvalue(), "report.csv")

    # ===== إدارة المستخدمين =====
    @app.get("/users")
    def users():
        if g.user.get("role") not in ("super_admin", "school_admin"):
            abort(403)
        return render_template(
            "users.html",
            page_title="المستخدمون",
            active="users",
            users=db_service.users_manageable(g.user),
            branches=db_service.branch_options(g.user),
            schools=db_service.visible_schools(g.user),
            roles=db_service.ROLE_LABELS,
        )

    @app.post("/users/<user_id>/update")
    def user_update(user_id):
        try:
            db_service.user_update(g.user, user_id, request.form)
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash("حُدّثت بيانات المستخدم.", "success")
        return redirect(url_for("users"))

    @app.post("/users/<user_id>/toggle")
    def user_toggle(user_id):
        active = request.form.get("active") == "1"
        try:
            db_service.user_toggle(g.user, user_id, active)
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash("حُدّثت حالة الحساب.", "success")
        return redirect(url_for("users"))

    @app.post("/users/<user_id>/password")
    def user_password(user_id):
        try:
            db_service.user_reset_password(g.user, user_id, request.form.get("password", ""))
        except db_service.ServiceError as exc:
            flash(str(exc), "danger")
        else:
            flash("عُيّنت كلمة المرور الجديدة.", "success")
        return redirect(url_for("users"))

    # ===== تعديل مدرسة / فرع =====
    @app.route("/dev-admin/schools/<school_id>/edit", methods=["GET", "POST"])
    def dev_school_edit(school_id):
        if not dev_unlocked():
            abort(403)
        try:
            school = db_service.school_get(school_id)
        except db_service.ServiceError as exc:
            abort(404, description=str(exc))
        if request.method == "POST":
            try:
                db_service.school_update(school_id, request.form.get("name", ""), request.form.get("region", ""))
            except db_service.ServiceError as exc:
                flash(str(exc), "danger")
            else:
                flash("حُفظت بيانات المدرسة.", "success")
                return redirect(url_for("dev_admin") + "#schools")
        return render_template("dev_edit.html", page_title="تعديل مدرسة", active="dev",
                               kind="school", item=school)

    @app.route("/dev-admin/branches/<branch_id>/edit", methods=["GET", "POST"])
    def dev_branch_edit(branch_id):
        if not dev_unlocked():
            abort(403)
        try:
            branch = db_service.branch_get(branch_id)
        except db_service.ServiceError as exc:
            abort(404, description=str(exc))
        if request.method == "POST":
            try:
                db_service.branch_update(
                    branch_id, request.form.get("name", ""),
                    request.form.get("city", ""), request.form.get("code", ""),
                )
            except db_service.ServiceError as exc:
                flash(str(exc), "danger")
            else:
                flash("حُفظت بيانات الفرع.", "success")
                return redirect(url_for("dev_admin") + "#branches")
        return render_template("dev_edit.html", page_title="تعديل فرع", active="dev",
                               kind="branch", item=branch)

    # ===== الأخطاء =====
    @app.errorhandler(400)
    def handle_400(error):
        return render_template("error.html", code=400, title="طلب غير صالح",
                               message=getattr(error, "description", "تحقق من البيانات ثم أعد المحاولة.")), 400

    @app.errorhandler(403)
    def handle_403(error):
        return render_template("error.html", code=403, title="صلاحية غير كافية",
                               message="لا تملك صلاحية هذا الإجراء."), 403

    @app.errorhandler(404)
    def handle_404(error):
        return render_template("error.html", code=404, title="الصفحة غير موجودة",
                               message="الرابط الذي فتحته غير موجود."), 404

    @app.errorhandler(405)
    def handle_405(error):
        return render_template("error.html", code=405, title="طريقة غير مسموحة",
                               message="هذا الإجراء لا يقبل هذه الطريقة. ارجع للصفحة السابقة."), 405

    @app.errorhandler(500)
    def handle_500(error):
        logger.exception("خطأ داخلي في %s", request.path)
        return render_template("error.html", code=500, title="خطأ غير متوقع",
                               message="توقف النظام أثناء تنفيذ العملية. أعد المحاولة."), 500

    # ===== أول تشغيل: حساب مدير النظام =====
    with app.app_context():
        try:
            db_service.ensure_super_admin()
        except Exception:  # noqa: BLE001 - لا نُسقط التطبيق إن كانت القاعدة غير جاهزة
            app.logger.exception("تعذّر التأكد من حساب مدير النظام")

    app.logger.info("%s %s جاهز (وضع العرض: %s)", app.config["APP_NAME"],
                    app.config["APP_VERSION"], db_service.is_demo())
    return app


def _csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def _csv_response(text: str, filename: str) -> Response:
    """ملف CSV بترميز يفهمه Excel العربي (BOM)."""
    response = Response("\ufeff" + text, mimetype="text/csv; charset=utf-8")
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5055"))
    app.run(host="127.0.0.1", port=port, debug=False)
