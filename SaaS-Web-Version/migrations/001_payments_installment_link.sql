-- ربط الدفعة بالقسط الذي دُفعت عليه (بدل التخمين عند الإلغاء)
-- آمن للتكرار.
alter table public.payments
    add column if not exists installment_id uuid
    references public.installments(id) on delete set null;

create index if not exists idx_payments_installment on public.payments(installment_id);
