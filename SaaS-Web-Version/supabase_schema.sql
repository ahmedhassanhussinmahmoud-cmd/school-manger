-- ============================================================
-- نظام إدارة المدرسة — مخطط SaaS متعدد المستأجرين (Supabase)
-- يشغّله deploy_new_saas.py تلقائيًا بعد إنشاء المشروع.
-- آمن للتكرار: كل الأوامر IF NOT EXISTS / OR REPLACE.
-- ============================================================

create extension if not exists pgcrypto;

-- ------------------------------------------------------------
-- 1) المدارس والفروع
-- ------------------------------------------------------------
create table if not exists public.schools (
    id uuid primary key default gen_random_uuid(),
    name text not null,
    slug text not null unique,
    region text,
    logo_url text,
    logo_locked boolean not null default true,
    is_active boolean not null default true,
    created_at timestamptz not null default now()
);

create table if not exists public.branches (
    id uuid primary key default gen_random_uuid(),
    school_id uuid not null references public.schools(id) on delete cascade,
    name text not null,
    code text not null,
    city text,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    unique (school_id, code)
);
create index if not exists idx_branches_school on public.branches(school_id);

-- ------------------------------------------------------------
-- 2) مستخدمو النظام (مرتبطون بـ auth.users)
--    super_admin: كل المدارس | school_admin: مدرسة | branch_manager: فرع
-- ------------------------------------------------------------
create table if not exists public.school_users (
    id uuid primary key references auth.users(id) on delete cascade,
    school_id uuid references public.schools(id) on delete cascade,
    branch_id uuid references public.branches(id) on delete set null,
    username text not null unique,
    email text not null unique,
    full_name text not null,
    role text not null default 'accountant'
        check (role in ('super_admin', 'school_admin', 'branch_manager', 'accountant', 'viewer')),
    is_active boolean not null default true,
    created_at timestamptz not null default now()
);
create index if not exists idx_school_users_school on public.school_users(school_id, branch_id);

-- ------------------------------------------------------------
-- 3) الطلاب والأقساط والمدفوعات (بيانات كل فرع)
-- ------------------------------------------------------------
create table if not exists public.students (
    id uuid primary key default gen_random_uuid(),
    school_id uuid not null references public.schools(id) on delete cascade,
    branch_id uuid not null references public.branches(id) on delete cascade,
    student_no text not null,
    full_name text not null,
    gender text check (gender in ('male', 'female')),
    class_name text,
    section_name text,
    guardian_name text,
    guardian_phone text,
    status text not null default 'active'
        check (status in ('active', 'suspended', 'withdrawn', 'graduated')),
    enrollment_date date not null default current_date,
    created_at timestamptz not null default now(),
    unique (school_id, student_no)
);
create index if not exists idx_students_branch on public.students(branch_id, status);
create index if not exists idx_students_name on public.students(school_id, full_name);

create table if not exists public.installments (
    id uuid primary key default gen_random_uuid(),
    school_id uuid not null references public.schools(id) on delete cascade,
    branch_id uuid not null references public.branches(id) on delete cascade,
    student_id uuid not null references public.students(id) on delete cascade,
    title text not null,
    due_date date not null,
    amount numeric(14, 2) not null check (amount >= 0),
    paid_amount numeric(14, 2) not null default 0 check (paid_amount >= 0),
    status text not null default 'unpaid'
        check (status in ('unpaid', 'partial', 'paid', 'exempt', 'cancelled')),
    created_at timestamptz not null default now()
);
create index if not exists idx_installments_branch on public.installments(branch_id, status);
create index if not exists idx_installments_student on public.installments(student_id);

create table if not exists public.payments (
    id uuid primary key default gen_random_uuid(),
    school_id uuid not null references public.schools(id) on delete cascade,
    branch_id uuid not null references public.branches(id) on delete cascade,
    student_id uuid references public.students(id) on delete set null,
    installment_id uuid references public.installments(id) on delete set null,
    receipt_no text not null,
    amount numeric(14, 2) not null check (amount > 0),
    method text not null default 'cash' check (method in ('cash', 'bank')),
    payment_date date not null default current_date,
    is_cancelled boolean not null default false,
    created_by uuid references public.school_users(id) on delete set null,
    created_at timestamptz not null default now(),
    unique (school_id, receipt_no)
);
create index if not exists idx_payments_branch on public.payments(branch_id, payment_date);
create index if not exists idx_payments_installment on public.payments(installment_id);

-- ------------------------------------------------------------
-- 4) لوحة الفروع: أرصدة مجمّعة تُقرأ بسرعة
-- ------------------------------------------------------------
create or replace view public.branch_dashboard
with (security_invoker = true) as
select
    b.id            as branch_id,
    b.school_id     as school_id,
    b.name          as branch_name,
    b.city          as city,
    b.code          as code,
    (select count(*) from public.students s
      where s.branch_id = b.id and s.status = 'active')            as total_students,
    coalesce((select sum(i.amount) from public.installments i
      where i.branch_id = b.id and i.status <> 'cancelled'), 0)     as total_fees,
    coalesce((select sum(i.paid_amount) from public.installments i
      where i.branch_id = b.id and i.status <> 'cancelled'), 0)     as total_paid,
    coalesce((select sum(i.amount - i.paid_amount) from public.installments i
      where i.branch_id = b.id and i.status in ('unpaid', 'partial')), 0) as outstanding
from public.branches b;

-- ------------------------------------------------------------
-- 5) دوال RLS: قراءة هوية المستخدم من رمز JWT
-- ------------------------------------------------------------
create or replace function public.jwt_role() returns text
language sql stable as $$
    select coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '')
$$;

create or replace function public.jwt_school_id() returns uuid
language sql stable as $$
    select nullif(auth.jwt() -> 'app_metadata' ->> 'school_id', '')::uuid
$$;

create or replace function public.jwt_branch_id() returns uuid
language sql stable as $$
    select nullif(auth.jwt() -> 'app_metadata' ->> 'branch_id', '')::uuid
$$;

-- ------------------------------------------------------------
-- 6) تفعيل RLS وسياسات العزل
--    anon: لا وصول. authenticated: حسب المدرسة والفرع.
-- ------------------------------------------------------------
alter table public.schools enable row level security;
alter table public.branches enable row level security;
alter table public.school_users enable row level security;
alter table public.students enable row level security;
alter table public.installments enable row level security;
alter table public.payments enable row level security;

drop policy if exists schools_read on public.schools;
create policy schools_read on public.schools
    for select to authenticated
    using (public.jwt_role() = 'super_admin' or id = public.jwt_school_id());

drop policy if exists branches_read on public.branches;
create policy branches_read on public.branches
    for select to authenticated
    using (
        public.jwt_role() = 'super_admin'
        or (school_id = public.jwt_school_id()
            and (public.jwt_role() = 'school_admin' or id = public.jwt_branch_id()))
    );

drop policy if exists school_users_self on public.school_users;
create policy school_users_self on public.school_users
    for select to authenticated
    using (
        id = auth.uid()
        or public.jwt_role() = 'super_admin'
        or (school_id = public.jwt_school_id() and public.jwt_role() = 'school_admin')
    );

drop policy if exists students_tenant on public.students;
create policy students_tenant on public.students
    for all to authenticated
    using (
        public.jwt_role() = 'super_admin'
        or (school_id = public.jwt_school_id()
            and (public.jwt_role() = 'school_admin' or branch_id = public.jwt_branch_id()))
    )
    with check (
        public.jwt_role() = 'super_admin'
        or (school_id = public.jwt_school_id()
            and (public.jwt_role() = 'school_admin' or branch_id = public.jwt_branch_id()))
    );

drop policy if exists installments_tenant on public.installments;
create policy installments_tenant on public.installments
    for all to authenticated
    using (
        public.jwt_role() = 'super_admin'
        or (school_id = public.jwt_school_id()
            and (public.jwt_role() = 'school_admin' or branch_id = public.jwt_branch_id()))
    )
    with check (
        public.jwt_role() = 'super_admin'
        or (school_id = public.jwt_school_id()
            and (public.jwt_role() = 'school_admin' or branch_id = public.jwt_branch_id()))
    );

drop policy if exists payments_tenant on public.payments;
create policy payments_tenant on public.payments
    for all to authenticated
    using (
        public.jwt_role() = 'super_admin'
        or (school_id = public.jwt_school_id()
            and (public.jwt_role() = 'school_admin' or branch_id = public.jwt_branch_id()))
    )
    with check (
        public.jwt_role() = 'super_admin'
        or (school_id = public.jwt_school_id()
            and (public.jwt_role() = 'school_admin' or branch_id = public.jwt_branch_id()))
    );

-- منع الوصول المباشر بمفتاح anon (الخادم يستخدم مفتاح الخدمة فقط)
revoke all on public.schools, public.branches, public.school_users,
    public.students, public.installments, public.payments from anon;
revoke all on public.branch_dashboard from anon;

-- ------------------------------------------------------------
-- 7) حاوية الشعارات (عامة للقراءة، الكتابة عبر مفتاح الخدمة)
-- ------------------------------------------------------------
insert into storage.buckets (id, name, public)
values ('school-logos', 'school-logos', true)
on conflict (id) do nothing;

-- ------------------------------------------------------------
-- 8) البيانات الأساسية: حساب Super Admin في profiles
--    (يُنشأ مستخدم Auth من deploy_new_saas.py أو من app.py عند أول تشغيل)
-- ------------------------------------------------------------
create or replace function public.ensure_super_admin()
returns uuid language plpgsql security definer as $$
declare
    admin_id uuid;
begin
    select id into admin_id from auth.users where email = 'admin@school-saas.local' limit 1;
    if admin_id is null then
        return null;
    end if;

    insert into public.school_users (id, school_id, branch_id, username, email, full_name, role)
    values (admin_id, null, null, 'admin', 'admin@school-saas.local', 'مدير النظام', 'super_admin')
    on conflict (id) do update set role = 'super_admin';

    update auth.users
       set raw_app_meta_data = coalesce(raw_app_meta_data, '{}'::jsonb)
           || jsonb_build_object('role', 'super_admin')
     where id = admin_id;

    return admin_id;
end;
$$;

select public.ensure_super_admin();
