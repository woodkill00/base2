-- Synthetic schema-shaped projection of Django 0036 at Git blob
-- 2ae183911837816a75cf30ef75ed5d2a23f0dbe5 (fields, keys, checks and index).
-- No claim of RLS, ORM defaults, engine app users, or full migrations.
CREATE TABLE public.sitecontent_sitewizardattempt (
 id uuid PRIMARY KEY,
 request_id uuid NOT NULL,
 actor_id uuid NOT NULL,
 profile_id varchar(63) NOT NULL UNIQUE,
 request_digest varchar(64) NOT NULL,
 source_commit varchar(40) NOT NULL,
 runner_input jsonb NOT NULL,
 status varchar(16) NOT NULL,
 revision integer NOT NULL,
 created_at timestamptz NOT NULL,
 updated_at timestamptz NOT NULL,
 expires_at timestamptz NOT NULL,
 site_id varchar(63) NOT NULL,
 CONSTRAINT site_wizard_request_scope_uq UNIQUE (site_id,actor_id,request_id),
 CONSTRAINT site_wizard_revision_positive_ck CHECK (revision >= 1),
 CONSTRAINT site_wizard_status_ck CHECK (status IN ('queued','generating','generated','failed','canceled','expired')),
 CONSTRAINT site_wizard_expiry_order_ck CHECK (expires_at>created_at)
);
CREATE INDEX site_wizard_actor_queue_idx ON public.sitecontent_sitewizardattempt
 (site_id,actor_id,status,expires_at);
