-- Owned disposable DB only. No general writes or application-role escalation.
DO $$
BEGIN
    IF current_database() <> 'base2_e2e_leads_compose' OR current_user <> 'm3_owner' THEN
        RAISE EXCEPTION 'fixture_database_scope';
    END IF;
END $$;
CREATE ROLE m3_preview_ro LOGIN PASSWORD '__READ_PASS__';
GRANT CONNECT ON DATABASE base2_e2e_leads_compose TO m3_preview_ro;
GRANT USAGE ON SCHEMA public TO m3_preview_ro;
GRANT SELECT (tenant_id) ON api_identity_organizations TO m3_preview_ro;
GRANT SELECT (adapter, attempts, delivered_at, status, submission_id)
    ON sitecontent_formdeliveryoutbox TO m3_preview_ro;
GRANT SELECT (to_email) ON api_email_outbox TO m3_preview_ro;
