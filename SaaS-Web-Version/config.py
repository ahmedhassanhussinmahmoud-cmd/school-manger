# -*- coding: utf-8 -*-
"""إعدادات نسخة السحابة (SaaS).

كل القيم تأتي من متغيرات البيئة أو من ملف .env، ولا يُكتب أي مفتاح في الكود.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = Path(os.environ.get("INSTANCE_DIR", str(BASE_DIR / "instance")))
UPLOAD_DIR = INSTANCE_DIR / "uploads"


def load_dotenv() -> None:
    """قراءة ملف .env يدويًا حتى لا نحتاج حزمة إضافية."""
    path = BASE_DIR / ".env"
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        # لا نطمس قيمة موجودة في البيئة (Render يضبطها بنفسه)
        os.environ.setdefault(key, value)


load_dotenv()


def _secret_key() -> str:
    """مفتاح جلسات ثابت لكل النسخ العاملة (Render يشغّل أكثر من عملية)."""
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    key_file = INSTANCE_DIR / "secret.key"
    try:
        if key_file.exists():
            value = key_file.read_text(encoding="utf-8").strip()
            if value:
                return value
        value = secrets.token_hex(32)
        key_file.write_text(value, encoding="utf-8")
        return value
    except OSError:
        # نظام ملفات للقراءة فقط: مفتاح عشوائي لكل عملية (تنتهي الجلسات عند النشر)
        return secrets.token_hex(32)


class Config:
    """الإعدادات الافتراضية للتطبيق السحابي."""

    APP_NAME = "نظام إدارة المدرسة"
    APP_VERSION = "3.0.0"
    CURRENCY_SYMBOL = "ج.س"

    SECRET_KEY = _secret_key()
    SESSION_COOKIE_NAME = "school_saas_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 8

    # ===== Supabase =====
    SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
    SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "").strip()
    SUPABASE_SERVICE_KEY = (
        os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    )
    LOGO_BUCKET = os.environ.get("LOGO_BUCKET", "school-logos")

    # ===== لوحة المطوّر =====
    DEV_ADMIN_MASTER_PASSWORD = os.environ.get("DEV_ADMIN_MASTER_PASSWORD", "").strip()
    DEV_ADMIN_PATH = os.environ.get("DEV_ADMIN_PATH", "/dev-admin").strip() or "/dev-admin"

    # ===== بيانات تجريبية للعرض فقط =====
    # تُستخدم عند غياب مفاتيح Supabase، لعرض الواجهة دون قاعدة بيانات.
    DEMO_MODE = os.environ.get("DEMO_MODE", "0") == "1"

    MAX_CONTENT_LENGTH = 4 * 1024 * 1024  # 4 ميجابايت للشعار

    @property
    def is_live(self) -> bool:
        """هل مفاتيح Supabase موجودة؟"""
        return bool(self.SUPABASE_URL and self.SUPABASE_SERVICE_KEY)
