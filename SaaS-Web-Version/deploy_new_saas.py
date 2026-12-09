# -*- coding: utf-8 -*-
"""إنشاء نسخة SaaS جديدة: مشروع Supabase جديد + خدمة Render جديدة.

القاعدة الأمنية: هذا السكربت **ينشئ فقط**. لا يقرأ مشروعًا قائمًا ليعدّله،
ولا يحذف شيئًا، ولا يلمس أي مشروع أو خدمة سابقة. إذا وُجدت خدمة Render
بالاسم نفسه يتوقف بدل أن يعدّلها.

الاستخدام:
    python deploy_new_saas.py
    python deploy_new_saas.py --dry-run
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import string
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SCHEMA_FILE = BASE_DIR / "supabase_schema.sql"
ENV_FILE = BASE_DIR / ".env"
DEPLOY_LOG = BASE_DIR / ".deploy-created.json"

SUPABASE_API = "https://api.supabase.com/v1"
RENDER_API = "https://api.render.com/v1"

SUPABASE_REGIONS = [
    "eu-central-1", "eu-west-1", "eu-west-2", "eu-west-3", "us-east-1",
    "us-east-2", "us-west-1", "us-west-2", "ap-southeast-1", "ap-southeast-2",
    "ap-south-1", "ap-northeast-1", "ap-northeast-2", "sa-east-1", "ca-central-1",
]
RENDER_REGIONS = ["frankfurt", "oregon", "ohio", "singapore", "virginia"]
RENDER_PLANS = ["free", "starter", "standard"]


# ---------------------------------------------------------------------------
# أدوات عامة
# ---------------------------------------------------------------------------
def ask(label: str, default: str = "", secret: bool = False, required: bool = True) -> str:
    """سؤال المستخدم مع قيمة افتراضية."""
    suffix = f" [{default}]" if default else ""
    while True:
        prompt = f"{label}{suffix}: "
        value = getpass.getpass(prompt) if secret else input(prompt)
        value = (value or "").strip() or default
        if value or not required:
            return value
        print("  ! هذه القيمة مطلوبة.")


def confirm(label: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    answer = input(f"{label} ({hint}): ").strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes", "ن", "نعم")


def random_password(length: int = 24) -> str:
    """كلمة مرور قوية بلا رموز تُشوّش في الصدفة."""
    alphabet = string.ascii_letters + string.digits + "!@#%^*-_"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def api(method: str, url: str, token: str, payload: dict | None = None,
        timeout: int = 60) -> tuple[int, dict | list | str]:
    """طلب HTTP بلا مكتبات إضافية. يعيد (رمز الحالة، البيانات)."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return response.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = body
        return error.code, parsed
    except urllib.error.URLError as error:
        return 0, f"تعذّر الاتصال بالشبكة: {error.reason}"


def log(message: str) -> None:
    print(f"  → {message}")


# ---------------------------------------------------------------------------
# Supabase
# ---------------------------------------------------------------------------
def supabase_organizations(token: str) -> list[dict]:
    status, data = api("GET", f"{SUPABASE_API}/organizations", token)
    if status != 200 or not isinstance(data, list):
        raise SystemExit(f"تعذّر قراءة مؤسسات Supabase (HTTP {status}): {data}")
    return data


def create_supabase_project(token: str, org_id: str, name: str, region: str,
                            db_password: str) -> dict:
    """POST فقط: ينشئ مشروعًا جديدًا. لا يعدّل أي مشروع قائم."""
    payload = {
        "organization_id": org_id,
        "name": name,
        "region": region,
        "db_pass": db_password,
        "plan": "free",
    }
    status, data = api("POST", f"{SUPABASE_API}/projects", token, payload)
    if status not in (200, 201) or not isinstance(data, dict):
        raise SystemExit(f"فشل إنشاء مشروع Supabase (HTTP {status}): {data}")
    log(f"أُنشئ المشروع: {data.get('name')} ({data.get('id')})")
    return data


def wait_for_project(token: str, ref: str, max_minutes: int = 20) -> dict:
    """انتظار حتى تصبح قاعدة البيانات جاهزة."""
    deadline = time.time() + max_minutes * 60
    last = ""
    while time.time() < deadline:
        status, data = api("GET", f"{SUPABASE_API}/projects/{ref}", token)
        if status == 200 and isinstance(data, dict):
            state = str(data.get("status", ""))
            if state != last:
                log(f"حالة المشروع: {state}")
                last = state
            if state in ("ACTIVE_HEALTHY", "ACTIVE"):
                return data
            if state in ("INIT_FAILED", "PAUSED", "REMOVED"):
                raise SystemExit(f"المشروع في حالة غير صالحة: {state}")
        time.sleep(15)
    raise SystemExit("انتهت مدة الانتظار قبل أن يصبح المشروع جاهزًا.")


def project_keys(token: str, ref: str) -> dict[str, str]:
    """قراءة مفاتيح المشروع الجديد فقط."""
    status, data = api("GET", f"{SUPABASE_API}/projects/{ref}/api-keys", token)
    if status != 200 or not isinstance(data, list):
        raise SystemExit(f"تعذّر قراءة مفاتيح المشروع (HTTP {status}): {data}")
    keys: dict[str, str] = {}
    for item in data:
        name = item.get("name") or item.get("id")
        if name in ("anon", "service_role"):
            keys[name] = item.get("api_key", "")
    if not keys.get("anon") or not keys.get("service_role"):
        raise SystemExit("لم أجد المفتاحين anon و service_role في المشروع الجديد.")
    return keys


def split_sql(script: str) -> list[str]:
    """تقسيم ملف SQL إلى جمل، مع احترام كتل $$ والدوال."""
    statements: list[str] = []
    buffer: list[str] = []
    in_dollar = False
    for line in script.splitlines():
        buffer.append(line)
        if line.count("$$") % 2 == 1:
            in_dollar = not in_dollar
        if not in_dollar and line.rstrip().endswith(";"):
            chunk = "\n".join(buffer).strip()
            if chunk:
                statements.append(chunk)
            buffer = []
    tail = "\n".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def apply_schema(token: str, ref: str, script: str) -> None:
    """تنفيذ مخطط قاعدة البيانات على المشروع الجديد."""
    status, data = api("POST", f"{SUPABASE_API}/projects/{ref}/database/query", token,
                      {"query": script}, timeout=180)
    if status in (200, 201):
        log("طُبّق مخطط قاعدة البيانات كاملًا.")
        return

    log(f"التنفيذ الكامل رفض (HTTP {status}). أُنفّذ الجمل واحدة واحدة…")
    failures = 0
    for index, statement in enumerate(split_sql(script), start=1):
        code, result = api("POST", f"{SUPABASE_API}/projects/{ref}/database/query", token,
                           {"query": statement}, timeout=120)
        if code not in (200, 201):
            failures += 1
            print(f"    ! الجملة {index} فشلت: {result}")
    if failures:
        raise SystemExit(f"فشلت {failures} جملة SQL. راجع الرسائل أعلاه.")
    log("طُبّق المخطط جملة جملة.")


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------
def render_owners(token: str) -> list[dict]:
    status, data = api("GET", f"{RENDER_API}/owners?limit=20", token)
    if status != 200:
        raise SystemExit(f"تعذّر قراءة حسابات Render (HTTP {status}): {data}")
    owners = []
    for item in data or []:
        owner = item.get("owner") if isinstance(item, dict) else None
        if owner:
            owners.append(owner)
    return owners


def render_services(token: str, owner_id: str) -> list[dict]:
    status, data = api("GET", f"{RENDER_API}/services?ownerId={owner_id}&limit=100", token)
    if status != 200:
        return []
    services = []
    for item in data or []:
        service = item.get("service") if isinstance(item, dict) else None
        if service:
            services.append(service)
    return services


def create_render_service(token: str, owner_id: str, name: str, repo: str, branch: str,
                          region: str, plan: str, env_vars: dict[str, str]) -> dict:
    """POST فقط: ينشئ خدمة جديدة. يتوقف إن كان الاسم مستخدمًا."""
    existing = {s.get("name") for s in render_services(token, owner_id)}
    if name in existing:
        raise SystemExit(
            f"توجد خدمة Render باسم «{name}» بالفعل. لن أعدّلها. "
            "اختر اسمًا آخر (--service-name)."
        )

    payload = {
        "type": "web_service",
        "name": name,
        "ownerId": owner_id,
        "repo": repo,
        "branch": branch,
        "autoDeploy": "yes",
        "rootDir": "SaaS-Web-Version",
        "envVars": [{"key": key, "value": value} for key, value in env_vars.items()],
        "serviceDetails": {
            "env": "python",
            "plan": plan,
            "region": region,
            "envSpecificDetails": {
                "buildCommand": "pip install -r requirements.txt",
                "startCommand": "gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120",
            },
        },
    }
    status, data = api("POST", f"{RENDER_API}/services", token, payload)
    if status not in (200, 201) or not isinstance(data, dict):
        raise SystemExit(f"فشل إنشاء خدمة Render (HTTP {status}): {data}")
    service = data.get("service", data)
    log(f"أُنشئت الخدمة: {service.get('name')} ({service.get('id')})")
    return service


def wait_for_render_deploy(token: str, service_id: str, max_minutes: int = 15) -> str:
    """انتظار أول نشر. يعيد حالة النشر الأخيرة."""
    deadline = time.time() + max_minutes * 60
    last = ""
    while time.time() < deadline:
        status, data = api("GET", f"{RENDER_API}/services/{service_id}/deploys?limit=1", token)
        if status == 200 and data:
            deploy = data[0].get("deploy", {}) if isinstance(data[0], dict) else {}
            state = str(deploy.get("status", ""))
            if state != last:
                log(f"حالة النشر: {state}")
                last = state
            if state in ("live", "build_failed", "canceled", "deactivated"):
                return state
        time.sleep(20)
    return last or "unknown"


# ---------------------------------------------------------------------------
# الملفات المحلية
# ---------------------------------------------------------------------------
def write_env(values: dict[str, str]) -> None:
    """كتابة .env مرة واحدة. لا يطمس ملفًا فيه بيانات حقيقية إلا بموافقة."""
    if ENV_FILE.exists() and ENV_FILE.stat().st_size > 0:
        if not confirm(f"ملف .env موجود. أستبدله؟"):
            backup = ENV_FILE.with_suffix(".env.backup")
            ENV_FILE.replace(backup)
            log(f"نُقل الملف القديم إلى {backup.name}")
    lines = ["# أُنشئ بواسطة deploy_new_saas.py — لا ترفع هذا الملف إلى Git.\n"]
    for key, value in values.items():
        lines.append(f"{key}={value}\n")
    ENV_FILE.write_text("".join(lines), encoding="utf-8")
    try:
        os.chmod(ENV_FILE, 0o600)
    except OSError:
        pass
    log(f"حُفظت المتغيرات في {ENV_FILE.name}")


def append_created(record: dict) -> None:
    """سجل ما أنشأه السكربت (للرجوع إليه لاحقًا)."""
    history = []
    if DEPLOY_LOG.exists():
        try:
            history = json.loads(DEPLOY_LOG.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            history = []
    history.append(record)
    DEPLOY_LOG.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# البرنامج الرئيسي
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="إنشاء نسخة SaaS جديدة على Supabase و Render")
    parser.add_argument("--dry-run", action="store_true", help="اطبع الخطة دون إنشاء أي شيء")
    parser.add_argument("--project-name", default="", help="اسم مشروع Supabase")
    parser.add_argument("--region", default="eu-central-1", help="منطقة Supabase")
    parser.add_argument("--repo", default="", help="رابط مستودع GitHub")
    parser.add_argument("--branch", default="main", help="فرع Git")
    parser.add_argument("--service-name", default="", help="اسم خدمة Render")
    parser.add_argument("--render-region", default="frankfurt", help="منطقة Render")
    parser.add_argument("--plan", default="starter", choices=RENDER_PLANS, help="خطة Render")
    args = parser.parse_args()

    print("=" * 62)
    print("  إنشاء نسخة SaaS جديدة — Supabase + Render")
    print("  هذا السكربت ينشئ مشاريع جديدة فقط، ولا يعدّل أي مشروع قائم.")
    print("=" * 62)

    if not SCHEMA_FILE.is_file():
        print(f"! الملف {SCHEMA_FILE.name} غير موجود.")
        return 1

    # ===== 1) المفاتيح =====
    print("\n[1/5] مفاتيح الوصول (تُطلب مرة واحدة ولا تُحفظ في أي ملف)")
    supabase_pat = os.environ.get("SUPABASE_PAT") or ask(
        "Supabase Personal Access Token (sbp_...)", secret=True)
    render_key = os.environ.get("RENDER_API_KEY") or ask("Render API Key (rnd_...)", secret=True)

    # ===== 2) بيانات المشروع =====
    print("\n[2/5] بيانات المشروع الجديد")
    project_name = args.project_name or ask("اسم مشروع Supabase", "school-saas")
    region = args.region or ask("منطقة Supabase", "eu-central-1")
    if region not in SUPABASE_REGIONS:
        print(f"  ! المنطقة غير معروفة. المتاح: {', '.join(SUPABASE_REGIONS[:6])}…")
        return 1
    db_password = ask("كلمة مرور قاعدة البيانات (Enter = توليدها)", random_password(), secret=True)

    repo = args.repo or ask("رابط مستودع GitHub", "https://github.com/USER/REPO")
    if "USER/REPO" in repo:
        print("  ! ضع رابط المستودع الحقيقي.")
        return 1
    branch = args.branch or ask("فرع Git", "main")
    service_name = args.service_name or ask("اسم خدمة Render", f"{project_name}-web")
    render_region = args.render_region or ask("منطقة Render", "frankfurt")
    plan = args.plan

    master_password = os.environ.get("DEV_ADMIN_MASTER_PASSWORD") or ask(
        "كلمة مرور لوحة المطوّر (/dev-admin)", random_password(18), secret=True)

    print("\nملخص الخطة:")
    print(f"  مشروع Supabase : {project_name}  ({region})")
    print(f"  خدمة Render    : {service_name}  ({render_region}, {plan})")
    print(f"  المستودع       : {repo} @ {branch}")
    print(f"  مجلد الخدمة    : SaaS-Web-Version")
    if args.dry_run:
        print("\n--dry-run: توقفت قبل إنشاء أي شيء.")
        return 0
    if not confirm("أكمل الإنشاء؟"):
        print("أُلغي.")
        return 1

    # ===== 3) Supabase =====
    print("\n[3/5] إنشاء مشروع Supabase")
    organizations = supabase_organizations(supabase_pat)
    if not organizations:
        raise SystemExit("لا توجد مؤسسة في حساب Supabase.")
    if len(organizations) == 1:
        organization = organizations[0]
    else:
        for index, org in enumerate(organizations, start=1):
            print(f"  {index}) {org.get('name')} ({org.get('id')})")
        choice = ask("اختر رقم المؤسسة", "1")
        organization = organizations[max(0, min(len(organizations), int(choice)) - 1)]
    log(f"المؤسسة: {organization.get('name')}")

    project = create_supabase_project(
        supabase_pat, organization["id"], project_name, region, db_password)
    ref = project.get("id")
    wait_for_project(supabase_pat, ref)
    keys = project_keys(supabase_pat, ref)
    project_url = f"https://{ref}.supabase.co"
    log(f"رابط المشروع: {project_url}")

    # ===== 4) المخطط =====
    print("\n[4/5] تطبيق الجداول والفهارس وسياسات RLS")
    apply_schema(supabase_pat, ref, SCHEMA_FILE.read_text(encoding="utf-8"))

    env_values = {
        "SUPABASE_URL": project_url,
        "SUPABASE_ANON_KEY": keys["anon"],
        "SUPABASE_SERVICE_KEY": keys["service_role"],
        "SUPABASE_DB_PASSWORD": db_password,
        "LOGO_BUCKET": "school-logos",
        "SECRET_KEY": secrets.token_hex(32),
        "DEV_ADMIN_MASTER_PASSWORD": master_password,
        "COOKIE_SECURE": "1",
        "DEMO_MODE": "0",
    }
    write_env(env_values)

    # ===== 5) Render =====
    print("\n[5/5] إنشاء خدمة Render")
    owners = render_owners(render_key)
    if not owners:
        raise SystemExit("لا يوجد حساب Render مرتبط بهذا المفتاح.")
    owner_id = owners[0].get("id")
    log(f"حساب Render: {owners[0].get('name') or owner_id}")

    service = create_render_service(
        render_key, owner_id, service_name, repo, branch, render_region, plan,
        {
            "SUPABASE_URL": project_url,
            "SUPABASE_ANON_KEY": keys["anon"],
            "SUPABASE_SERVICE_KEY": keys["service_role"],
            "LOGO_BUCKET": "school-logos",
            "SECRET_KEY": env_values["SECRET_KEY"],
            "DEV_ADMIN_MASTER_PASSWORD": master_password,
            "COOKIE_SECURE": "1",
            "DEMO_MODE": "0",
            "PYTHON_VERSION": "3.12.6",
        },
    )

    service_url = service.get("serviceDetails", {}).get("url") or f"https://{service_name}.onrender.com"
    state = wait_for_render_deploy(render_key, service.get("id", ""))

    append_created({
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "supabase_project": {"id": ref, "name": project_name, "url": project_url},
        "render_service": {"id": service.get("id"), "name": service_name, "url": service_url},
        "deploy_state": state,
    })

    print("\n" + "=" * 62)
    print("  تم")
    print("=" * 62)
    print(f"  رابط التطبيق  : {service_url}")
    print(f"  لوحة المطوّر  : {service_url}/dev-admin")
    print(f"  Supabase      : {project_url}")
    print(f"  حالة النشر    : {state}")
    print(f"  ملف البيئة    : {ENV_FILE}")
    print("\n  حساب مدير النظام يُنشأ عند أول تشغيل: admin / Ahmed0125#")
    print("  غيّر كلمة المرور فورًا بعد أول دخول.")
    if state != "live":
        print("\n  ملاحظة: إن لم يكن النشر live بعد، تابع السجل في لوحة Render.")
    return 0 if state == "live" else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nأُلغي بواسطة المستخدم.")
        sys.exit(130)
