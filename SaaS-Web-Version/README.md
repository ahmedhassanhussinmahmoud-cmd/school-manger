# نظام إدارة المدرسة — النسخة السحابية (SaaS)

نسخة ويب متعددة المدارس. تعمل على Supabase (قاعدة البيانات والمصادقة) و Render (الاستضافة).
لا ترخيص، ولا شبكة محلية، ولا mDNS. التطبيق يفتح على شاشة الدخول مباشرة.

---

## 1) الملفات

```
SaaS-Web-Version/
├── app.py                  # تطبيق Flask: الصفحات والمسارات
├── supabase_client.py      # عميل Supabase (الخدمة + الدخول + الشعارات)
├── db_service.py           # كل القراءة والكتابة، مع تصفية المدرسة والفرع
├── config.py               # قراءة متغيرات البيئة وملف .env
├── demo_data.py            # بيانات عرض فقط (DEMO_MODE=1)
├── supabase_schema.sql     # الجداول والفهارس وسياسات RLS و view لوحة الفروع
├── deploy_new_saas.py      # إنشاء مشروع Supabase + خدمة Render تلقائيًا
├── requirements.txt
├── .env.example
├── templates/              # login, dashboard, dev_admin, dev_gate, error
└── static/                 # css/app.css + خط Cairo
```

---

## 2) النشر التلقائي (أمر واحد)

المتطلبات:

1. حساب Supabase + مفتاح وصول شخصي (Personal Access Token يبدأ بـ `sbp_`).
2. حساب Render + مفتاح API (يبدأ بـ `rnd_`).
3. مستودع GitHub يحتوي المجلد `SaaS-Web-Version`.

```bash
cd SaaS-Web-Version
python deploy_new_saas.py
```

يسألك السكربت:

| السؤال | المعنى |
| --- | --- |
| Supabase PAT | مفتاح وصول Supabase |
| Render API Key | مفتاح Render |
| اسم المشروع | اسم مشروع Supabase الجديد |
| المنطقة | منطقة قاعدة البيانات |
| كلمة مرور القاعدة | تُولَّد تلقائيًا إن تركتها فارغة |
| رابط المستودع | مثل `https://github.com/user/repo` |
| اسم الخدمة | اسم خدمة Render |
| كلمة مرور لوحة المطوّر | لحماية `/dev-admin` |

ما ينفّذه السكربت بالترتيب:

1. ينشئ **مشروع Supabase جديدًا** وينتظر حتى يصبح جاهزًا.
2. يقرأ مفتاحي `anon` و `service_role` للمشروع الجديد.
3. ينفّذ `supabase_schema.sql` كاملًا: الجداول، الفهارس، سياسات RLS، وview `branch_dashboard`.
4. يكتب ملف `.env` بالمفاتيح المولّدة.
5. ينشئ **خدمة Render جديدة** مربوطة بالمستودع، ويضبط متغيرات البيئة.
6. ينتظر أول نشر ويطبع رابط التطبيق.

**الأمان:** السكربت ينشئ فقط. لا يعدّل مشروعًا قائمًا ولا يحذف شيئًا.
إذا وُجدت خدمة Render بالاسم نفسه يتوقف ويطلب اسمًا آخر.
كل ما ينشئه يُسجَّل في `.deploy-created.json`.

للمعاينة دون إنشاء أي شيء:

```bash
python deploy_new_saas.py --dry-run
```

---

## 3) النشر اليدوي على Render

1. أنشئ مشروع Supabase ونفّذ `supabase_schema.sql` من **SQL Editor**.
2. أنشئ Web Service على Render من المستودع نفسه:
   - Root Directory: `SaaS-Web-Version`
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120`
3. أضف متغيرات البيئة:

| المتغير | القيمة |
| --- | --- |
| `SUPABASE_URL` | `https://xxxx.supabase.co` |
| `SUPABASE_ANON_KEY` | مفتاح anon |
| `SUPABASE_SERVICE_KEY` | مفتاح service_role (سري) |
| `SECRET_KEY` | نص عشوائي طويل |
| `DEV_ADMIN_MASTER_PASSWORD` | كلمة مرور لوحة المطوّر |
| `COOKIE_SECURE` | `1` |
| `DEMO_MODE` | `0` |

---

## 4) التشغيل المحلي

```bash
cd SaaS-Web-Version
python -m venv .venv
.venv/Scripts/activate        # ويندوز
pip install -r requirements.txt
cp .env.example .env          # ثم املأ القيم
python app.py                 # http://127.0.0.1:5055
```

للعرض ببيانات تجريبية دون Supabase:

```bash
DEMO_MODE=1 python app.py     # admin / Ahmed0125#
```

بيانات العرض:

| المستخدم | كلمة المرور | الدور |
| --- | --- | --- |
| `admin` | `Ahmed0125#` | مدير النظام (كل المدارس) |
| `manager` | `Demo0125#` | مدير مدرسة |
| `accountant` | `Demo0125#` | مدير فرع |

---

## 5) لوحة المطوّر `/dev-admin`

- الرابط سري: لا يظهر في أي قائمة.
- الدخول بكلمة المرور الرئيسية `DEV_ADMIN_MASTER_PASSWORD` من ملف `.env`.
- حساب `super_admin` يدخلها بحسابه أيضًا.
- تُقفل الجلسة بزر «قفل اللوحة».

الوظائف:

1. **إضافة مدرسة**: الاسم، المنطقة، الرابط المختصر.
2. **إضافة فرع**: داخل مدرسة محددة، مع رمز فريد.
3. **رفع شعار**: صورة PNG/JPG/WEBP/SVG حتى 4 ميجابايت، تُخزَّن في Bucket `school-logos`.
   الشعار **مقفل** بعد الرفع: مدير المدرسة لا يستطيع تغييره، ولوحة المطوّر تفكّه عند الحاجة.
4. **إنشاء مستخدم**: اسم، بريد، كلمة مرور، ودور (مدير مدرسة / مدير فرع / محاسب / مشاهدة).
   يُنشأ الحساب في Supabase Auth ثم يُربط بالمدرسة والفرع.

---

## 6) العزل بين الفروع (RLS)

كل جدول يحتوي بيانات مدرسة عليه `school_id`، وكل صف فرع عليه `branch_id`.

دالة `jwt_role()` و `jwt_school_id()` و `jwt_branch_id()` تقرأ هوية المستخدم من
`app_metadata` في رمز الدخول. السياسات:

- `super_admin`: كل المدارس.
- `school_admin`: مدرسته فقط، وكل فروعها.
- `branch_manager` / `accountant` / `viewer`: فرعه فقط.

مفتاح `anon` محروم من كل الجداول (`REVOKE ALL`). الخادم يستخدم مفتاح الخدمة،
ويُصفّي كل استعلام حسب جلسة المستخدم في `db_service.py`.

---

## 7) حساب مدير النظام

عند أول تشغيل ينشئ التطبيق الحساب:

- اسم المستخدم: `admin`
- كلمة المرور: `Ahmed0125#`
- الدور: `super_admin`

الإنشاء يتم مرة واحدة. غيّر كلمة المرور فورًا من صفحة الحساب في Supabase Auth.

---

## 8) استكشاف الأخطاء

| العرض | السبب | الحل |
| --- | --- | --- |
| «كلمة المرور الرئيسية غير مضبوطة» | `DEV_ADMIN_MASTER_PASSWORD` فارغ | أضفه في Render ثم أعد النشر |
| `SupabaseNotConfigured` | مفاتيح ناقصة | املأ `SUPABASE_URL` و`SUPABASE_SERVICE_KEY` |
| «تعذّر إنشاء حساب مدير النظام» | مستخدم Auth موجود بلا ملف شخصي | نفّذ `select public.ensure_super_admin();` في SQL Editor |
| الجلسة تنتهي بعد كل نشر | `SECRET_KEY` غير ثابت | ثبّت `SECRET_KEY` في Render |
| لا تظهر بيانات الفروع | `branch_dashboard` لا يقرأ | تحقق من وجود صفوف في `students` و`installments` |
