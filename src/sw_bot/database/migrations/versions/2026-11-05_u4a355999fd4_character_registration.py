"""Require approved entry documents for new imports and retain profile references."""

# Alembic operation methods and immutable revision identifiers are generated interfaces.
# pylint: disable=no-member,invalid-name

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "u4a355999fd4"
down_revision = "t39245888ec3"
branch_labels = None
depends_on = None

URL_LIST_SQL = """CREATE FUNCTION workflow.valid_origin_post_urls(urls jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE entry jsonb; address text;
BEGIN
    IF jsonb_typeof(urls)<>'array' OR jsonb_array_length(urls)>10 THEN RETURN false; END IF;
    FOR entry IN SELECT value FROM jsonb_array_elements(urls) LOOP
        IF jsonb_typeof(entry)<>'string' THEN RETURN false; END IF;
        address:=entry#>>'{}';
        IF length(address)>1024 OR address!~'^https?://[^[:space:][:cntrl:]]+$' THEN RETURN false; END IF;
    END LOOP;
    RETURN true;
END $$"""

REGISTRATION_GUARD_SQL = """CREATE FUNCTION workflow.guard_character_registration_detail()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent workflow.requests%ROWTYPE;
BEGIN
    SELECT * INTO parent FROM workflow.requests WHERE request_id=NEW.request_id FOR UPDATE;
    IF parent.request_type::text<>'character_registration' OR parent.subject_character_id IS NOT NULL
       OR parent.subject_village_id IS DISTINCT FROM NEW.village_id THEN
        RAISE EXCEPTION 'registration documents do not match their request header' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$"""

IMPORT_GUARD_SQL = """CREATE FUNCTION workflow.guard_import_registration()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE registration workflow.requests%ROWTYPE; import_request workflow.requests%ROWTYPE;
BEGIN
    IF NEW.registration_request_id IS NULL THEN
        RAISE EXCEPTION 'new dossier imports require approved registration documents' USING ERRCODE='23514';
    END IF;
    SELECT * INTO registration FROM workflow.requests WHERE request_id=NEW.registration_request_id FOR UPDATE;
    SELECT * INTO import_request FROM workflow.requests WHERE request_id=NEW.request_id;
    IF registration.request_type::text<>'character_registration' OR registration.status<>'approved'
       OR registration.submitter_user_id IS DISTINCT FROM import_request.submitter_user_id
       OR registration.subject_village_id IS DISTINCT FROM import_request.subject_village_id
       OR import_request.request_type::text<>'character_profile' OR import_request.subject_character_id IS NOT NULL
       OR NOT EXISTS (SELECT 1 FROM workflow.character_registration_request_details WHERE request_id=registration.request_id)
       OR EXISTS (SELECT 1 FROM shinobi.characters WHERE registration_request_id=registration.request_id)
       OR EXISTS (SELECT 1 FROM workflow.requests newer WHERE newer.submitter_user_id=registration.submitter_user_id
                   AND newer.request_type::text='character_registration' AND newer.request_id>registration.request_id) THEN
        RAISE EXCEPTION 'registration permission is unavailable or belongs to another dossier' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$"""

CHARACTER_GUARD_SQL = """CREATE FUNCTION shinobi.guard_character_registration()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='UPDATE' AND NEW.registration_request_id IS DISTINCT FROM OLD.registration_request_id THEN
        RAISE EXCEPTION 'a character registration permission cannot be reassigned' USING ERRCODE='23514';
    END IF;
    IF NEW.registration_request_id IS NULL AND NEW.creation_request_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM workflow.dossier_imports imported
        JOIN workflow.requests source ON source.request_id=imported.request_id
        WHERE imported.request_id=NEW.creation_request_id AND imported.registration_request_id IS NULL
          AND source.submitter_user_id=NEW.user_id AND source.request_type::text='character_profile'
          AND source.subject_character_id IS NULL
    ) THEN
        RAISE EXCEPTION 'a new import character must consume its registration permission' USING ERRCODE='23514';
    END IF;
    IF NEW.registration_request_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM workflow.requests registration
        JOIN workflow.character_registration_request_details detail ON detail.request_id=registration.request_id
        JOIN workflow.dossier_imports imported ON imported.registration_request_id=registration.request_id
        WHERE registration.request_id=NEW.registration_request_id AND registration.request_type::text='character_registration'
          AND registration.status='approved' AND registration.submitter_user_id=NEW.user_id
          AND imported.request_id=NEW.creation_request_id
    ) THEN
        RAISE EXCEPTION 'character does not match its approved registration and import' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$"""

SHAPE_SQL = """CREATE FUNCTION workflow.validate_request_shape(p_request_id bigint,p_request_type workflow.request_type_enum)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF p_request_type::text='character_registration' THEN
        IF NOT EXISTS (SELECT 1 FROM workflow.character_registration_request_details WHERE request_id=p_request_id) THEN
            RAISE EXCEPTION 'request % has no registration documents',p_request_id;
        END IF;
        RETURN;
    END IF;
    PERFORM workflow.validate_request_shape_before_registration(p_request_id,p_request_type);
END $$"""


def upgrade():
    """Keep historical sources and submissions intact; only new imports require permission."""
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE workflow.request_type_enum ADD VALUE IF NOT EXISTS 'character_registration'")
    for table, schema in (("characters", "shinobi"), ("character_profile_request_details", "workflow")):
        op.add_column(table, sa.Column("questionnaire_url", sa.String(1024), nullable=True), schema=schema)
        op.add_column(
            table,
            sa.Column(
                "origin_post_urls", JSONB(none_as_null=True), nullable=False, server_default=sa.text("'[]'::jsonb")
            ),
            schema=schema,
        )
    op.add_column("characters", sa.Column("registration_request_id", sa.BigInteger(), nullable=True), schema="shinobi")
    op.create_foreign_key(
        "characters_registration_request_fk",
        "characters",
        "requests",
        ["registration_request_id"],
        ["request_id"],
        source_schema="shinobi",
        referent_schema="workflow",
    )
    op.create_unique_constraint(
        "characters_registration_request_key", "characters", ["registration_request_id"], schema="shinobi"
    )
    op.add_column(
        "dossier_imports", sa.Column("registration_request_id", sa.BigInteger(), nullable=True), schema="workflow"
    )
    op.create_foreign_key(
        "dossier_imports_registration_request_fk",
        "dossier_imports",
        "requests",
        ["registration_request_id"],
        ["request_id"],
        source_schema="workflow",
        referent_schema="workflow",
    )
    op.create_table(
        "character_registration_request_details",
        sa.Column(
            "request_id",
            sa.BigInteger(),
            sa.ForeignKey("workflow.requests.request_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("village_id", sa.BigInteger(), sa.ForeignKey("villages.villages.village_id"), nullable=False),
        sa.Column("clan_id", sa.BigInteger(), sa.ForeignKey("shinobi.clans.clan_id"), nullable=True),
        sa.Column("clanless_bonus_kind", sa.String(16), nullable=True),
        sa.Column("questionnaire_url", sa.String(1024), nullable=False),
        sa.Column("origin_post_urls", JSONB(none_as_null=True), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.CheckConstraint(
            "clanless_bonus_kind IS NULL OR clanless_bonus_kind IN ('stats','genome','talent')",
            name="registration_bonus_kind_valid",
        ),
        sa.CheckConstraint("clan_id IS NULL OR clanless_bonus_kind IS NULL", name="registration_origin_exclusive"),
        schema="workflow",
    )
    op.create_index(
        "requests_registration_owner_pending_idx",
        "requests",
        ["submitter_user_id"],
        unique=True,
        schema="workflow",
        postgresql_where=sa.text("request_type='character_registration' AND status='pending'"),
    )
    op.execute(URL_LIST_SQL)
    for table, schema in (
        ("characters", "shinobi"),
        ("character_profile_request_details", "workflow"),
        ("character_registration_request_details", "workflow"),
    ):
        op.create_check_constraint(
            f"{table}_origin_post_urls_valid", table, "workflow.valid_origin_post_urls(origin_post_urls)", schema=schema
        )
        op.create_check_constraint(
            f"{table}_questionnaire_url_valid",
            table,
            "questionnaire_url IS NULL OR questionnaire_url ~ '^https?://[^[:space:][:cntrl:]]+$'",
            schema=schema,
        )
    op.create_check_constraint(
        "registration_origin_posts_required",
        "character_registration_request_details",
        "(clan_id IS NULL AND clanless_bonus_kind IS NULL) OR jsonb_array_length(origin_post_urls)>0",
        schema="workflow",
    )
    op.execute(REGISTRATION_GUARD_SQL)
    op.execute(
        "CREATE TRIGGER registration_details_header_guard BEFORE INSERT ON workflow.character_registration_request_details FOR EACH ROW EXECUTE FUNCTION workflow.guard_character_registration_detail()"
    )
    op.execute(
        "CREATE TRIGGER registration_details_guard_mutation BEFORE INSERT OR UPDATE OR DELETE ON workflow.character_registration_request_details FOR EACH ROW EXECUTE FUNCTION workflow.guard_request_child()"
    )
    op.execute(IMPORT_GUARD_SQL)
    op.execute(
        "CREATE TRIGGER dossier_import_registration_guard BEFORE INSERT ON workflow.dossier_imports FOR EACH ROW EXECUTE FUNCTION workflow.guard_import_registration()"
    )
    op.execute(CHARACTER_GUARD_SQL)
    op.execute(
        "CREATE TRIGGER characters_registration_guard BEFORE INSERT OR UPDATE OF registration_request_id,user_id,creation_request_id ON shinobi.characters FOR EACH ROW EXECUTE FUNCTION shinobi.guard_character_registration()"
    )
    op.execute(
        "ALTER FUNCTION workflow.validate_request_shape(bigint,workflow.request_type_enum) RENAME TO validate_request_shape_before_registration"
    )
    op.execute(SHAPE_SQL)


def downgrade():
    """Do not discard immutable registration approvals or their historical character links."""
    op.execute(
        "DO $$ BEGIN RAISE EXCEPTION 'registration downgrade would discard approval history; restore a verified backup instead'; END $$"
    )
