ALTER TABLE public.orders
    ADD COLUMN IF NOT EXISTS assignee_id VARCHAR(36) NULL;

ALTER TABLE public.orders
    ADD COLUMN IF NOT EXISTS shipped_at TIMESTAMPTZ NULL;

ALTER TABLE public.orders
    ADD COLUMN IF NOT EXISTS payment_trigger_status VARCHAR(32) NOT NULL DEFAULT 'delivered';

CREATE TABLE IF NOT EXISTS public.order_history (
    id SERIAL PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES public.orders(id) ON DELETE CASCADE,
    user_id VARCHAR(36) NULL,
    action VARCHAR(64) NOT NULL,
    details TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_order_history_order_id ON public.order_history(order_id);
CREATE INDEX IF NOT EXISTS idx_orders_assignee_id ON public.orders(assignee_id);
