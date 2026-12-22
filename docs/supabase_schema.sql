-- DermAssist AI — Supabase Cloud Database & Storage Schema
-- Run this in your Supabase Project Dashboard -> SQL Editor

-- 1. Create Scans Table
CREATE TABLE IF NOT EXISTS public.scans (
    id UUID PRIMARY KEY,
    image_url TEXT NOT NULL,
    heatmap_url TEXT,
    predicted_class TEXT NOT NULL,
    raw_confidence FLOAT NOT NULL,
    calibrated_confidence FLOAT NOT NULL,
    temperature FLOAT NOT NULL,
    uncertainty_score FLOAT NOT NULL,
    risk_level TEXT NOT NULL,
    gemini_summary TEXT,
    feedback TEXT,
    created_at TIMESTAMPTZ DEFAULT TIMEZONE('utc', NOW())
);

-- 2. Indexes for fast retrieval
CREATE INDEX IF NOT EXISTS idx_scans_created_at ON public.scans (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_scans_predicted_class ON public.scans (predicted_class);

-- 3. Row Level Security (RLS) - User-Scoped Append-Only Policy
ALTER TABLE public.scans ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_scans_user_id ON public.scans (user_id);

ALTER TABLE public.scans ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.scans FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Allow public read access to scans" ON public.scans;
DROP POLICY IF EXISTS "Allow authenticated users to read own scans" ON public.scans;
CREATE POLICY "Allow authenticated users to read own scans" ON public.scans
    FOR SELECT TO authenticated USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "Allow public insert to scans" ON public.scans;
DROP POLICY IF EXISTS "Allow authenticated users to insert own scans" ON public.scans;
CREATE POLICY "Allow authenticated users to insert own scans" ON public.scans
    FOR INSERT TO authenticated WITH CHECK (auth.uid() = user_id);

-- Disallow public UPDATE and DELETE on scans (immutable audit trail; only service_role can mutate)
DROP POLICY IF EXISTS "Allow public update to scans" ON public.scans;
DROP POLICY IF EXISTS "Allow public delete from scans" ON public.scans;

-- 4. Storage Bucket Setup (Hardened to verified image formats & 15MB limit)
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES ('scans', 'scans', false, 15728640, ARRAY['image/jpeg', 'image/png', 'image/webp'])
ON CONFLICT (id) DO UPDATE SET
    public = false,
    file_size_limit = 15728640,
    allowed_mime_types = ARRAY['image/jpeg', 'image/png', 'image/webp'];

DROP POLICY IF EXISTS "Allow public uploads to scans bucket" ON storage.objects;
DROP POLICY IF EXISTS "Allow service role uploads to scans bucket" ON storage.objects;
CREATE POLICY "Allow service role uploads to scans bucket" ON storage.objects
FOR INSERT TO service_role WITH CHECK (
    bucket_id = 'scans'
    AND (LOWER(storage.extension(name)) IN ('jpg', 'jpeg', 'png', 'webp'))
);

DROP POLICY IF EXISTS "Allow public view from scans bucket" ON storage.objects;
CREATE POLICY "Allow service role reads from scans bucket" ON storage.objects
FOR SELECT TO service_role USING (bucket_id = 'scans');

-- Disallow public deletion or mutation of diagnostic images
DROP POLICY IF EXISTS "Allow public delete from scans bucket" ON storage.objects;
DROP POLICY IF EXISTS "Allow public update to scans bucket" ON storage.objects;

-- 5. Longitudinal Lesion Visits Table
CREATE TABLE IF NOT EXISTS public.lesion_visits (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    visit_id TEXT UNIQUE NOT NULL,
    lesion_id TEXT NOT NULL,
    lesion_name TEXT NOT NULL,
    date TIMESTAMPTZ DEFAULT TIMEZONE('utc', NOW()),
    predicted_class TEXT NOT NULL,
    class_name TEXT NOT NULL,
    confidence FLOAT NOT NULL,
    risk_level TEXT NOT NULL,
    risk_label TEXT NOT NULL,
    image_thumb TEXT,
    llm_explanation TEXT,
    notes TEXT,
    created_at TIMESTAMPTZ DEFAULT TIMEZONE('utc', NOW())
);

CREATE INDEX IF NOT EXISTS idx_lesion_visits_lesion_id ON public.lesion_visits (lesion_id);
CREATE INDEX IF NOT EXISTS idx_lesion_visits_date ON public.lesion_visits (date DESC);
ALTER TABLE public.lesion_visits ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES auth.users(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_lesion_visits_user_id ON public.lesion_visits (user_id);

ALTER TABLE public.lesion_visits ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.lesion_visits FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "Allow public read access to lesion_visits" ON public.lesion_visits;
DROP POLICY IF EXISTS "Allow authenticated users to read own lesion_visits" ON public.lesion_visits;
CREATE POLICY "Allow authenticated users to read own lesion_visits" ON public.lesion_visits
    FOR SELECT TO authenticated USING (auth.uid() = user_id);
DROP POLICY IF EXISTS "Allow public insert to lesion_visits" ON public.lesion_visits;
DROP POLICY IF EXISTS "Allow authenticated users to insert own lesion_visits" ON public.lesion_visits;
CREATE POLICY "Allow authenticated users to insert own lesion_visits" ON public.lesion_visits
    FOR INSERT TO authenticated WITH CHECK (auth.uid() = user_id);

-- 6. Additive safety/audit migration for existing deployments
ALTER TABLE public.scans ADD COLUMN IF NOT EXISTS image_sha256 TEXT;
ALTER TABLE public.scans ADD COLUMN IF NOT EXISTS model_version TEXT;
ALTER TABLE public.scans ADD COLUMN IF NOT EXISTS head_version TEXT;
ALTER TABLE public.scans ADD COLUMN IF NOT EXISTS routing_zone TEXT;
ALTER TABLE public.scans ADD COLUMN IF NOT EXISTS inference_ms FLOAT;
ALTER TABLE public.lesion_visits ADD COLUMN IF NOT EXISTS change_detected BOOLEAN DEFAULT FALSE;
ALTER TABLE public.lesion_visits ADD COLUMN IF NOT EXISTS change_reasons JSONB DEFAULT '[]'::jsonb;
CREATE INDEX IF NOT EXISTS idx_scans_image_sha256 ON public.scans (image_sha256);
CREATE INDEX IF NOT EXISTS idx_scans_model_version ON public.scans (model_version);

-- 7. Durable User Feedback Table (append-only)
CREATE TABLE IF NOT EXISTS public.feedback (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    feedback TEXT NOT NULL,
    predicted_class TEXT NOT NULL,
    corrected_class TEXT,
    created_at TIMESTAMPTZ DEFAULT TIMEZONE('utc', NOW())
);

CREATE INDEX IF NOT EXISTS idx_feedback_created_at ON public.feedback (created_at DESC);
ALTER TABLE public.feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.feedback FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "Allow public read access to feedback" ON public.feedback;
DROP POLICY IF EXISTS "Allow service role read access to feedback" ON public.feedback;
CREATE POLICY "Allow service role read access to feedback" ON public.feedback FOR SELECT TO service_role USING (true);
DROP POLICY IF EXISTS "Allow public insert to feedback" ON public.feedback;
CREATE POLICY "Allow public insert to feedback" ON public.feedback FOR INSERT TO anon, authenticated WITH CHECK (true);
DROP POLICY IF EXISTS "Allow public update to feedback" ON public.feedback;
DROP POLICY IF EXISTS "Allow public delete from feedback" ON public.feedback;
