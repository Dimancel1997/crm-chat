CREATE TABLE IF NOT EXISTS public.messages (
    id SERIAL PRIMARY KEY,
    sender_id VARCHAR(36) NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    receiver_id VARCHAR(36) NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_sender_receiver
    ON public.messages (sender_id, receiver_id, created_at);