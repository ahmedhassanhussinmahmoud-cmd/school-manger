# -*- coding: utf-8 -*-
"""بيانات عرض ثابتة (DEMO_MODE فقط).

تُستخدم لعرض الواجهة وفحصها دون قاعدة بيانات. لا تُستخدم في الإنتاج:
عند ضبط مفاتيح Supabase يقرأ التطبيق كل شيء من قاعدة البيانات.
"""
from __future__ import annotations

from werkzeug.security import generate_password_hash

SCHOOL_A = "11111111-1111-4111-8111-111111111111"
SCHOOL_B = "22222222-2222-4222-8222-222222222222"

SCHOOLS = [
    {
        "id": SCHOOL_A,
        "name": "مدارس النيل الأزرق",
        "slug": "blue-nile",
        "region": "الخرطوم",
        "logo_url": "",
        "logo_locked": True,
        "is_active": True,
        "created_at": "2026-01-12",
    },
    {
        "id": SCHOOL_B,
        "name": "مدارس الشروق الأهلية",
        "slug": "shorouk",
        "region": "بورتسودان",
        "logo_url": "",
        "logo_locked": True,
        "is_active": True,
        "created_at": "2026-02-03",
    },
]

BRANCHES = [
    {"id": "aaa11111-1111-4111-8111-111111111111", "school_id": SCHOOL_A,
     "name": "فرع الخرطوم — الرياض", "city": "الخرطوم", "code": "KRT-01",
     "is_active": True, "created_at": "2026-01-12"},
    {"id": "aaa22222-2222-4222-8222-222222222222", "school_id": SCHOOL_A,
     "name": "فرع أم درمان", "city": "أم درمان", "code": "KRT-02",
     "is_active": True, "created_at": "2026-01-20"},
    {"id": "aaa33333-3333-4333-8333-333333333333", "school_id": SCHOOL_A,
     "name": "فرع بحري", "city": "الخرطوم بحري", "code": "KRT-03",
     "is_active": True, "created_at": "2026-03-02"},
    {"id": "bbb11111-1111-4111-8111-111111111111", "school_id": SCHOOL_B,
     "name": "فرع الميناء", "city": "بورتسودان", "code": "PZU-01",
     "is_active": True, "created_at": "2026-02-03"},
    {"id": "bbb22222-2222-4222-8222-222222222222", "school_id": SCHOOL_B,
     "name": "فرع الشرق", "city": "بورتسودان", "code": "PZU-02",
     "is_active": True, "created_at": "2026-02-18"},
]

# إحصاءات كل فرع: الطلاب، إجمالي الرسوم، المسدد، المتأخر
BRANCH_STATS = {
    "aaa11111-1111-4111-8111-111111111111": {"students": 842, "fees": 126_300_000, "paid": 98_450_000, "outstanding": 27_850_000},
    "aaa22222-2222-4222-8222-222222222222": {"students": 613, "fees": 91_950_000, "paid": 67_200_000, "outstanding": 24_750_000},
    "aaa33333-3333-4333-8333-333333333333": {"students": 407, "fees": 61_050_000, "paid": 52_400_000, "outstanding": 8_650_000},
    "bbb11111-1111-4111-8111-111111111111": {"students": 356, "fees": 53_400_000, "paid": 31_150_000, "outstanding": 22_250_000},
    "bbb22222-2222-4222-8222-222222222222": {"students": 288, "fees": 43_200_000, "paid": 38_900_000, "outstanding": 4_300_000},
}

DEMO_PASSWORDS = {
    "admin": "Ahmed0125#",
    "manager": "Demo0125#",
    "accountant": "Demo0125#",
}


def _hash(password: str) -> str:
    return generate_password_hash(password, method="pbkdf2:sha256:1000")


USERS = [
    {
        "id": "99999999-9999-4999-8999-999999999991",
        "username": "admin",
        "email": "admin@school-saas.local",
        "full_name": "أحمد عبد الله",
        "role": "super_admin",
        "school_id": None,
        "branch_id": None,
        "is_active": True,
        "password_hash": _hash(DEMO_PASSWORDS["admin"]),
    },
    {
        "id": "99999999-9999-4999-8999-999999999992",
        "username": "manager",
        "email": "manager@school-saas.local",
        "full_name": "عثمان محمد صالح",
        "role": "school_admin",
        "school_id": SCHOOL_A,
        "branch_id": None,
        "is_active": True,
        "password_hash": _hash(DEMO_PASSWORDS["manager"]),
    },
    {
        "id": "99999999-9999-4999-8999-999999999993",
        "username": "accountant",
        "email": "accountant@school-saas.local",
        "full_name": "سارة إبراهيم",
        "role": "branch_manager",
        "school_id": SCHOOL_A,
        "branch_id": "aaa11111-1111-4111-8111-111111111111",
        "is_active": True,
        "password_hash": _hash(DEMO_PASSWORDS["accountant"]),
    },
]
