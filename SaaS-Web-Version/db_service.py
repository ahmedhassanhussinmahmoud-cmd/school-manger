# -*- coding: utf-8 -*-
"""طبقة الخدمة: كل قراءة وكتابة في قاعدة البيانات تمر من هنا.

القاعدة الذهبية: كل استعلام يُصفّى حسب مدرسة المستخدم وفرعه. لا يثق
التطبيق بأي معرّف يصل من النموذج قبل التأكد أنه داخل نطاق المستخدم.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from werkzeug.security import check_password_hash

import demo_data
import supabase_client

ROLES = ("super_admin", "school_admin", "branch_manager", "accountant", "viewer")
ROLE_LABELS = {
    "super_admin": "مدير النظام",
    "school_admin": "مدير مدرسة",
    "branch_manager": "مدير فرع",
    "accountant": "محاسب",
    "viewer": "مشاهدة فقط",
}

# نسخة قابلة للتعديل من بيانات العرض (لا تمس الملف الأصلي)
_demo = {
    "schools": copy.deepcopy(demo_data.SCHOOLS),
    "branches": copy.deepcopy(demo_data.BRANCHES),
    "stats": copy.deepcopy(demo_data.BRANCH_STATS),
    "users": copy.deepcopy(demo_data.USERS),
}


class ServiceError(RuntimeError):
    """خطأ يمكن عرضه للمستخدم برسالة عربية واضحة."""


def is_demo() -> bool:
    return not supabase_client.is_live()


def _db() -> Any:
    return supabase_client.service_client()


def _rows(response) -> list[dict]:
    return list(getattr(response, "data", None) or [])


# ---------------------------------------------------------------------------
# المصادقة
# ---------------------------------------------------------------------------
def login(username_or_email: str, password: str) -> tuple[dict | None, str | None]:
    """تسجيل الدخول باسم المستخدم أو البريد. يعيد (مستخدم، رسالة خطأ)."""
    value = (username_or_email or "").strip().lower()
    if not value or not password:
        return None, "يرجى إدخال اسم المستخدم وكلمة المرور."

    if is_demo():
        for user in _demo["users"]:
            if value not in (user["username"].lower(), user["email"].lower()):
                continue
            if not check_password_hash(user["password_hash"], password):
                return None, "كلمة المرور غير صحيحة."
            return {k: v for k, v in user.items() if k != "password_hash"}, None
        return None, "اسم المستخدم غير موجود."

    profile = None
    for column in ("username", "email"):
        # استعلام جديد لكل عمود: مُنشئ الاستعلام يتجمّع لو أُعيد استخدامه
        found = _rows(
            _db().table("school_users").select("*").eq(column, value).limit(1).execute()
        )
        if found:
            profile = found[0]
            break
    if profile is None:
        return None, "اسم المستخدم غير موجود."
    if not profile.get("is_active", True):
        return None, "الحساب موقوف. راجع مدير المدرسة."

    signed = supabase_client.sign_in(profile["email"], password)
    if signed is None:
        return None, "كلمة المرور غير صحيحة."

    # نقرأ الملف الشخصي مرة أخرى بعد الدخول بالقيمة المحدّثة
    fresh = _rows(_db().table("school_users").select("*").eq("id", signed["id"]).limit(1).execute())
    if not fresh:
        return None, "الحساب غير مربوط بمدرسة. راجع مدير النظام."
    return fresh[0], None


# ---------------------------------------------------------------------------
# نطاق الرؤية
# ---------------------------------------------------------------------------
def visible_schools(user: dict) -> list[dict]:
    """المدارس التي يحق للمستخدم رؤيتها."""
    if is_demo():
        schools = _demo["schools"]
        if user["role"] == "super_admin":
            return [s for s in schools if s["is_active"]]
        return [s for s in schools if s["id"] == user["school_id"]]

    query = _db().table("schools").select("*").eq("is_active", True).order("name")
    if user["role"] != "super_admin":
        query = query.eq("id", user["school_id"])
    return _rows(query.execute())


def visible_branch_rows(user: dict) -> list[dict]:
    """بطاقات الفروع مع الإحصاءات، داخل نطاق المستخدم فقط."""
    if is_demo():
        rows = []
        for branch in _demo["branches"]:
            if user["role"] != "super_admin" and branch["school_id"] != user["school_id"]:
                continue
            if user["role"] not in ("super_admin", "school_admin") and branch["id"] != user["branch_id"]:
                continue
            stats = _demo["stats"].get(branch["id"], {})
            rows.append({
                "branch_id": branch["id"],
                "school_id": branch["school_id"],
                "branch_name": branch["name"],
                "city": branch["city"],
                "code": branch["code"],
                "total_students": stats.get("students", 0),
                "total_fees": stats.get("fees", 0),
                "total_paid": stats.get("paid", 0),
                "outstanding": stats.get("outstanding", 0),
            })
        return rows

    query = _db().table("branch_dashboard").select("*").order("branch_name")
    if user["role"] != "super_admin":
        query = query.eq("school_id", user["school_id"])
        if user["role"] not in ("school_admin",):
            query = query.eq("branch_id", user["branch_id"])
    return _rows(query.execute())


# ---------------------------------------------------------------------------
# لوحة التحكم
# ---------------------------------------------------------------------------
def dashboard(user: dict) -> dict:
    """ملخص عام + بطاقات الفروع."""
    schools = {s["id"]: s for s in visible_schools(user)}
    branches = visible_branch_rows(user)

    total_students = sum(int(b["total_students"] or 0) for b in branches)
    total_fees = float(sum(float(b["total_fees"] or 0) for b in branches))
    total_paid = float(sum(float(b["total_paid"] or 0) for b in branches))
    total_outstanding = float(sum(float(b["outstanding"] or 0) for b in branches))
    collection_rate = (total_paid / total_fees * 100) if total_fees else 0.0

    for branch in branches:
        branch["school_name"] = schools.get(branch["school_id"], {}).get("name", "—")
        fees = float(branch["total_fees"] or 0)
        if not fees:
            branch["status_label"] = "لا بيانات"
        elif branch["total_paid"] / fees >= 0.85:
            branch["status_label"] = "تحصيل ممتاز"
        elif branch["total_paid"] / fees >= 0.6:
            branch["status_label"] = "متابعة مطلوبة"
        else:
            branch["status_label"] = "تحصيل ضعيف"

    return {
        "schools": schools,
        "branches": branches,
        "totals": {
            "schools": len(schools),
            "branches": len(branches),
            "students": total_students,
            "fees": total_fees,
            "paid": total_paid,
            "outstanding": total_outstanding,
            "collection_rate": collection_rate,
        },
    }


# ---------------------------------------------------------------------------
# لوحة المطوّر: المدارس
# ---------------------------------------------------------------------------
def dev_schools() -> list[dict]:
    """كل المدارس مع عدد الفروع (لوحة المطوّر)."""
    if is_demo():
        counts: dict[str, int] = {}
        for branch in _demo["branches"]:
            counts[branch["school_id"]] = counts.get(branch["school_id"], 0) + 1
        rows = []
        for school in _demo["schools"]:
            item = dict(school)
            item["branches_count"] = counts.get(school["id"], 0)
            rows.append(item)
        return rows

    schools = _rows(_db().table("schools").select("*").order("created_at", desc=True).execute())
    branches = _rows(_db().table("branches").select("school_id").execute())
    counts: dict[str, int] = {}
    for row in branches:
        counts[row["school_id"]] = counts.get(row["school_id"], 0) + 1
    for school in schools:
        school["branches_count"] = counts.get(school["id"], 0)
    return schools


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return base or "school"


def create_school(name: str, region: str, slug: str = "") -> dict:
    """إنشاء مدرسة جديدة. لا يمس أي مدرسة قائمة."""
    name = (name or "").strip()
    if len(name) < 3:
        raise ServiceError("اسم المدرسة قصير جدًا.")
    slug = (slug or "").strip() or _slugify(name)

    if is_demo():
        if any(s["slug"] == slug for s in _demo["schools"]):
            raise ServiceError("الرابط المختصر مستخدم لمدرسة أخرى.")
        school = {
            "id": f"demo-{len(_demo['schools']) + 1:04d}",
            "name": name,
            "slug": slug,
            "region": (region or "").strip(),
            "logo_url": "",
            "logo_locked": True,
            "is_active": True,
            "created_at": "2026-12-09",
        }
        _demo["schools"].append(school)
        return school

    existing = _rows(_db().table("schools").select("id").eq("slug", slug).limit(1).execute())
    if existing:
        raise ServiceError("الرابط المختصر مستخدم لمدرسة أخرى.")
    created = _rows(_db().table("schools").insert({
        "name": name,
        "slug": slug,
        "region": (region or "").strip() or None,
        "logo_locked": True,
    }).execute())
    if not created:
        raise ServiceError("تعذّر إنشاء المدرسة.")
    return created[0]


def set_logo(school_id: str, data: bytes, filename: str) -> str:
    """رفع شعار جديد وتثبيته (الشعار مقفل بعد الرفع)."""
    if not data:
        raise ServiceError("لم يُرفع أي ملف.")
    if len(data) > 4 * 1024 * 1024:
        raise ServiceError("حجم الشعار يجب أن يكون أقل من 4 ميجابايت.")
    if not filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".svg")):
        raise ServiceError("الصيغة المسموحة: PNG أو JPG أو WEBP أو SVG.")

    if is_demo():
        import base64

        encoded = base64.b64encode(data).decode("ascii")
        mime = "image/svg+xml" if filename.lower().endswith(".svg") else f"image/{filename.rsplit('.', 1)[-1].lower()}"
        url = f"data:{mime};base64,{encoded}"
        for school in _demo["schools"]:
            if school["id"] == school_id:
                school["logo_url"] = url
                school["logo_locked"] = True
                return url
        raise ServiceError("المدرسة غير موجودة.")

    url = supabase_client.upload_logo(school_id, data, filename)
    _db().table("schools").update({"logo_url": url, "logo_locked": True}).eq("id", school_id).execute()
    return url


def toggle_logo_lock(school_id: str, locked: bool) -> None:
    if is_demo():
        for school in _demo["schools"]:
            if school["id"] == school_id:
                school["logo_locked"] = locked
                return
        raise ServiceError("المدرسة غير موجودة.")
    _db().table("schools").update({"logo_locked": locked}).eq("id", school_id).execute()


# ---------------------------------------------------------------------------
# لوحة المطوّر: الفروع والمستخدمون
# ---------------------------------------------------------------------------
def dev_branches(school_id: str | None = None) -> list[dict]:
    if is_demo():
        rows = [dict(b) for b in _demo["branches"]]
    else:
        query = _db().table("branches").select("*").order("created_at", desc=True)
        if school_id:
            query = query.eq("school_id", school_id)
        rows = _rows(query.execute())
    if school_id:
        rows = [r for r in rows if r["school_id"] == school_id]
    return rows


def create_branch(school_id: str, name: str, city: str, code: str = "") -> dict:
    """إنشاء فرع جديد داخل مدرسة قائمة."""
    name = (name or "").strip()
    if not name:
        raise ServiceError("اسم الفرع مطلوب.")
    if not school_id:
        raise ServiceError("اختر المدرسة أولًا.")
    code = (code or "").strip().upper() or "BR"

    if is_demo():
        school_ids = {s["id"] for s in _demo["schools"]}
        if school_id not in school_ids:
            raise ServiceError("المدرسة غير موجودة.")
        branch = {
            "id": f"demo-branch-{len(_demo['branches']) + 1:04d}",
            "school_id": school_id,
            "name": name,
            "city": (city or "").strip(),
            "code": code,
            "is_active": True,
            "created_at": "2026-12-09",
        }
        _demo["branches"].append(branch)
        _demo["stats"][branch["id"]] = {"students": 0, "fees": 0, "paid": 0, "outstanding": 0}
        return branch

    created = _rows(_db().table("branches").insert({
        "school_id": school_id,
        "name": name,
        "city": (city or "").strip() or None,
        "code": code,
    }).execute())
    if not created:
        raise ServiceError("تعذّر إنشاء الفرع. تأكد أن الرمز غير مستخدم في المدرسة نفسها.")
    return created[0]


def dev_users() -> list[dict]:
    if is_demo():
        return [
            {k: v for k, v in user.items() if k != "password_hash"} for user in _demo["users"]
        ]
    return _rows(_db().table("school_users").select("*").order("created_at", desc=True).execute())


def create_user(
    username: str,
    full_name: str,
    email: str,
    password: str,
    role: str,
    school_id: str | None,
    branch_id: str | None,
) -> dict:
    """إنشاء مستخدم في Auth ثم ربطه بدور ومدرسة/فرع."""
    username = (username or "").strip().lower()
    email = (email or "").strip().lower()
    full_name = (full_name or "").strip()

    if not re.fullmatch(r"[a-z0-9_.-]{3,32}", username):
        raise ServiceError("اسم المستخدم: 3 إلى 32 حرفًا إنجليزيًا صغيرًا أو أرقامًا.")
    if not full_name:
        raise ServiceError("الاسم الكامل مطلوب.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ServiceError("البريد الإلكتروني غير صحيح.")
    if len(password) < 8:
        raise ServiceError("كلمة المرور يجب أن تكون 8 أحرف على الأقل.")
    if role not in ROLES:
        raise ServiceError("الدور غير معروف.")
    if role != "super_admin" and not school_id:
        raise ServiceError("اختر المدرسة لهذا المستخدم.")
    if role == "branch_manager" and not branch_id:
        raise ServiceError("مدير الفرع يحتاج فرعًا محددًا.")

    if is_demo():
        if any(u["username"] == username for u in _demo["users"]):
            raise ServiceError("اسم المستخدم مستخدم مسبقًا.")
        from werkzeug.security import generate_password_hash

        user = {
            "id": f"demo-user-{len(_demo['users']) + 1:04d}",
            "username": username,
            "email": email,
            "full_name": full_name,
            "role": role,
            "school_id": school_id if role != "super_admin" else None,
            "branch_id": branch_id if role == "branch_manager" else None,
            "is_active": True,
            "password_hash": generate_password_hash(password, method="pbkdf2:sha256:1000"),
        }
        _demo["users"].append(user)
        return {k: v for k, v in user.items() if k != "password_hash"}

    if _rows(_db().table("school_users").select("id").eq("username", username).limit(1).execute()):
        raise ServiceError("اسم المستخدم مستخدم مسبقًا.")

    branch = branch_id if role == "branch_manager" else None
    meta = {
        "role": role,
        "school_id": school_id if role != "super_admin" else None,
        "branch_id": branch,
    }
    user_id = supabase_client.create_auth_user(email, password, meta)
    created = _rows(_db().table("school_users").insert({
        "id": user_id,
        "username": username,
        "email": email,
        "full_name": full_name,
        "role": role,
        "school_id": meta["school_id"],
        "branch_id": branch,
    }).execute())
    if not created:
        raise ServiceError("أُنشئ حساب الدخول لكن تعذّر ربطه بالمدرسة.")
    return created[0]


def ensure_super_admin() -> None:
    """التأكد من وجود حساب Super Admin عند أول تشغيل.

    كلمة المرور تأتي من SUPER_ADMIN_PASSWORD. لا كلمة مرور مكتوبة في الكود.
    """
    if is_demo():
        return
    email = "admin@school-saas.local"
    if _rows(_db().table("school_users").select("id").eq("username", "admin").limit(1).execute()):
        return
    import os as _os

    password = _os.environ.get("SUPER_ADMIN_PASSWORD", "").strip()
    if not password:
        # لا نُنشئ حسابًا بكلمة مرور معروفة. أنشئه من لوحة المطوّر أو اضبط المُتغيّر.
        return
    try:
        user_id = supabase_client.create_auth_user(
            email, password, {"role": "super_admin"}
        )
    except Exception as exc:  # noqa: BLE001 - المستخدم قد يكون موجودًا في Auth
        raise ServiceError(f"تعذّر إنشاء حساب مدير النظام: {exc}") from exc
    _db().table("school_users").upsert({
        "id": user_id,
        "username": "admin",
        "email": email,
        "full_name": "مدير النظام",
        "role": "super_admin",
    }).execute()


# ===========================================================================
# الطلاب والأقساط والمدفوعات والتقارير
# ===========================================================================
STUDENT_STATUS = {
    "active": "نشط",
    "suspended": "موقوف",
    "withdrawn": "منسحب",
    "graduated": "متخرج",
}
INSTALLMENT_STATUS = {
    "unpaid": "غير مسدد",
    "partial": "مسدد جزئيًا",
    "paid": "مسدد",
    "exempt": "معفى",
    "cancelled": "ملغى",
}
PAYMENT_METHODS = {"cash": "نقدًا", "bank": "بنك / تحويل"}

_demo.setdefault("students", [])
_demo.setdefault("installments", [])
_demo.setdefault("payments", [])

_DEMO_NAMES = [
    ("محمد عادل حسن", "male"), ("سارة خالد علي", "female"),
    ("يوسف إبراهيم موسى", "male"), ("مريم صديق أحمد", "female"),
    ("عبدالله عمر بشير", "male"), ("هبة النور طه", "female"),
]


def _seed_demo_ledger() -> None:
    """حصص عرض بسيطة: 6 طلاب في كل فرع، بقسطين لكل طالب."""
    if _demo["students"] or not _demo["branches"]:
        return
    counter = 0
    for branch in _demo["branches"]:
        for index, (name, gender) in enumerate(_DEMO_NAMES):
            counter += 1
            student = {
                "id": f"demo-student-{counter:04d}",
                "school_id": branch["school_id"],
                "branch_id": branch["id"],
                "student_no": f"S-{counter:04d}",
                "full_name": name,
                "gender": gender,
                "class_name": f"الصف {(index % 6) + 1}",
                "section_name": "أ" if index % 2 == 0 else "ب",
                "guardian_name": f"ولي أمر {name.split()[0]}",
                "guardian_phone": f"09{10000000 + counter}",
                "status": "active",
                "enrollment_date": "2026-08-01",
            }
            _demo["students"].append(student)
            for title, amount, paid in (("القسط الأول", 6000, 6000), ("القسط الثاني", 4000, 0)):
                _demo["installments"].append({
                    "id": f"demo-inst-{len(_demo['installments']) + 1:05d}",
                    "school_id": branch["school_id"],
                    "branch_id": branch["id"],
                    "student_id": student["id"],
                    "title": title,
                    "due_date": "2026-09-01" if paid else "2026-12-01",
                    "amount": float(amount),
                    "paid_amount": float(paid),
                    "status": "paid" if paid >= amount else ("partial" if paid else "unpaid"),
                })


_seed_demo_ledger()


def _scope_branches(user: dict) -> list[dict]:
    """الفروع التي يحق للمستخدم العمل عليها."""
    if is_demo():
        rows = []
        for branch in _demo["branches"]:
            if user["role"] != "super_admin" and branch["school_id"] != user["school_id"]:
                continue
            if user["role"] not in ("super_admin", "school_admin") and branch["id"] != user["branch_id"]:
                continue
            rows.append(dict(branch))
        return rows

    query = _db().table("branches").select("id, school_id, name, code, city").order("name")
    if user["role"] != "super_admin":
        query = query.eq("school_id", user["school_id"])
        if user["role"] != "school_admin":
            query = query.eq("id", user["branch_id"])
    return _rows(query.execute())


def branch_options(user: dict) -> list[dict]:
    return _scope_branches(user)


def _require_branch(user: dict, branch_id: str) -> dict:
    for branch in _scope_branches(user):
        if branch["id"] == branch_id:
            return branch
    raise ServiceError("الفرع غير موجود أو خارج نطاقك.")


def _money(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _looks_like_id(value: Any) -> bool:
    """معرّف UUID قبل أي استعلام: يمنع خطأ قاعدة البيانات على رابط غير صحيح."""
    return bool(re.fullmatch(r"[0-9a-fA-F-]{36}", str(value or "")))


def _balance(fees: float, paid: float, status: str) -> float:
    if status == "cancelled":
        return 0.0
    return max(fees - paid, 0.0)


# ---------------------------------------------------------------------------
# الطلاب
# ---------------------------------------------------------------------------
def _demo_student_rows() -> list[dict]:
    totals: dict[str, dict] = {}
    for inst in _demo["installments"]:
        if inst["status"] == "cancelled":
            continue
        item = totals.setdefault(inst["student_id"], {"fees": 0.0, "paid": 0.0})
        item["fees"] += _money(inst["amount"])
        item["paid"] += _money(inst["paid_amount"])
    branches = {b["id"]: b for b in _demo["branches"]}
    rows = []
    for student in _demo["students"]:
        item = dict(student)
        agg = totals.get(student["id"], {"fees": 0.0, "paid": 0.0})
        item["fees"] = agg["fees"]
        item["paid"] = agg["paid"]
        item["outstanding"] = max(agg["fees"] - agg["paid"], 0.0)
        item["branch_name"] = branches.get(student["branch_id"], {}).get("name", "—")
        item["status_label"] = STUDENT_STATUS.get(student["status"], student["status"])
        rows.append(item)
    return rows


def students_page(user: dict, q: str = "", branch_id: str = "", status: str = "",
                  page: int = 1, per_page: int = 15) -> dict:
    """قائمة الطلاب داخل نطاق المستخدم، مع بحث وترقيم صفحات ورصيد لكل طالب."""
    q = (q or "").strip()
    page = max(int(page or 1), 1)

    if is_demo():
        rows = _demo_student_rows()
        if user["role"] != "super_admin":
            rows = [r for r in rows if r["school_id"] == user["school_id"]]
        if user["role"] not in ("super_admin", "school_admin"):
            rows = [r for r in rows if r["branch_id"] == user["branch_id"]]
        if branch_id:
            rows = [r for r in rows if r["branch_id"] == branch_id]
        if status:
            rows = [r for r in rows if r["status"] == status]
        if q:
            needle = q.lower()
            rows = [r for r in rows if needle in " ".join(
                str(r.get(k) or "") for k in ("full_name", "student_no", "guardian_name", "guardian_phone")
            ).lower()]
        total = len(rows)
        start = (page - 1) * per_page
        items = rows[start:start + per_page]
    else:
        query = _db().table("students").select("*", count="exact")
        if user["role"] != "super_admin":
            query = query.eq("school_id", user["school_id"])
            if user["role"] not in ("school_admin",):
                query = query.eq("branch_id", user["branch_id"])
        if branch_id:
            query = query.eq("branch_id", branch_id)
        if status:
            query = query.eq("status", status)
        if q:
            needle = q.replace(",", " ").replace("%", "")
            query = query.or_(
                f"full_name.ilike.%{needle}%,student_no.ilike.%{needle}%,"
                f"guardian_name.ilike.%{needle}%,guardian_phone.ilike.%{needle}%"
            )
        start = (page - 1) * per_page
        response = query.order("full_name").range(start, start + per_page - 1).execute()
        items = _rows(response)
        total = getattr(response, "count", None)
        if total is None:
            total = len(items)
        items = _attach_student_totals(user, items)

    pages = max((int(total) + per_page - 1) // per_page, 1)
    return {
        "rows": items,
        "total": int(total),
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "q": q,
        "branch_id": branch_id,
        "status": status,
    }


def _attach_student_totals(user: dict, items: list[dict]) -> list[dict]:
    if not items:
        return items
    ids = [item["id"] for item in items]
    installments = _rows(
        _db().table("installments").select("student_id, amount, paid_amount, status")
        .in_("student_id", ids).execute()
    )
    totals: dict[str, dict] = {}
    for row in installments:
        if row.get("status") == "cancelled":
            continue
        bucket = totals.setdefault(row["student_id"], {"fees": 0.0, "paid": 0.0})
        bucket["fees"] += _money(row.get("amount"))
        bucket["paid"] += _money(row.get("paid_amount"))
    names = {b["id"]: b["name"] for b in _scope_branches(user)}
    for item in items:
        agg = totals.get(item["id"], {"fees": 0.0, "paid": 0.0})
        item["fees"] = agg["fees"]
        item["paid"] = agg["paid"]
        item["outstanding"] = max(agg["fees"] - agg["paid"], 0.0)
        item["branch_name"] = names.get(item["branch_id"], "—")
        item["status_label"] = STUDENT_STATUS.get(item["status"], item["status"])
    return items


def student_get(user: dict, student_id: str) -> dict:
    if is_demo():
        for item in _demo_student_rows():
            if item["id"] == student_id:
                _require_branch(user, item["branch_id"])
                return item
        raise ServiceError("الطالب غير موجود.")
    if not _looks_like_id(student_id):
        raise ServiceError("الطالب غير موجود.")
    try:
        rows = _rows(
            _db().table("students").select("*").eq("id", student_id).limit(1).execute()
        )
    except Exception:  # noqa: BLE001 - معرّف غير صالح في القاعدة
        raise ServiceError("الطالب غير موجود.") from None
    if not rows:
        raise ServiceError("الطالب غير موجود.")
    _require_branch(user, rows[0]["branch_id"])
    return _attach_student_totals(user, rows)[0]


def student_save(user: dict, form: dict, student_id: str | None = None) -> dict:
    """إضافة طالب أو تعديل بياناته. كل الحقول تُفحص قبل الحفظ."""
    branch = _require_branch(user, (form.get("branch_id") or "").strip())
    full_name = (form.get("full_name") or "").strip()
    if len(full_name) < 3:
        raise ServiceError("اسم الطالب قصير جدًا.")

    status = (form.get("status") or "active").strip()
    if status not in STUDENT_STATUS:
        raise ServiceError("حالة الطالب غير معروفة.")
    gender = (form.get("gender") or "").strip() or None
    if gender and gender not in ("male", "female"):
        raise ServiceError("الجنس غير صحيح.")

    payload = {
        "school_id": branch["school_id"],
        "branch_id": branch["id"],
        "full_name": full_name,
        "gender": gender,
        "class_name": (form.get("class_name") or "").strip() or None,
        "section_name": (form.get("section_name") or "").strip() or None,
        "guardian_name": (form.get("guardian_name") or "").strip() or None,
        "guardian_phone": (form.get("guardian_phone") or "").strip() or None,
        "status": status,
    }
    enrollment = (form.get("enrollment_date") or "").strip()
    if enrollment:
        payload["enrollment_date"] = enrollment
    student_no = (form.get("student_no") or "").strip()

    if is_demo():
        if student_id:
            for item in _demo["students"]:
                if item["id"] == student_id:
                    item.update(payload)
                    if student_no:
                        item["student_no"] = student_no
                    return item
            raise ServiceError("الطالب غير موجود.")
        if not student_no:
            student_no = f"S-{len(_demo['students']) + 1:04d}"
        student = dict(payload)
        student.update({
            "id": f"demo-student-{len(_demo['students']) + 1:04d}",
            "student_no": student_no,
        })
        _demo["students"].append(student)
        return student

    if student_id:
        existing = _rows(_db().table("students").select("id, branch_id").eq("id", student_id).limit(1).execute())
        if not existing:
            raise ServiceError("الطالب غير موجود.")
        _require_branch(user, existing[0]["branch_id"])
        if student_no:
            payload["student_no"] = student_no
        updated = _rows(_db().table("students").update(payload).eq("id", student_id).execute())
        if not updated:
            raise ServiceError("تعذّر حفظ التعديل. تأكد أن رقم الطالب غير مستخدم.")
        return updated[0]

    if student_no:
        payload["student_no"] = student_no
    else:
        import uuid

        payload["student_no"] = f"S-{uuid.uuid4().hex[:6].upper()}"
    try:
        created = _rows(_db().table("students").insert(payload).execute())
    except Exception as exc:  # noqa: BLE001 - قيد التكرار يظهر كخطأ قاعدة بيانات
        raise ServiceError("تعذّر إضافة الطالب. تأكد أن رقم الطالب غير مستخدم في المدرسة.") from exc
    if not created:
        raise ServiceError("تعذّر إضافة الطالب.")
    return created[0]


def student_delete(user: dict, student_id: str) -> None:
    if is_demo():
        target = next((s for s in _demo["students"] if s["id"] == student_id), None)
        if not target:
            raise ServiceError("الطالب غير موجود.")
        _require_branch(user, target["branch_id"])
        _demo["students"].remove(target)
        _demo["installments"] = [i for i in _demo["installments"] if i["student_id"] != student_id]
        return
    student_get(user, student_id)
    _db().table("students").delete().eq("id", student_id).execute()


# ---------------------------------------------------------------------------
# الأقساط
# ---------------------------------------------------------------------------
def installments_for(user: dict, student_id: str) -> list[dict]:
    student_get(user, student_id)
    if is_demo():
        rows = [dict(i) for i in _demo["installments"] if i["student_id"] == student_id]
    else:
        rows = _rows(
            _db().table("installments").select("*")
            .eq("student_id", student_id).order("due_date").execute()
        )
    for row in rows:
        row["remaining"] = max(_money(row["amount"]) - _money(row["paid_amount"]), 0.0)
        row["status_label"] = INSTALLMENT_STATUS.get(row["status"], row["status"])
    return rows


def installment_create(user: dict, form: dict) -> dict:
    student = student_get(user, (form.get("student_id") or "").strip())
    title = (form.get("title") or "").strip() or "قسط"
    due_date = (form.get("due_date") or "").strip()
    if not due_date:
        raise ServiceError("تاريخ الاستحقاق مطلوب.")
    try:
        amount = float(form.get("amount") or 0)
    except (TypeError, ValueError):
        raise ServiceError("المبلغ غير صحيح.") from None
    if amount <= 0:
        raise ServiceError("المبلغ يجب أن يكون أكبر من صفر.")

    payload = {
        "school_id": student["school_id"],
        "branch_id": student["branch_id"],
        "student_id": student["id"],
        "title": title,
        "due_date": due_date,
        "amount": amount,
        "paid_amount": 0,
        "status": "unpaid",
    }

    if is_demo():
        row = dict(payload)
        row["id"] = f"demo-inst-{len(_demo['installments']) + 1:05d}"
        _demo["installments"].append(row)
        return row

    created = _rows(_db().table("installments").insert(payload).execute())
    if not created:
        raise ServiceError("تعذّر إضافة القسط.")
    return created[0]


def installment_delete(user: dict, installment_id: str) -> None:
    if is_demo():
        row = next((i for i in _demo["installments"] if i["id"] == installment_id), None)
        if not row:
            raise ServiceError("القسط غير موجود.")
        _require_branch(user, row["branch_id"])
        _demo["installments"].remove(row)
        return

    if not _looks_like_id(installment_id):
        raise ServiceError("القسط غير موجود.")
    try:
        rows = _rows(_db().table("installments").select("id, branch_id, paid_amount")
                     .eq("id", installment_id).limit(1).execute())
    except Exception:  # noqa: BLE001
        raise ServiceError("القسط غير موجود.") from None
    if not rows:
        raise ServiceError("القسط غير موجود.")
    _require_branch(user, rows[0]["branch_id"])
    if _money(rows[0].get("paid_amount")) > 0:
        raise ServiceError("لا تحذف قسطًا عليه مدفوعات. ألغِ العكس أولًا.")
    _db().table("installments").delete().eq("id", installment_id).execute()


# ---------------------------------------------------------------------------
# المدفوعات
# ---------------------------------------------------------------------------
def _receipt_no() -> str:
    import secrets as _secrets
    from datetime import datetime as _dt

    return f"R-{_dt.now():%y%m%d}-{_secrets.randbelow(9000) + 1000}"


def payment_create(user: dict, form: dict) -> dict:
    """تسجيل دفعة على قسط: تُنقص المتبقي وتحدّث حالة القسط."""
    installment_id = (form.get("installment_id") or "").strip()
    try:
        amount = float(form.get("amount") or 0)
    except (TypeError, ValueError):
        raise ServiceError("المبلغ غير صحيح.") from None
    if amount <= 0:
        raise ServiceError("المبلغ يجب أن يكون أكبر من صفر.")
    method = (form.get("method") or "cash").strip()
    if method not in PAYMENT_METHODS:
        raise ServiceError("طريقة الدفع غير معروفة.")
    pay_date = (form.get("payment_date") or "").strip()

    if is_demo():
        row = next((i for i in _demo["installments"] if i["id"] == installment_id), None)
        if not row:
            raise ServiceError("القسط غير موجود.")
        _require_branch(user, row["branch_id"])
        remaining = _money(row["amount"]) - _money(row["paid_amount"])
        if amount > remaining + 0.01:
            raise ServiceError(f"المبلغ أكبر من المتبقي ({remaining:,.0f}).")
        row["paid_amount"] = _money(row["paid_amount"]) + amount
        row["status"] = "paid" if _money(row["paid_amount"]) >= _money(row["amount"]) else "partial"
        payment = {
            "id": f"demo-pay-{len(_demo['payments']) + 1:05d}",
            "school_id": row["school_id"],
            "branch_id": row["branch_id"],
            "student_id": row["student_id"],
            "installment_id": row["id"],
            "receipt_no": _receipt_no(),
            "amount": amount,
            "method": method,
            "payment_date": pay_date or "2026-12-09",
            "is_cancelled": False,
        }
        _demo["payments"].append(payment)
        payment["installment_title"] = row["title"]
        return payment

    if not _looks_like_id(installment_id):
        raise ServiceError("القسط غير موجود.")
    try:
        rows = _rows(_db().table("installments").select("*").eq("id", installment_id).limit(1).execute())
    except Exception:  # noqa: BLE001
        raise ServiceError("القسط غير موجود.") from None
    if not rows:
        raise ServiceError("القسط غير موجود.")
    installment = rows[0]
    _require_branch(user, installment["branch_id"])
    if installment["status"] in ("cancelled", "exempt"):
        raise ServiceError("لا يمكن الدفع على قسط ملغى أو معفى.")
    remaining = _money(installment["amount"]) - _money(installment["paid_amount"])
    if amount > remaining + 0.01:
        raise ServiceError(f"المبلغ أكبر من المتبقي ({remaining:,.0f}).")

    payment_payload = {
        "school_id": installment["school_id"],
        "branch_id": installment["branch_id"],
        "student_id": installment["student_id"],
        "installment_id": installment_id,
        "receipt_no": _receipt_no(),
        "amount": amount,
        "method": method,
        "payment_date": pay_date or None,
        "created_by": (user or {}).get("id"),
    }
    if not payment_payload["payment_date"]:
        payment_payload.pop("payment_date")

    created = _rows(_db().table("payments").insert(payment_payload).execute())
    if not created:
        raise ServiceError("تعذّر تسجيل الدفعة.")
    new_paid = _money(installment["paid_amount"]) + amount
    new_status = "paid" if new_paid >= _money(installment["amount"]) else "partial"
    try:
        _db().table("installments").update({
            "paid_amount": new_paid,
            "status": new_status,
        }).eq("id", installment_id).execute()
    except Exception as exc:  # noqa: BLE001 - لا نترك دفعة بلا أثر
        _db().table("payments").delete().eq("id", created[0]["id"]).execute()
        raise ServiceError("تعذّر تحديث القسط. لم تُسجل الدفعة.") from exc
    created[0]["installment_title"] = installment["title"]
    return created[0]


def payment_cancel(user: dict, payment_id: str) -> None:
    """إلغاء دفعة: تُحذف من المجاميع ويُعاد المتبقي إلى القسط."""
    if is_demo():
        row = next((p for p in _demo["payments"] if p["id"] == payment_id), None)
        if not row or row.get("is_cancelled"):
            raise ServiceError("الدفعة غير موجودة.")
        _require_branch(user, row["branch_id"])
        row["is_cancelled"] = True
        for inst in _demo["installments"]:
            if inst["id"] == row.get("installment_id"):
                inst["paid_amount"] = max(_money(inst["paid_amount"]) - _money(row["amount"]), 0.0)
                inst["status"] = "paid" if _money(inst["paid_amount"]) >= _money(inst["amount"]) else (
                    "partial" if _money(inst["paid_amount"]) else "unpaid")
        return

    if not _looks_like_id(payment_id):
        raise ServiceError("الدفعة غير موجودة.")
    try:
        rows = _rows(_db().table("payments").select("*").eq("id", payment_id).limit(1).execute())
    except Exception:  # noqa: BLE001
        raise ServiceError("الدفعة غير موجودة.") from None
    if not rows:
        raise ServiceError("الدفعة غير موجودة.")
    payment = rows[0]
    _require_branch(user, payment["branch_id"])
    if payment.get("is_cancelled"):
        raise ServiceError("الدفعة ملغاة أصلًا.")

    linked_id = payment.get("installment_id")
    if not linked_id:
        raise ServiceError(
            "هذه الدفعة قديمة ولا ترتبط بقسط. راجع القسط وعدّل المبلغ يدويًا."
        )

    target = _rows(_db().table("installments").select("id, amount, paid_amount")
                   .eq("id", linked_id).limit(1).execute())
    if not target:
        raise ServiceError("القسط المرتبط بهذه الدفعة غير موجود.")

    _db().table("payments").update({"is_cancelled": True}).eq("id", payment_id).execute()

    # المدفوع الصحيح = مجموع الدفعات السارية على هذا القسط فقط
    active = _rows(_db().table("payments").select("amount")
                   .eq("installment_id", linked_id)
                   .eq("is_cancelled", False).execute())
    new_paid = sum(_money(row.get("amount")) for row in active)
    total = _money(target[0]["amount"])
    new_status = "paid" if new_paid >= total else ("partial" if new_paid > 0 else "unpaid")
    _db().table("installments").update({
        "paid_amount": new_paid,
        "status": new_status,
    }).eq("id", linked_id).execute()


# ---------------------------------------------------------------------------
# كشف حساب الطالب
# ---------------------------------------------------------------------------
def student_statement(user: dict, student_id: str) -> dict:
    student = student_get(user, student_id)
    installments = installments_for(user, student_id)
    if is_demo():
        payments = [dict(p) for p in _demo["payments"] if p["student_id"] == student_id]
    else:
        payments = _rows(
            _db().table("payments").select("*")
            .eq("student_id", student_id).order("payment_date", desc=True).execute()
        )
    for payment in payments:
        payment["method_label"] = PAYMENT_METHODS.get(payment.get("method"), payment.get("method"))
    active = [p for p in payments if not p.get("is_cancelled")]
    return {
        "student": student,
        "installments": installments,
        "payments": payments,
        "totals": {
            "fees": sum(_money(i["amount"]) for i in installments if i["status"] != "cancelled"),
            "paid": sum(_money(p["amount"]) for p in active),
            "outstanding": sum(i["remaining"] for i in installments if i["status"] in ("unpaid", "partial")),
        },
    }


# ---------------------------------------------------------------------------
# المدفوعات والتقارير
# ---------------------------------------------------------------------------
def payments_page(user: dict, date_from: str = "", date_to: str = "", branch_id: str = "",
                  page: int = 1, per_page: int = 20) -> dict:
    page = max(int(page or 1), 1)
    if is_demo():
        rows = [dict(p) for p in _demo["payments"]]
        if branch_id:
            rows = [r for r in rows if r["branch_id"] == branch_id]
        if date_from:
            rows = [r for r in rows if (r.get("payment_date") or "") >= date_from]
        if date_to:
            rows = [r for r in rows if (r.get("payment_date") or "") <= date_to]
        students = {s["id"]: s for s in _demo["students"]}
        for row in rows:
            student = students.get(row.get("student_id"), {})
            row["student_name"] = student.get("full_name", "—")
            row["student_no"] = student.get("student_no", "—")
            row["method_label"] = PAYMENT_METHODS.get(row.get("method"), row.get("method"))
        rows.sort(key=lambda r: r.get("payment_date") or "", reverse=True)
        total = len(rows)
        start = (page - 1) * per_page
        items = rows[start:start + per_page]
    else:
        query = _db().table("payments").select("*, students(full_name, student_no)", count="exact")
        if user["role"] != "super_admin":
            query = query.eq("school_id", user["school_id"])
            if user["role"] not in ("school_admin",):
                query = query.eq("branch_id", user["branch_id"])
        if branch_id:
            query = query.eq("branch_id", branch_id)
        if date_from:
            query = query.gte("payment_date", date_from)
        if date_to:
            query = query.lte("payment_date", date_to)
        start = (page - 1) * per_page
        response = query.order("payment_date", desc=True).range(start, start + per_page - 1).execute()
        items = _rows(response)
        total = getattr(response, "count", None) or len(items)
        for row in items:
            student = row.get("students") or {}
            row["student_name"] = student.get("full_name") or "—"
            row["student_no"] = student.get("student_no") or "—"
            row["method_label"] = PAYMENT_METHODS.get(row.get("method"), row.get("method"))
    pages = max((int(total) + per_page - 1) // per_page, 1)
    return {
        "rows": items,
        "total": int(total),
        "page": page,
        "pages": pages,
        "date_from": date_from,
        "date_to": date_to,
        "branch_id": branch_id,
    }


def payments_export(user: dict, date_from: str = "", date_to: str = "", branch_id: str = "") -> list[dict]:
    result = payments_page(user, date_from, date_to, branch_id, page=1, per_page=10000)
    return result["rows"]


def reports(user: dict, date_from: str = "", date_to: str = "") -> dict:
    """تقرير التحصيل: مجاميع كل فرع + الحركة خلال الفترة."""
    branches = visible_branch_rows(user)
    schools = {s["id"]: s for s in visible_schools(user)}
    payments = payments_export(user, date_from, date_to)
    collected: dict[str, float] = {}
    by_method: dict[str, float] = {"cash": 0.0, "bank": 0.0}
    for payment in payments:
        if payment.get("is_cancelled"):
            continue
        amount = _money(payment.get("amount"))
        collected[payment["branch_id"]] = collected.get(payment["branch_id"], 0.0) + amount
        method = payment.get("method") or "cash"
        by_method[method] = by_method.get(method, 0.0) + amount
    for branch in branches:
        branch["school_name"] = schools.get(branch["school_id"], {}).get("name", "—")
        branch["period_collected"] = collected.get(branch["branch_id"], 0.0)
    return {
        "branches": branches,
        "payments": [p for p in payments if not p.get("is_cancelled")],
        "date_from": date_from,
        "date_to": date_to,
        "totals": {
            "fees": sum(_money(b["total_fees"]) for b in branches),
            "all_paid": sum(_money(b["total_paid"]) for b in branches),
            "outstanding": sum(_money(b["outstanding"]) for b in branches),
            "period_collected": sum(by_method.values()),
            "cash": by_method.get("cash", 0.0),
            "bank": by_method.get("bank", 0.0),
            "students": sum(int(b["total_students"] or 0) for b in branches),
        },
    }


# ---------------------------------------------------------------------------
# إدارة المستخدمين (لوحة المطوّر ومدير المدرسة)
# ---------------------------------------------------------------------------
def users_manageable(user: dict) -> list[dict]:
    """المستخدمون داخل نطاق المستخدم: مدير النظام يرى الجميع، مدير المدرسة يرى مدرسته."""
    if is_demo():
        rows = [{k: v for k, v in u.items() if k != "password_hash"} for u in _demo["users"]]
    else:
        rows = _rows(_db().table("school_users").select("*").order("created_at", desc=True).execute())
    if user["role"] == "school_admin":
        rows = [r for r in rows if r.get("school_id") == user["school_id"]]
    elif user["role"] != "super_admin":
        rows = [r for r in rows if r["id"] == user["id"]]
    return rows


def user_update(user: dict, user_id: str, form: dict) -> dict:
    if user["role"] not in ("super_admin", "school_admin"):
        raise ServiceError("لا تملك صلاحية تعديل المستخدمين.")
    target = next((u for u in users_manageable(user) if u["id"] == user_id), None)
    if target is None:
        raise ServiceError("المستخدم غير موجود أو خارج نطاقك.")
    if target["role"] == "super_admin" and user["role"] != "super_admin":
        raise ServiceError("لا يمكن تعديل حساب مدير النظام.")

    full_name = (form.get("full_name") or target["full_name"]).strip()
    role = (form.get("role") or target["role"]).strip()
    if role not in ROLES:
        raise ServiceError("الدور غير معروف.")
    if user["role"] != "super_admin" and role == "super_admin":
        raise ServiceError("لا يمكن منح دور مدير النظام.")
    school_id = target.get("school_id")
    branch_id = target.get("branch_id")
    if role != "super_admin":
        school_id = (form.get("school_id") or school_id or "") or None
        if not school_id:
            raise ServiceError("اختر المدرسة.")
    else:
        school_id = None
        branch_id = None

    # مدير المدرسة يعمل داخل مدرسته فقط: لا ينقل مستخدمًا خارجها
    if user["role"] == "school_admin":
        if not user.get("school_id"):
            raise ServiceError("حسابك غير مربوط بمدرسة.")
        if school_id != user["school_id"]:
            raise ServiceError("لا يمكنك نقل مستخدم إلى مدرسة أخرى.")
        school_id = user["school_id"]
    elif school_id not in {s["id"] for s in visible_schools(user)}:
        raise ServiceError("المدرسة غير موجودة أو خارج نطاقك.")

    if role == "branch_manager":
        branch_id = (form.get("branch_id") or "") or None
        if not branch_id:
            raise ServiceError("مدير الفرع يحتاج فرعًا محددًا.")
        if branch_id not in {b["id"] for b in _scope_branches(user)}:
            raise ServiceError("الفرع لا يتبع مدرستك.")
    elif role != "branch_manager":
        branch_id = None

    payload = {"full_name": full_name, "role": role, "school_id": school_id, "branch_id": branch_id}
    if is_demo():
        for item in _demo["users"]:
            if item["id"] == user_id:
                item.update(payload)
                return {k: v for k, v in item.items() if k != "password_hash"}
        raise ServiceError("المستخدم غير موجود.")
    updated = _rows(_db().table("school_users").update(payload).eq("id", user_id).execute())
    if not updated:
        raise ServiceError("تعذّر تحديث المستخدم.")
    try:
        supabase_client.update_auth_meta(user_id, payload)
    except Exception:  # noqa: BLE001 - الملف الشخصي محدّث؛ الوسم في Auth تحسين
        pass
    return updated[0]


def user_toggle(user: dict, user_id: str, active: bool) -> None:
    if user["role"] not in ("super_admin", "school_admin"):
        raise ServiceError("لا تملك صلاحية تعديل المستخدمين.")
    target = next((u for u in users_manageable(user) if u["id"] == user_id), None)
    if target is None:
        raise ServiceError("المستخدم غير موجود أو خارج نطاقك.")
    if target["role"] == "super_admin":
        raise ServiceError("لا يمكن إيقاف حساب مدير النظام.")
    if user["id"] == user_id:
        raise ServiceError("لا يمكنك إيقاف حسابك.")
    if is_demo():
        for item in _demo["users"]:
            if item["id"] == user_id:
                item["is_active"] = active
                return
        return
    _db().table("school_users").update({"is_active": active}).eq("id", user_id).execute()


def user_reset_password(user: dict, user_id: str, new_password: str) -> None:
    if user["role"] not in ("super_admin", "school_admin"):
        raise ServiceError("لا تملك صلاحية تغيير كلمات المرور.")
    if len(new_password or "") < 8:
        raise ServiceError("كلمة المرور يجب أن تكون 8 أحرف على الأقل.")
    target = next((u for u in users_manageable(user) if u["id"] == user_id), None)
    if target is None:
        raise ServiceError("المستخدم غير موجود أو خارج نطاقك.")
    if target["role"] == "super_admin" and user["role"] != "super_admin":
        raise ServiceError("لا يمكن تغيير كلمة مرور مدير النظام.")
    if is_demo():
        return
    supabase_client.update_auth_password(user_id, new_password)


# ---------------------------------------------------------------------------
# تعديل المدرسة والفرع (لوحة المطوّر)
# ---------------------------------------------------------------------------
def school_get(school_id: str) -> dict:
    if is_demo():
        for school in _demo["schools"]:
            if school["id"] == school_id:
                return school
        raise ServiceError("المدرسة غير موجودة.")
    if not _looks_like_id(school_id):
        raise ServiceError("المدرسة غير موجودة.")
    try:
        rows = _rows(_db().table("schools").select("*").eq("id", school_id).limit(1).execute())
    except Exception:  # noqa: BLE001
        raise ServiceError("المدرسة غير موجودة.") from None
    if not rows:
        raise ServiceError("المدرسة غير موجودة.")
    return rows[0]


def school_update(school_id: str, name: str, region: str) -> None:
    name = (name or "").strip()
    if len(name) < 3:
        raise ServiceError("اسم المدرسة قصير جدًا.")
    if is_demo():
        school = school_get(school_id)
        school["name"] = name
        school["region"] = (region or "").strip()
        return
    _db().table("schools").update({"name": name, "region": (region or "").strip() or None}).eq("id", school_id).execute()


def branch_get(branch_id: str) -> dict:
    if is_demo():
        for branch in _demo["branches"]:
            if branch["id"] == branch_id:
                return branch
        raise ServiceError("الفرع غير موجود.")
    if not _looks_like_id(branch_id):
        raise ServiceError("الفرع غير موجود.")
    try:
        rows = _rows(_db().table("branches").select("*").eq("id", branch_id).limit(1).execute())
    except Exception:  # noqa: BLE001
        raise ServiceError("الفرع غير موجود.") from None
    if not rows:
        raise ServiceError("الفرع غير موجود.")
    return rows[0]


def branch_update(branch_id: str, name: str, city: str, code: str) -> None:
    name = (name or "").strip()
    if not name:
        raise ServiceError("اسم الفرع مطلوب.")
    code = (code or "").strip().upper()
    if not code:
        raise ServiceError("رمز الفرع مطلوب.")
    if is_demo():
        branch = branch_get(branch_id)
        branch.update({"name": name, "city": (city or "").strip(), "code": code})
        return
    try:
        _db().table("branches").update({
            "name": name,
            "city": (city or "").strip() or None,
            "code": code,
        }).eq("id", branch_id).execute()
    except Exception as exc:  # noqa: BLE001
        raise ServiceError("تعذّر الحفظ. تأكد أن رمز الفرع غير مستخدم في المدرسة.") from exc
