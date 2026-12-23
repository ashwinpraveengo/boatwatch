"""Initial schema: sensors, readings, users, alerts, append-only audit log.

Revision ID: 0001
Revises:
Create Date: 2026-12-23
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# asyncpg executes one statement per call, so the DDL is a list.
UPGRADE_STATEMENTS: list[str] = [
    """
    CREATE TABLE sensors (
        id           text PRIMARY KEY CHECK (id ~ '^[a-z][a-z0-9_]{1,31}$'),
        kind         text NOT NULL,
        display_name text NOT NULL,
        expected_hz  double precision NOT NULL CHECK (expected_hz > 0),
        description  text NOT NULL DEFAULT '',
        created_at   timestamptz NOT NULL DEFAULT now()
    )
    """,
    # One row per measurement. (sensor_id, session_id, seq) is the reading's
    # identity: a replayed or retransmitted reading has the same identity and is
    # dropped by ON CONFLICT DO NOTHING instead of creating a duplicate row.
    # session_id changes whenever the sensor stream (simulator) restarts, so a
    # sequence that restarts at 0 never collides with an earlier run.
    """
    CREATE TABLE sensor_readings (
        id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        sensor_id   text NOT NULL REFERENCES sensors(id),
        session_id  uuid NOT NULL,
        seq         bigint NOT NULL CHECK (seq >= 0),
        recorded_at timestamptz NOT NULL,
        received_at timestamptz NOT NULL,
        payload     jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
        CONSTRAINT uq_reading_identity UNIQUE (sensor_id, session_id, seq)
    )
    """,
    # Serves "newest reading per sensor" (LIMIT 1) and short history windows,
    # both ordered by measurement time with id as the deterministic tie-break.
    """
    CREATE INDEX ix_readings_sensor_recorded
        ON sensor_readings (sensor_id, recorded_at DESC, id DESC)
    """,
    """
    CREATE TABLE users (
        id            integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        username      text NOT NULL UNIQUE
                      CHECK (username = lower(username) AND length(username) BETWEEN 1 AND 64),
        display_name  text NOT NULL,
        password_hash text NOT NULL,
        role          text NOT NULL CHECK (role IN ('viewer', 'operator')),
        is_active     boolean NOT NULL DEFAULT true,
        created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE alerts (
        id                       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        sensor_id                text NOT NULL REFERENCES sensors(id),
        fault_type               text NOT NULL CHECK (fault_type IN ('silent', 'frozen', 'delayed')),
        severity                 text NOT NULL CHECK (severity IN ('warning', 'critical')),
        message                  text NOT NULL,
        details                  jsonb NOT NULL DEFAULT '{}'::jsonb,
        detected_at              timestamptz NOT NULL,
        resolved_at              timestamptz,
        acknowledged_at          timestamptz,
        acknowledged_by_id       integer REFERENCES users(id),
        acknowledged_by_username text,
        CONSTRAINT ck_alert_resolved_after_detected
            CHECK (resolved_at IS NULL OR resolved_at >= detected_at),
        CONSTRAINT ck_alert_ack_complete CHECK (
            (acknowledged_at IS NULL AND acknowledged_by_id IS NULL AND acknowledged_by_username IS NULL)
            OR (acknowledged_at IS NOT NULL AND acknowledged_by_id IS NOT NULL
                AND acknowledged_by_username IS NOT NULL)
        )
    )
    """,
    # At most one open incident per sensor and fault type: the database-level
    # guarantee behind alert de-duplication.
    """
    CREATE UNIQUE INDEX uq_alert_one_open
        ON alerts (sensor_id, fault_type) WHERE resolved_at IS NULL
    """,
    "CREATE INDEX ix_alerts_detected ON alerts (detected_at DESC)",
    # Append-only record of security-relevant actions (acknowledgements, fault
    # commands, refused attempts). username and role are copied so the record
    # stays meaningful even if the user row changes later.
    """
    CREATE TABLE audit_events (
        id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        occurred_at timestamptz NOT NULL DEFAULT now(),
        user_id     integer REFERENCES users(id),
        username    text NOT NULL,
        role        text NOT NULL,
        action      text NOT NULL,
        target      text,
        outcome     text NOT NULL CHECK (outcome IN ('success', 'denied', 'rejected')),
        details     jsonb NOT NULL DEFAULT '{}'::jsonb,
        client_ip   text
    )
    """,
    "CREATE INDEX ix_audit_occurred ON audit_events (occurred_at DESC)",
    """
    CREATE FUNCTION audit_events_append_only() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'audit_events is append-only (% refused)', TG_OP;
    END;
    $$
    """,
    """
    CREATE TRIGGER audit_events_no_update_delete
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_append_only()
    """,
    """
    CREATE TRIGGER audit_events_no_truncate
        BEFORE TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only()
    """,
    # Small key/value store for generated secrets (the JWT signing key).
    """
    CREATE TABLE app_settings (
        key   text PRIMARY KEY,
        value text NOT NULL
    )
    """,
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP TABLE IF EXISTS app_settings",
    "DROP TABLE IF EXISTS audit_events",
    "DROP FUNCTION IF EXISTS audit_events_append_only()",
    "DROP TABLE IF EXISTS alerts",
    "DROP TABLE IF EXISTS users",
    "DROP TABLE IF EXISTS sensor_readings",
    "DROP TABLE IF EXISTS sensors",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
