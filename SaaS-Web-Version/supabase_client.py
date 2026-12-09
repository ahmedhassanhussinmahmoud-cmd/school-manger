# -*- coding: utf-8 -*-
"""عميل Supabase: عميل الخدمة (server) وعميل الدخول (Auth).

التطبيق يستخدم مفتاح الخدمة على الخادم فقط، ويُصفّي كل استعلام حسب
مدرسة المستخدم وفرعه. مفاتيح RLS في قاعدة البيانات تمنع أي وصول مباشر
بمفتاح anon.
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

try:  # الحزمة اختيارية في وضع العرض (DEMO_MODE)
    from supabase import Client, create_client
except ImportError:  # pragma: no cover
    Client = Any  # type: ignore[assignment,misc]
    create_client = None  # type: ignore[assignment]


class SupabaseNotConfigured(RuntimeError):
    """لم تُضبط مفاتيح Supabase في البيئة."""


def settings() -> dict[str, str]:
    return {
        "url": os.environ.get("SUPABASE_URL", "").strip(),
        "anon": os.environ.get("SUPABASE_ANON_KEY", "").strip(),
        "service": (
            os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
            or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        ),
        "bucket": os.environ.get("LOGO_BUCKET", "school-logos").strip() or "school-logos",
    }


def is_live() -> bool:
    """هل يمكن الاتصال بقاعدة بيانات حقيقية؟"""
    conf = settings()
    return bool(conf["url"] and conf["service"] and create_client is not None)


@lru_cache(maxsize=1)
def service_client() -> "Client":
    """عميل بمفتاح الخدمة: يتجاوز RLS، يُستخدم على الخادم فقط."""
    conf = settings()
    if not is_live():
        raise SupabaseNotConfigured(
            "SUPABASE_URL و SUPABASE_SERVICE_KEY غير مضبوطين. "
            "شغّل deploy_new_saas.py أو املأ ملف .env."
        )
    return create_client(conf["url"], conf["service"])  # type: ignore[misc]


def sign_in(email: str, password: str) -> dict | None:
    """التحقق من كلمة المرور عبر Supabase Auth. يعيد بيانات المستخدم أو None."""
    conf = settings()
    if not is_live() or not conf["anon"]:
        raise SupabaseNotConfigured("SUPABASE_ANON_KEY غير مضبوط")
    client = create_client(conf["url"], conf["anon"])  # type: ignore[misc]
    try:
        result = client.auth.sign_in_with_password({"email": email, "password": password})
    except Exception:  # noqa: BLE001 - أي فشل مصادقة = بيانات غير صحيحة
        return None
    user = getattr(result, "user", None)
    if user is None:
        return None
    return {"id": str(user.id), "email": getattr(user, "email", email)}


def create_auth_user(email: str, password: str, meta: dict | None = None) -> str:
    """إنشاء مستخدم في Supabase Auth (يتطلب مفتاح الخدمة). يعيد المعرّف."""
    client = service_client()
    payload: dict = {
        "email": email,
        "password": password,
        "email_confirm": True,  # لا نطلب تأكيد البريد في نسخة المدارس
    }
    if meta:
        payload["app_metadata"] = meta
        payload["user_metadata"] = meta
    result = client.auth.admin.create_user(payload)
    user = getattr(result, "user", None)
    if user is None:
        raise RuntimeError("تعذّر إنشاء المستخدم في Supabase Auth")
    return str(user.id)


def update_auth_password(user_id: str, password: str) -> None:
    """تعيين كلمة مرور جديدة لمستخدم في Supabase Auth (مفتاح الخدمة)."""
    client = service_client()
    client.auth.admin.update_user_by_id(user_id, {"password": password})


def update_auth_meta(user_id: str, meta: dict) -> None:
    """تحديث الدور والمدرسة والفرع في app_metadata ليُقرأ في RLS."""
    client = service_client()
    payload = {
        "app_metadata": {
            "role": meta.get("role"),
            "school_id": meta.get("school_id"),
            "branch_id": meta.get("branch_id"),
        }
    }
    client.auth.admin.update_user_by_id(user_id, payload)


def upload_logo(school_id: str, data: bytes, filename: str) -> str:
    """رفع شعار المدرسة إلى Bucket عام. يعيد الرابط العام."""
    conf = settings()
    client = service_client()
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else "png"
    path = f"{school_id}/logo.{extension}"
    storage = client.storage.from_(conf["bucket"])
    try:
        storage.remove([path])
    except Exception:  # noqa: BLE001 - الملف غير موجود أصلًا
        pass
    storage.upload(
        path,
        data,
        {"content-type": f"image/{'jpeg' if extension in ('jpg', 'jpeg') else extension}", "upsert": "true"},
    )
    return storage.get_public_url(path)
