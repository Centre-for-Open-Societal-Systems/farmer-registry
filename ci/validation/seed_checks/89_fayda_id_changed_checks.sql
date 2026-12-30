-- Exercise the Fayda ID change trigger against both seeded farmer tables.
-- The transaction is rolled back so these synthetic records cannot survive the check.
BEGIN;

DO $$
DECLARE
  t text;
  base_id text;
  got_response text;
  got_status text;
  got_remark text;
  got_validated boolean;
  got_fan text;
  got_rid text;
BEGIN
  FOREACH t IN ARRAY ARRAY['g2p_register_farmers', 'g2p_intake_form_farmers'] LOOP
    base_id := 'seed-fayda-' || t;
    IF t = 'g2p_register_farmers' THEN
      EXECUTE format('INSERT INTO public.%I (internal_record_id, created_by, created_at, last_approved_at, last_approved_by, record_status, foundational_id, fayda_validated, fayda_response, enrichment_status, enrichment_remark) VALUES (%L, %L, now(), now(), %L, %L, %L, true, %L, %L, %L)',
                     t, base_id || '-removed', 'seed-check', 'seed-check', 'ACTIVE', '1111111111111111', 'PROCESSED', 'COMPLETED', 'Fayda: verified');
    ELSE
      EXECUTE format('INSERT INTO public.%I (internal_record_id, submission_id, created_by, created_at, last_approved_at, last_approved_by, record_status, foundational_id, fayda_validated, fayda_response, enrichment_status, enrichment_remark) VALUES (%L, %L::uuid, %L, now(), now(), %L, %L, %L, true, %L, %L, %L)',
                     t, base_id || '-removed', '11111111-1111-4111-8111-111111111111', 'seed-check', 'seed-check', 'ACTIVE', '1111111111111111', 'PROCESSED', 'COMPLETED', 'Fayda: verified');
    END IF;
    EXECUTE format('UPDATE public.%I SET foundational_id = NULL WHERE internal_record_id = %L', t, base_id || '-removed');
    EXECUTE format('SELECT fayda_response, enrichment_status, enrichment_remark, fayda_validated FROM public.%I WHERE internal_record_id = %L', t, base_id || '-removed')
      INTO got_response, got_status, got_remark, got_validated;
    IF got_response IS NOT NULL OR got_status IS NOT NULL OR got_remark <> 'Fayda: no ID to check' OR got_validated IS NOT NULL THEN
      RAISE EXCEPTION '%: removing the last Fayda ID did not clear the status', t;
    END IF;

    -- A draft can save a nonempty ID and then clear it in a later write.
    IF t = 'g2p_register_farmers' THEN
      EXECUTE format('INSERT INTO public.%I (internal_record_id, created_by, created_at, last_approved_at, last_approved_by, record_status, enrichment_remark) VALUES (%L, %L, now(), now(), %L, %L, %L)', t, base_id || '-draft', 'seed-check', 'seed-check', 'ACTIVE', 'Fayda: no ID to check');
    ELSE
      EXECUTE format('INSERT INTO public.%I (internal_record_id, submission_id, created_by, created_at, last_approved_at, last_approved_by, record_status, enrichment_remark) VALUES (%L, %L::uuid, %L, now(), now(), %L, %L, %L)', t, base_id || '-draft', '11111111-1111-4111-8111-111111111112', 'seed-check', 'seed-check', 'ACTIVE', 'Fayda: no ID to check');
    END IF;
    EXECUTE format('UPDATE public.%I SET foundational_id = %L WHERE internal_record_id = %L', t, '2222222222222222', base_id || '-draft');
    EXECUTE format('UPDATE public.%I SET foundational_id = NULL WHERE internal_record_id = %L', t, base_id || '-draft');
    EXECUTE format('SELECT fayda_response, enrichment_status, enrichment_remark FROM public.%I WHERE internal_record_id = %L', t, base_id || '-draft')
      INTO got_response, got_status, got_remark;
    IF got_response IS NOT NULL OR got_status IS NOT NULL OR got_remark <> 'Fayda: no ID to check' THEN
      RAISE EXCEPTION '%: typing and removing a draft ID left a changed status', t;
    END IF;

    -- A RID alone is an ID and must trigger the recheck path when it changes.
    IF t = 'g2p_register_farmers' THEN
      EXECUTE format('INSERT INTO public.%I (internal_record_id, created_by, created_at, last_approved_at, last_approved_by, record_status, rid, fayda_validated, fayda_response, enrichment_status) VALUES (%L, %L, now(), now(), %L, %L, %L, true, %L, %L)', t, base_id || '-rid', 'seed-check', 'seed-check', 'ACTIVE', '11111111111111111111111111111', 'PROCESSED', 'COMPLETED');
    ELSE
      EXECUTE format('INSERT INTO public.%I (internal_record_id, submission_id, created_by, created_at, last_approved_at, last_approved_by, record_status, rid, fayda_validated, fayda_response, enrichment_status) VALUES (%L, %L::uuid, %L, now(), now(), %L, %L, %L, true, %L, %L)', t, base_id || '-rid', '11111111-1111-4111-8111-111111111113', 'seed-check', 'seed-check', 'ACTIVE', '11111111111111111111111111111', 'PROCESSED', 'COMPLETED');
    END IF;
    EXECUTE format('UPDATE public.%I SET rid = %L WHERE internal_record_id = %L', t, '22222222222222222222222222222', base_id || '-rid');
    EXECUTE format('SELECT fayda_response, enrichment_status, rid FROM public.%I WHERE internal_record_id = %L', t, base_id || '-rid') INTO got_response, got_status, got_rid;
    IF got_response <> 'ID_CHANGED' OR got_status <> 'PENDING' OR got_rid <> '22222222222222222222222222222' THEN
      RAISE EXCEPTION '%: changing the only RID did not request a recheck', t;
    END IF;

    -- FAN changes also request a recheck.
    IF t = 'g2p_register_farmers' THEN
      EXECUTE format('INSERT INTO public.%I (internal_record_id, created_by, created_at, last_approved_at, last_approved_by, record_status, foundational_id, fayda_validated, fayda_response) VALUES (%L, %L, now(), now(), %L, %L, %L, true, %L)', t, base_id || '-fan', 'seed-check', 'seed-check', 'ACTIVE', '3333333333333333', 'PROCESSED');
    ELSE
      EXECUTE format('INSERT INTO public.%I (internal_record_id, submission_id, created_by, created_at, last_approved_at, last_approved_by, record_status, foundational_id, fayda_validated, fayda_response) VALUES (%L, %L::uuid, %L, now(), now(), %L, %L, %L, true, %L)', t, base_id || '-fan', '11111111-1111-4111-8111-111111111114', 'seed-check', 'seed-check', 'ACTIVE', '3333333333333333', 'PROCESSED');
    END IF;
    EXECUTE format('UPDATE public.%I SET foundational_id = %L WHERE internal_record_id = %L', t, '4444444444444444', base_id || '-fan');
    EXECUTE format('SELECT fayda_response, enrichment_status, foundational_id FROM public.%I WHERE internal_record_id = %L', t, base_id || '-fan') INTO got_response, got_status, got_fan;
    IF got_response <> 'ID_CHANGED' OR got_status <> 'PENDING' OR got_fan <> '4444444444444444' THEN
      RAISE EXCEPTION '%: changing FAN did not request a recheck', t;
    END IF;

    -- Saving blank and then NULL on a new farmer must leave the no-ID state alone.
    IF t = 'g2p_register_farmers' THEN
      EXECUTE format('INSERT INTO public.%I (internal_record_id, created_by, created_at, last_approved_at, last_approved_by, record_status, enrichment_remark) VALUES (%L, %L, now(), now(), %L, %L, %L)', t, base_id || '-empty', 'seed-check', 'seed-check', 'ACTIVE', 'Fayda: no ID to check');
    ELSE
      EXECUTE format('INSERT INTO public.%I (internal_record_id, submission_id, created_by, created_at, last_approved_at, last_approved_by, record_status, enrichment_remark) VALUES (%L, %L::uuid, %L, now(), now(), %L, %L, %L)', t, base_id || '-empty', '11111111-1111-4111-8111-111111111115', 'seed-check', 'seed-check', 'ACTIVE', 'Fayda: no ID to check');
    END IF;
    EXECUTE format('UPDATE public.%I SET foundational_id = %L WHERE internal_record_id = %L', t, '', base_id || '-empty');
    EXECUTE format('UPDATE public.%I SET foundational_id = NULL WHERE internal_record_id = %L', t, base_id || '-empty');
    EXECUTE format('SELECT fayda_response, enrichment_status, enrichment_remark FROM public.%I WHERE internal_record_id = %L', t, base_id || '-empty') INTO got_response, got_status, got_remark;
    IF got_response IS NOT NULL OR got_status IS NOT NULL OR got_remark <> 'Fayda: no ID to check' THEN
      RAISE EXCEPTION '%: blank/NULL saves created a Fayda status for a farmer without an ID', t;
    END IF;
  END LOOP;
END $$;

ROLLBACK;
