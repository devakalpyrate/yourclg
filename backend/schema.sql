-- BTechX Supabase PostgreSQL Schema
-- Run automatically or via Supabase SQL Editor

CREATE TABLE IF NOT EXISTS public.profiles (
    id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL UNIQUE,
    year SMALLINT NOT NULL DEFAULT 1 CHECK (year BETWEEN 1 AND 4),
    role TEXT NOT NULL DEFAULT 'student',
    auth_provider TEXT NOT NULL DEFAULT 'email',
    password_status TEXT NOT NULL DEFAULT 'Password Set',
    terms_accepted BOOLEAN NOT NULL DEFAULT FALSE,
    terms_accepted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.deleted_users (
    id BIGSERIAL PRIMARY KEY,
    original_user_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL,
    year SMALLINT NOT NULL DEFAULT 1,
    role TEXT NOT NULL DEFAULT 'student',
    auth_provider TEXT NOT NULL DEFAULT 'email',
    password_status TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    user_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
    deleted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_deleted_users_email ON public.deleted_users(email);
CREATE INDEX IF NOT EXISTS idx_deleted_users_original_id ON public.deleted_users(original_user_id);

CREATE TABLE IF NOT EXISTS public.user_preferences (
    user_id UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    selected_year SMALLINT NOT NULL DEFAULT 1 CHECK (selected_year BETWEEN 1 AND 4),
    theme TEXT NOT NULL DEFAULT 'dark',
    zoom_level NUMERIC(3,2) NOT NULL DEFAULT 1.00,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.user_bookmarks (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    item_type TEXT NOT NULL CHECK (item_type IN ('note', 'paper', 'article', 'video')),
    item_id TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (user_id, item_type, item_id)
);

CREATE TABLE IF NOT EXISTS public.auth_activity_logs (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID REFERENCES auth.users(id) ON DELETE SET NULL,
    email TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL CHECK (event_type IN ('signup', 'login', 'logout')),
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_user_bookmarks_user_id ON public.user_bookmarks(user_id);
CREATE INDEX IF NOT EXISTS idx_auth_activity_logs_user_id ON public.auth_activity_logs(user_id);

-- Auto-create profile & preferences when a new auth user is registered
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    meta_name TEXT;
    meta_year SMALLINT;
BEGIN
    meta_name := COALESCE(NEW.raw_user_meta_data->>'name', split_part(COALESCE(NEW.email, ''), '@', 1));
    meta_year := COALESCE((NEW.raw_user_meta_data->>'year')::SMALLINT, 1);
    IF meta_year < 1 OR meta_year > 4 THEN
        meta_year := 1;
    END IF;

    INSERT INTO public.profiles (id, name, email, year)
    VALUES (NEW.id, meta_name, COALESCE(NEW.email, ''), meta_year)
    ON CONFLICT (id) DO UPDATE
      SET name = EXCLUDED.name,
          year = EXCLUDED.year,
          updated_at = NOW();

    INSERT INTO public.user_preferences (user_id, selected_year)
    VALUES (NEW.id, meta_year)
    ON CONFLICT (user_id) DO NOTHING;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
    AFTER INSERT ON auth.users
    FOR EACH ROW EXECUTE FUNCTION public.handle_new_user();

-- Enable Row Level Security
ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_bookmarks ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.auth_activity_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.deleted_users ENABLE ROW LEVEL SECURITY;

-- Profiles policies
DROP POLICY IF EXISTS "Users can view own profile" ON public.profiles;
CREATE POLICY "Users can view own profile" ON public.profiles
    FOR SELECT USING (auth.uid() = id);

DROP POLICY IF EXISTS "Users can update own profile" ON public.profiles;
CREATE POLICY "Users can update own profile" ON public.profiles
    FOR UPDATE USING (auth.uid() = id);

DROP POLICY IF EXISTS "Users can insert own profile" ON public.profiles;
CREATE POLICY "Users can insert own profile" ON public.profiles
    FOR INSERT WITH CHECK (auth.uid() = id);

-- Preferences policies
DROP POLICY IF EXISTS "Users can manage own preferences" ON public.user_preferences;
CREATE POLICY "Users can manage own preferences" ON public.user_preferences
    FOR ALL USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);

-- Bookmarks policies
DROP POLICY IF EXISTS "Users can manage own bookmarks" ON public.user_bookmarks;
CREATE POLICY "Users can manage own bookmarks" ON public.user_bookmarks
    FOR ALL USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);

-- Activity logs policies
DROP POLICY IF EXISTS "Users can view own logs" ON public.auth_activity_logs;
CREATE POLICY "Users can view own logs" ON public.auth_activity_logs
    FOR SELECT USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "Authenticated users can insert own logs" ON public.auth_activity_logs;
CREATE POLICY "Authenticated users can insert own logs" ON public.auth_activity_logs
    FOR INSERT WITH CHECK (auth.uid() = user_id);
