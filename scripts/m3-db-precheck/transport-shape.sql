-- Synthetic marker subset for transport isolation; not a product schema.
CREATE TABLE api_identity_organizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL
);
CREATE TABLE api_auth_users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL
);
CREATE TABLE api_identity_memberships (
    organization_id UUID NOT NULL REFERENCES api_identity_organizations(id),
    user_id UUID NOT NULL REFERENCES api_auth_users(id),
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (organization_id,user_id)
);
CREATE TABLE api_email_outbox (to_email TEXT NOT NULL);
CREATE TABLE sitecontent_formdeliveryoutbox (
    submission_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    adapter TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts SMALLINT NOT NULL DEFAULT 0,
    delivered_at TIMESTAMPTZ
);
INSERT INTO api_identity_organizations(tenant_id,name)
    VALUES('lead-e2e-m3-a','Synthetic Lead Pilot'),
          ('lead-e2e-m3-b','Synthetic Lead Pilot');
