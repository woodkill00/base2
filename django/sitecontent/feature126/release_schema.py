"""Prepare the PostgreSQL release schema; integration assigns migration number.

Keeping this file outside migrations avoids a second migration leaf while the
feature branches are combined. The final numbered migration calls install and
uninstall using RunPython.
"""

from importlib import import_module

POINTER = "sitecontent_lcreleasepointer"
RELEASE = "sitecontent_lcrelease"
EVIDENCE = "sitecontent_lcreleaseevidence"
APPROVAL = "sitecontent_lcreleaseapproval"
REVOCATION = "sitecontent_lcreleaserevocation"
TRANSITION = "sitecontent_lcreleasetransition"
TABLES = (RELEASE, POINTER, EVIDENCE, APPROVAL, REVOCATION, TRANSITION)
TENANT = "site_id=current_setting('app.tenant_id',true)"

DDL = r"""
CREATE TABLE public.sitecontent_lcrelease (
    release_id uuid PRIMARY KEY,
    site_id varchar(63) NOT NULL CHECK (site_id ~ '^[a-z][a-z0-9-]{2,62}$'),
    base_generation bigint NOT NULL CHECK (base_generation >= 0),
    digest varchar(64) NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest)='object'
      AND pg_column_size(manifest) <= 550000),
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (site_id, release_id),
    UNIQUE (site_id, base_generation, digest)
);
CREATE TABLE public.sitecontent_lcreleasepointer (
    site_id varchar(63) PRIMARY KEY CHECK (site_id ~ '^[a-z][a-z0-9-]{2,62}$'),
    generation bigint NOT NULL DEFAULT 0 CHECK (generation >= 0),
    release_id uuid NULL,
    enabled boolean NOT NULL DEFAULT false,
    CHECK ((generation=0 AND release_id IS NULL) OR (generation>0 AND release_id IS NOT NULL)),
    FOREIGN KEY (site_id, release_id) REFERENCES public.sitecontent_lcrelease (site_id, release_id)
);
CREATE TABLE public.sitecontent_lcreleaseevidence (
    evidence_id uuid PRIMARY KEY,
    site_id varchar(63) NOT NULL,
    release_id uuid NOT NULL,
    artifact_digest varchar(64) NOT NULL CHECK (artifact_digest ~ '^[0-9a-f]{64}$'),
    sequence bigint NOT NULL CHECK (sequence > 0),
    healthy boolean NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (site_id, release_id, sequence),
    UNIQUE (site_id, release_id, artifact_digest),
    UNIQUE (site_id, evidence_id),
    UNIQUE (site_id, release_id, evidence_id),
    FOREIGN KEY (site_id, release_id) REFERENCES public.sitecontent_lcrelease (site_id, release_id)
);
CREATE TABLE public.sitecontent_lcreleaseapproval (
    approval_id uuid PRIMARY KEY,
    site_id varchar(63) NOT NULL,
    release_id uuid NOT NULL,
    expected_generation bigint NOT NULL CHECK (expected_generation >= 0),
    evidence_id uuid NOT NULL,
    mode varchar(8) NOT NULL CHECK (mode IN ('publish', 'rollback')),
    approved_by uuid NOT NULL,
    issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (site_id, approval_id),
    UNIQUE (site_id, release_id, approval_id),
    FOREIGN KEY (site_id, release_id, evidence_id) REFERENCES
      public.sitecontent_lcreleaseevidence (site_id, release_id, evidence_id)
);
CREATE TABLE public.sitecontent_lcreleaserevocation (
    site_id varchar(63) NOT NULL,
    approval_id uuid PRIMARY KEY,
    revoked_by uuid NOT NULL,
    revoked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (site_id, approval_id)
      REFERENCES public.sitecontent_lcreleaseapproval (site_id, approval_id)
);
CREATE TABLE public.sitecontent_lcreleasetransition (
    site_id varchar(63) NOT NULL,
    generation bigint NOT NULL CHECK (generation > 0),
    release_id uuid NOT NULL,
    previous_release_id uuid NULL,
    approval_id uuid NOT NULL UNIQUE,
    mode varchar(8) NOT NULL CHECK (mode IN ('publish', 'rollback')),
    activated_by uuid NOT NULL,
    activated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (site_id, generation),
    FOREIGN KEY (site_id, release_id, approval_id) REFERENCES
      public.sitecontent_lcreleaseapproval (site_id, release_id, approval_id),
    FOREIGN KEY (site_id, previous_release_id) REFERENCES
      public.sitecontent_lcrelease (site_id, release_id)
);
CREATE INDEX lcrelease_transition_target_idx
ON public.sitecontent_lcreleasetransition (site_id,release_id);
"""

# Explicit grants only: no writable manifest, approval, evidence, or history
# after insert; no route receives these database capabilities directly.
PRIVILEGES = {
    RELEASE: ("SELECT", "INSERT"),
    POINTER: ("SELECT", "UPDATE (generation, release_id)"),
    EVIDENCE: ("SELECT", "INSERT"),
    APPROVAL: ("SELECT", "INSERT"),
    REVOCATION: ("SELECT", "INSERT"),
    TRANSITION: ("SELECT", "INSERT"),
}


def install(_apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    public_scope = import_module("sitecontent.migrations.0034_public_content_runtime_scope")
    runtime = public_scope.role_name(editor, "WORKSPACE_DB_USER")
    with editor.connection.cursor() as cursor:
        create_schema(cursor, runtime)


def create_schema(cursor, quoted_runtime_role):
    # The numbered migration validates and quotes the deployment-provisioned role.
    cursor.execute(DDL)
    for table, grants in PRIVILEGES.items():
        cursor.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        cursor.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
        cursor.execute(f"CREATE POLICY lc_owner_read ON public.{table} FOR SELECT USING ({TENANT})")
        if "INSERT" in grants:
            cursor.execute(
                f"CREATE POLICY lc_owner_insert ON public.{table} FOR INSERT WITH CHECK ({TENANT})"
            )
        if table == POINTER:
            cursor.execute(
                f"CREATE POLICY lc_owner_update ON public.{table} FOR UPDATE "
                f"USING ({TENANT}) WITH CHECK ({TENANT})"
            )
        cursor.execute(f"GRANT {', '.join(grants)} ON public.{table} TO {quoted_runtime_role}")


def uninstall(_apps, editor):
    if editor.connection.vendor == "postgresql":
        with editor.connection.cursor() as cursor:
            for table in reversed(TABLES):
                cursor.execute(f"DROP TABLE public.{table}")
