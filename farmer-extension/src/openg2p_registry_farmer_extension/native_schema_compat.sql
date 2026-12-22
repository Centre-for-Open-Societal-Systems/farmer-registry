-- Additive compatibility for existing legacy OAN (Gen1) databases, through OAN's native
-- extension migration hook. Existing values, identifiers and checkpoints stay.
DO $native_compat$
DECLARE prefix text; total text; child text; size text;
BEGIN
  IF to_regclass('public.outgoing_topics') IS NOT NULL THEN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
        WHERE table_schema='public' AND table_name='outgoing_topics' AND column_name='topic_type') THEN
      -- Legacy topics were register-scoped. Refuse ambiguous source rows rather
      -- than inventing a partner-topic classification.
      IF EXISTS (SELECT 1 FROM public.outgoing_topics WHERE register_id IS NULL) THEN
        RAISE EXCEPTION 'Legacy outgoing topics require an explicit register/partner migration';
      END IF;
      -- A column default fills old tuples without firing row-update triggers.
      ALTER TABLE public.outgoing_topics ADD COLUMN IF NOT EXISTS topic_type varchar NOT NULL DEFAULT 'REGISTER';
      ALTER TABLE public.outgoing_topics ALTER COLUMN topic_type DROP DEFAULT;
    END IF;
    ALTER TABLE public.outgoing_topics ADD COLUMN IF NOT EXISTS partner_id varchar;
  END IF;
  FOREACH prefix IN ARRAY ARRAY['g2p_register_', 'g2p_register_history_', 'g2p_intake_form_'] LOOP
    IF to_regclass('public.' || prefix || 'households') IS NOT NULL THEN
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS number_of_elderly_members integer', prefix || 'households');
    END IF;
    IF to_regclass('public.' || prefix || 'household_members') IS NOT NULL THEN
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS is_head boolean', prefix || 'household_members');
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS relationship_to_the_head varchar', prefix || 'household_members');
    END IF;
    IF to_regclass('public.' || prefix || 'farmers') IS NOT NULL THEN
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS psut varchar(100)', prefix || 'farmers');
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS odk_member_id varchar', prefix || 'farmers');
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS rid_validated boolean', prefix || 'farmers');
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS fin_validated boolean', prefix || 'farmers');
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS fin_response varchar', prefix || 'farmers');
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS rid_response varchar', prefix || 'farmers');
    END IF;
    IF to_regclass('public.' || prefix || 'lands') IS NOT NULL THEN
      EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS nrlais_response text', prefix || 'lands');
    END IF;
    -- Land sizes and a farmer's land totals are floats (double precision,
    -- register_domain/fields.py and models/land.py). They were numeric(16,6) and
    -- numeric(16,2), which refused sizes of 10^10 ha and more from earlier systems.
    -- The values stay as they are; only a numeric column is changed, once.
    FOREACH total IN ARRAY ARRAY['total_land_area', 'total_land_owned_area', 'total_land_rent_area',
                                 'total_land_crop_sharing_area'] LOOP
      IF EXISTS (SELECT 1 FROM information_schema.columns
          WHERE table_schema='public' AND table_name=prefix || 'farmers' AND column_name=total
            AND data_type = 'numeric') THEN
        EXECUTE format('ALTER TABLE public.%I ALTER COLUMN %I TYPE double precision USING %I::double precision',
                       prefix || 'farmers', total, total);
      END IF;
    END LOOP;
    FOREACH size IN ARRAY ARRAY['land_size', 'area_in_hectare'] LOOP
      IF EXISTS (SELECT 1 FROM information_schema.columns
          WHERE table_schema='public' AND table_name=prefix || 'lands' AND column_name=size
            AND data_type = 'numeric') THEN
        IF size = 'land_size' THEN
          -- Views on land_size (the register's, the intake form's) block a change of its type. Each is made
          -- again: land_candidates.sql right after this hook, the reporting views by
          -- their post-upgrade job (reporting_views.sql), in this order of dependency.
          DROP VIEW IF EXISTS public.fr_rpt_farmer_main_crop;
          DROP MATERIALIZED VIEW IF EXISTS public.fr_rpt_farmer;
          DROP MATERIALIZED VIEW IF EXISTS public.fr_rpt_land;
          DROP VIEW IF EXISTS public.oan_land_enrichment_candidates;
        END IF;
        EXECUTE format('ALTER TABLE public.%I ALTER COLUMN %I TYPE double precision USING %I::double precision',
                       prefix || 'lands', size, size);
      END IF;
    END LOOP;
    -- What the officer types when a dropdown's Other is chosen (fields.py), as table.column.
    FOREACH child IN ARRAY ARRAY[
      'farmers.relationship_to_head_other', 'farmers.gender_other', 'farmer_phones.phone_type_other',
      'farmers.farming_type_other', 'farmers.marital_status_other', 'farmers.education_level_other',
      'farmers.commodities_past_two_years_other', 'farmers.livestock_types_owned_other',
      'membership_details.primary_commodity_other', 'membership_details.farmer_cluster_role_other',
      'lands.land_ownership_type_other', 'lands.farming_type_other', 'crops.commodity_other', 'crops.season_other',
      'crops.disease_type_other', 'crops.water_sources_other', 'livestocks.livestock_type_other',
      'livestocks.water_sources_other', 'livestocks.livestock_system_other', 'livestocks.season_other',
      'livestocks.disease_type_other', 'household_members.prefix_other',
      'household_members.relationship_to_the_head_other', 'household_members.gender_other',
      'farm_inputs.machinery_types_other', 'farm_inputs.finance_access_types_other',
      'farm_inputs.water_sources_other', 'farm_inputs.irrigation_type_other',
      'farm_inputs.livestock_water_sources_other'] LOOP
      IF to_regclass('public.' || prefix || split_part(child, '.', 1)) IS NOT NULL THEN
        EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS %I varchar',
                       prefix || split_part(child, '.', 1), split_part(child, '.', 2));
      END IF;
    END LOOP;
    FOREACH child IN ARRAY ARRAY['crops', 'livestocks'] LOOP
      IF EXISTS (SELECT 1 FROM information_schema.columns
          WHERE table_schema='public' AND table_name=prefix || child AND column_name='disease_type'
            AND data_type IN ('character varying', 'text')) THEN
        EXECUTE format($ddl$
          ALTER TABLE public.%I ALTER COLUMN disease_type TYPE json USING
            CASE WHEN nullif(btrim(disease_type), '') IS NULL THEN NULL
                 ELSE to_json(regexp_split_to_array(btrim(disease_type), '\s*,\s*')) END
        $ddl$, prefix || child);
      END IF;
    END LOOP;
  END LOOP;
  -- Partners find a farmer by the Fayda registration ID (DCI type RID, helm values
  -- REGISTRY_PARTNER_API_DCI_ID_TYPE_COLUMNS), an exact match on rid. Most farmers have none,
  -- so only rows with one are indexed; the search's rid = value uses the partial index.
  IF EXISTS (SELECT 1 FROM information_schema.columns
      WHERE table_schema='public' AND table_name='g2p_register_farmers' AND column_name='rid') THEN
    CREATE INDEX IF NOT EXISTS ix_g2p_register_farmers_rid ON public.g2p_register_farmers (rid) WHERE rid IS NOT NULL;
  END IF;
END;
$native_compat$;
