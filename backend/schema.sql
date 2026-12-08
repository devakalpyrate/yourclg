-- BTechX Clean 2-Table PostgreSQL Schema
-- Drops legacy tables and keeps only: public.users & public.deleted_users

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
DROP FUNCTION IF EXISTS public.handle_new_user();
DROP TABLE IF EXISTS public.auth_activity_logs CASCADE;
DROP TABLE IF EXISTS public.user_bookmarks CASCADE;
DROP TABLE IF EXISTS public.user_preferences CASCADE;
DROP TABLE IF EXISTS public.profiles CASCADE;
DROP TABLE IF EXISTS public.deleted_users CASCADE;
DROP TABLE IF EXISTS public.users CASCADE;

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
    encrypted_prefs TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_users_email ON public.users (LOWER(email));

CREATE TABLE IF NOT EXISTS public.deleted_users (
    id BIGSERIAL PRIMARY KEY,
    original_user_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL,
    google_login BOOLEAN NOT NULL DEFAULT FALSE,
    year SMALLINT NOT NULL DEFAULT 1,
    reason TEXT NOT NULL DEFAULT '',
    encrypted_snapshot TEXT NOT NULL DEFAULT '',
    deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_deleted_users_email ON public.deleted_users (LOWER(email));
CREATE INDEX IF NOT EXISTS idx_deleted_users_original_id ON public.deleted_users (original_user_id);

-- Enable Row Level Security (accessed securely by backend)
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.deleted_users ENABLE ROW LEVEL SECURITY;
