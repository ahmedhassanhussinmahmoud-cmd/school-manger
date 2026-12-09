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
        branch["status_label"] = (
            "تحصيل ممتاز" if branch["total_fees"] and branch["total_paid"] / branch["total_fees"] >= 0.85
            else "متابعة مطلوبة" if branch["total_fees"] and branch["total_paid"] / branch["total_fees"] >= 0.6
            else "تحصيل ضعيف"
        )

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

    الاسم: admin — كلمة المرور: Ahmed0125# (تُنشأ مرة واحدة فقط).
    """
    if is_demo():
        return
    email = "admin@school-saas.local"
    if _rows(_db().table("school_users").select("id").eq("username", "admin").limit(1).execute()):
        return
    try:
        user_id = supabase_client.create_auth_user(
            email, "Ahmed0125#", {"role": "super_admin"}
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
