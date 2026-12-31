CREATE SEQUENCE IF NOT EXISTS patient_number;

-- The only place in the whole system that connects a name with a patient code.
CREATE TABLE IF NOT EXISTS patients (
    code          text PRIMARY KEY,
    display_name  text NOT NULL,
    phone         text NOT NULL DEFAULT '',
    birth_year    int,
    affected_side text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS devices (
    device_id       text PRIMARY KEY,
    label           text NOT NULL,
    key_hash        text NOT NULL,
    state           text NOT NULL DEFAULT 'NEVER_SEEN',   -- ONLINE, LATE, OFFLINE
    last_seen       timestamptz,
    waiting         int NOT NULL DEFAULT 0,               -- items still on the laptop
    current_patient text,
    clock_skew_s    int NOT NULL DEFAULT 0
);

-- Everything received from the laptops. Also the queue towards the cloud.
-- item_id is created once on the laptop, so a repeated item cannot be stored twice.
CREATE TABLE IF NOT EXISTS items (
    item_id     uuid PRIMARY KEY,
    kind        text NOT NULL,                            -- session, receipt, patient
    device_id   text,
    payload     jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    state       text NOT NULL DEFAULT 'pending',          -- pending, sent, rejected
    sent_at     timestamptz,
    last_error  text
);
CREATE INDEX IF NOT EXISTS items_pending ON items (received_at) WHERE state = 'pending';

-- Updates from doctors, and which laptop already has which update.
CREATE TABLE IF NOT EXISTS updates (
    update_id    uuid PRIMARY KEY,
    patient_code text NOT NULL,
    kind         text NOT NULL,                           -- message, review, prescription
    body         jsonb NOT NULL,
    created_at   timestamptz NOT NULL,
    acked        boolean NOT NULL DEFAULT false            -- has the cloud been told we have it?
);
CREATE TABLE IF NOT EXISTS deliveries (
    update_id    uuid REFERENCES updates ON DELETE CASCADE,
    device_id    text REFERENCES devices ON DELETE CASCADE,
    delivered_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (update_id, device_id)
);

-- Health of both connections, and a history of every change (useful for your evaluation chapter).
CREATE TABLE IF NOT EXISTS cloud_link (
    only_row   boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    state      text NOT NULL DEFAULT 'NOT_CONFIGURED',    -- UP, DOWN
    last_ok    timestamptz,
    last_error text NOT NULL DEFAULT ''
);
INSERT INTO cloud_link DEFAULT VALUES ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS link_events (
    id         bigserial PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    link       text NOT NULL,                             -- "cloud" or a device id
    from_state text NOT NULL,
    to_state   text NOT NULL,
    reason     text NOT NULL DEFAULT ''
);
