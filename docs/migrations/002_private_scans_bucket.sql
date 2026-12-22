-- ==============================================================================
-- DermAssist AI — make the scans bucket private
--
-- Why: the bucket was created with public = true, so anyone holding an object
-- URL could download a patient's skin photo with no key and no login. Verified
-- live before this migration: an unauthenticated GET of a real object returned
-- 200 and 761,882 bytes of valid PNG.
--
-- The API now stores an object path in scans.image_url / scans.heatmap_url and
-- mints a short-lived signed URL on read, so images keep working for the app
-- while staying unreadable to anyone else.
--
-- Reversible: set public = true and re-create the anon policies below.
-- Run once, in the Supabase SQL editor.
-- ==============================================================================

-- 1. Stop anonymous and authenticated clients from reading or writing objects.
DROP POLICY IF EXISTS "Allow public uploads to scans bucket" ON storage.objects;
DROP POLICY IF EXISTS "Allow public view from scans bucket" ON storage.objects;

-- 2. Only the service role, which the API uses, may touch the bucket.
DROP POLICY IF EXISTS "Allow service role uploads to scans bucket" ON storage.objects;
CREATE POLICY "Allow service role uploads to scans bucket" ON storage.objects
    FOR INSERT TO service_role WITH CHECK (bucket_id = 'scans');

DROP POLICY IF EXISTS "Allow service role reads from scans bucket" ON storage.objects;
CREATE POLICY "Allow service role reads from scans bucket" ON storage.objects
    FOR SELECT TO service_role USING (bucket_id = 'scans');

-- 3. Flip the bucket itself to private.
UPDATE storage.buckets SET public = false WHERE id = 'scans';

-- 4. Verification. Expect public = false.
SELECT id, public, file_size_limit FROM storage.buckets WHERE id = 'scans';
-- Both halves matter: an INSERT policy keeps its predicate in with_check, so
-- filtering on qual alone silently hides it and makes the output look wrong.
SELECT policyname, roles, cmd, qual, with_check FROM pg_policies
WHERE schemaname = 'storage' AND tablename = 'objects'
  AND (qual LIKE '%scans%' OR with_check LIKE '%scans%');
