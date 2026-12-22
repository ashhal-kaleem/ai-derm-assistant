-- ==============================================================================
-- DermAssist AI — Sovereign Database Security Lockdown Script
-- Run this script in the Supabase SQL Editor to enforce strict RLS lockdown.
-- ==============================================================================

-- 1. Enforce Row Level Security (RLS) on all public tables
ALTER TABLE IF EXISTS public.scans ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.scans FORCE ROW LEVEL SECURITY;

ALTER TABLE IF EXISTS public.lesion_visits ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.lesion_visits FORCE ROW LEVEL SECURITY;

ALTER TABLE IF EXISTS public.feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE IF EXISTS public.feedback FORCE ROW LEVEL SECURITY;

-- 2. Drop dangerous public update and delete policies
DROP POLICY IF EXISTS "Allow public update to scans" ON public.scans;
DROP POLICY IF EXISTS "Allow public delete from scans" ON public.scans;
DROP POLICY IF EXISTS "Allow public update to lesion_visits" ON public.lesion_visits;
DROP POLICY IF EXISTS "Allow public delete from lesion_visits" ON public.lesion_visits;
DROP POLICY IF EXISTS "Allow public update to feedback" ON public.feedback;
DROP POLICY IF EXISTS "Allow public delete from feedback" ON public.feedback;

ALTER TABLE IF EXISTS public.scans ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE;
ALTER TABLE IF EXISTS public.lesion_visits ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE;

-- 3. Verify / Recreate explicit user-scoped append-only policies (auth.uid() = user_id)
DROP POLICY IF EXISTS "Allow public read access to scans" ON public.scans;
DROP POLICY IF EXISTS "Allow authenticated users to read own scans" ON public.scans;
CREATE POLICY "Allow authenticated users to read own scans" ON public.scans
    FOR SELECT TO authenticated USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "Allow public insert to scans" ON public.scans;
DROP POLICY IF EXISTS "Allow authenticated users to insert own scans" ON public.scans;
CREATE POLICY "Allow authenticated users to insert own scans" ON public.scans
    FOR INSERT TO authenticated WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "Allow public read access to lesion_visits" ON public.lesion_visits;
DROP POLICY IF EXISTS "Allow authenticated users to read own lesion_visits" ON public.lesion_visits;
CREATE POLICY "Allow authenticated users to read own lesion_visits" ON public.lesion_visits
    FOR SELECT TO authenticated USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "Allow public insert to lesion_visits" ON public.lesion_visits;
DROP POLICY IF EXISTS "Allow authenticated users to insert own lesion_visits" ON public.lesion_visits;
CREATE POLICY "Allow authenticated users to insert own lesion_visits" ON public.lesion_visits
    FOR INSERT TO authenticated WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "Allow public read access to feedback" ON public.feedback;
DROP POLICY IF EXISTS "Allow service role read access to feedback" ON public.feedback;
CREATE POLICY "Allow service role read access to feedback" ON public.feedback
    FOR SELECT TO service_role USING (true);

-- 4. Revoke destructive DDL / DML permissions from anon & authenticated roles
REVOKE TRUNCATE, DELETE, UPDATE ON public.scans FROM anon;
REVOKE TRUNCATE, DELETE, UPDATE ON public.lesion_visits FROM anon;

-- 5. Harden storage.objects bucket permissions
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
-- public = false: a public bucket serves any object to anyone holding the URL.
-- See docs/migrations/002_private_scans_bucket.sql for the full rationale.
VALUES ('scans', 'scans', false, 15728640, ARRAY['image/jpeg', 'image/png', 'image/webp'])
ON CONFLICT (id) DO UPDATE SET
    public = false,
    file_size_limit = 15728640,
    allowed_mime_types = ARRAY['image/jpeg', 'image/png', 'image/webp'];

DROP POLICY IF EXISTS "Allow public uploads to scans bucket" ON storage.objects;
CREATE POLICY "Allow public uploads to scans bucket" ON storage.objects
    FOR INSERT TO service_role WITH CHECK (
        bucket_id = 'scans'
        AND (LOWER(storage.extension(name)) IN ('jpg', 'jpeg', 'png', 'webp'))
    );

DROP POLICY IF EXISTS "Allow public view from scans bucket" ON storage.objects;
CREATE POLICY "Allow public view from scans bucket" ON storage.objects
    FOR SELECT TO service_role USING (bucket_id = 'scans');

DROP POLICY IF EXISTS "Allow public update to scans bucket" ON storage.objects;
DROP POLICY IF EXISTS "Allow public delete from scans bucket" ON storage.objects;
REVOKE DELETE, UPDATE ON storage.objects FROM anon;

-- 6. Verification query to confirm RLS status
SELECT tablename, rowsecurity, hasindexes
FROM pg_tables
WHERE schemaname = 'public' AND tablename IN ('scans', 'lesion_visits');
