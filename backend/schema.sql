-- BTechX PostgreSQL Schema (Idempotent — matches backend/core/database.py)
-- Tables: public.users, public.deleted_users, public.user_xchat_state

CREATE TABLE IF NOT EXISTS public.users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL UNIQUE,
    phone TEXT NOT NULL DEFAULT '',
    college_name TEXT NOT NULL DEFAULT '',
    course TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '',
    google_login BOOLEAN NOT NULL DEFAULT FALSE,
    year SMALLINT DEFAULT NULL CHECK (year IS NULL OR year BETWEEN 1 AND 4),
    terms_accepted BOOLEAN NOT NULL DEFAULT FALSE,
    terms_accepted_at TIMESTAMPTZ,
    is_public BOOLEAN NOT NULL DEFAULT FALSE,
    encrypted_prefs TEXT NOT NULL DEFAULT '',
    last_login_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.users ADD COLUMN IF NOT EXISTS phone TEXT NOT NULL DEFAULT '';
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS college_name TEXT NOT NULL DEFAULT '';
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS course TEXT NOT NULL DEFAULT '';
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS branch TEXT NOT NULL DEFAULT '';
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS email_hash TEXT NOT NULL DEFAULT '';
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE public.users ALTER COLUMN year DROP NOT NULL;
ALTER TABLE public.users ALTER COLUMN year SET DEFAULT NULL;

CREATE INDEX IF NOT EXISTS idx_users_email ON public.users (LOWER(email));
CREATE INDEX IF NOT EXISTS idx_users_email_hash ON public.users (email_hash);
CREATE INDEX IF NOT EXISTS idx_users_is_public ON public.users (is_public);
CREATE UNIQUE INDEX IF NOT EXISTS uidx_users_lower_email ON public.users (LOWER(email));

CREATE TABLE IF NOT EXISTS public.deleted_users (
    id BIGSERIAL PRIMARY KEY,
    original_user_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL,
    google_login BOOLEAN NOT NULL DEFAULT FALSE,
    year SMALLINT NOT NULL DEFAULT 1,
    reason TEXT NOT NULL DEFAULT '',
    encrypted_snapshot TEXT NOT NULL DEFAULT '',
    deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    purge_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days')
);

ALTER TABLE public.deleted_users ADD COLUMN IF NOT EXISTS purge_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days');
ALTER TABLE public.deleted_users ADD COLUMN IF NOT EXISTS email_hash TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_deleted_users_email ON public.deleted_users (LOWER(email));
CREATE INDEX IF NOT EXISTS idx_deleted_users_email_hash ON public.deleted_users (email_hash);
CREATE INDEX IF NOT EXISTS idx_deleted_users_original_id ON public.deleted_users (original_user_id);
CREATE INDEX IF NOT EXISTS idx_deleted_users_purge_at ON public.deleted_users (purge_at);

CREATE TABLE IF NOT EXISTS public.user_xchat_state (
    user_id UUID PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    xchat_msg_count INTEGER NOT NULL DEFAULT 0,
    xchat_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
    xchat_chat_count INTEGER NOT NULL DEFAULT 0,
    yt_search_count INTEGER NOT NULL DEFAULT 0,
    yt_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
    encrypted_drive_token TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.user_xchat_state ADD COLUMN IF NOT EXISTS xchat_chat_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE public.user_xchat_state ADD COLUMN IF NOT EXISTS yt_search_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE public.user_xchat_state ADD COLUMN IF NOT EXISTS yt_window_start DOUBLE PRECISION NOT NULL DEFAULT 0;

ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.deleted_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_xchat_state ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS public.otp_challenges (
    challenge_id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    otp_hash TEXT NOT NULL,
    attempts SMALLINT NOT NULL DEFAULT 0,
    max_attempts SMALLINT NOT NULL DEFAULT 5,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_otp_challenges_email ON public.otp_challenges (LOWER(email));
CREATE INDEX IF NOT EXISTS idx_otp_challenges_expires_at ON public.otp_challenges (expires_at);
ALTER TABLE public.otp_challenges ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS public.email_quota_guard (
    email_hash TEXT PRIMARY KEY,
    xchat_msg_count INTEGER NOT NULL DEFAULT 0,
    xchat_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
    yt_search_count INTEGER NOT NULL DEFAULT 0,
    yt_window_start DOUBLE PRECISION NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE public.email_quota_guard ENABLE ROW LEVEL SECURITY;

CREATE TABLE IF NOT EXISTS public.research_papers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    author_user_id UUID REFERENCES public.users(id) ON DELETE SET NULL,
    author_name TEXT NOT NULL DEFAULT 'BTechX Student',
    uploaded_by_name TEXT NOT NULL DEFAULT 'BTechX Student',
    drive_file_id TEXT NOT NULL,
    file_name TEXT NOT NULL DEFAULT 'paper.pdf',
    file_size_bytes BIGINT NOT NULL DEFAULT 0,
    storage_path TEXT NOT NULL DEFAULT '',
    view_url TEXT NOT NULL DEFAULT '',
    download_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'published',
    reports_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_research_papers_status_created ON public.research_papers (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_research_papers_author_user_id ON public.research_papers (author_user_id);
CREATE UNIQUE INDEX IF NOT EXISTS uidx_research_papers_drive_file_id ON public.research_papers (drive_file_id);
ALTER TABLE public.research_papers ENABLE ROW LEVEL SECURITY;

GRANT USAGE ON SCHEMA public TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.users, public.deleted_users, public.user_xchat_state, public.otp_challenges, public.email_quota_guard, public.research_papers TO service_role;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO service_role;
