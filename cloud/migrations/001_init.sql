-- One database, three schemas. Each service writes only to its own schema.
CREATE SCHEMA auth;
CREATE SCHEMA sync;
CREATE SCHEMA clinical;

CREATE TABLE auth.users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text NOT NULL UNIQUE,
    name          text NOT NULL,
    password_hash text NOT NULL,
    hospitals     text[] NOT NULL,             -- which hospitals this doctor may see
    active        boolean NOT NULL DEFAULT true,
    failed_logins int NOT NULL DEFAULT 0,
    locked_until  timestamptz
);

CREATE TABLE sync.fog_nodes (
    fog_id        text PRIMARY KEY,
    hospital_code text NOT NULL,
    hospital_name text NOT NULL,
    key_hash      text NOT NULL,
    last_seen     timestamptz,
    pending       int NOT NULL DEFAULT 0,
    devices       jsonb NOT NULL DEFAULT '[]'
);
-- Remembers every item ever received. This is what makes repeated sending harmless.
CREATE TABLE sync.received_items (
    item_id     uuid PRIMARY KEY,
    fog_id      text NOT NULL REFERENCES sync.fog_nodes,
    kind        text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE sync.patients (
    code          text PRIMARY KEY,
    hospital_code text NOT NULL,
    birth_year    int,
    affected_side text,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE sync.sessions (
    session_id     uuid PRIMARY KEY,
    patient_code   text NOT NULL REFERENCES sync.patients,
    hospital_code  text NOT NULL,
    exercise       text NOT NULL,
    arm            text NOT NULL,
    started_at     timestamptz NOT NULL,
    finished_at    timestamptz NOT NULL,
    metrics        jsonb NOT NULL,
    flags          text[] NOT NULL,
    reps           jsonb NOT NULL,
    summary        text NOT NULL,
    summary_source text NOT NULL,
    received_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON sync.sessions (patient_code, started_at);
CREATE INDEX ON sync.sessions (hospital_code, started_at);
-- How far has each doctor update travelled?
CREATE TABLE sync.update_progress (
    update_id    uuid PRIMARY KEY,
    at_hospital  timestamptz,
    on_laptop    timestamptz,
    seen_by_patient timestamptz
);

CREATE TABLE clinical.reviews (
    session_id  uuid PRIMARY KEY,
    status      text NOT NULL CHECK (status IN ('confirmed', 'needs_attention')),
    comment     text NOT NULL,
    doctor_id   uuid NOT NULL,
    doctor_name text NOT NULL,
    reviewed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE clinical.prescriptions (
    patient_code       text NOT NULL,
    exercise           text NOT NULL,
    version            int NOT NULL,
    target_rom_deg     int NOT NULL,
    max_trunk_tilt_deg int NOT NULL,
    reps               int NOT NULL,
    note               text NOT NULL,
    doctor_name        text NOT NULL,
    created_at         timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (patient_code, exercise, version)   -- old versions are kept as history
);
-- Messages, reviews and prescriptions on their way to the hospital.
CREATE TABLE clinical.updates (
    update_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hospital_code text NOT NULL,
    patient_code  text NOT NULL,
    kind          text NOT NULL,
    body          jsonb NOT NULL,
    doctor_name   text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON clinical.updates (hospital_code, created_at);
CREATE TABLE clinical.audit_log (
    id         bigserial PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    doctor_id  uuid NOT NULL,
    action     text NOT NULL,
    subject    text NOT NULL
);
