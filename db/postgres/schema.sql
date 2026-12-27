-- PostgreSQL Schema for Voice AI Repair Scheduler
-- Enforces relational integrity and guarantees no technician slot can be double-booked.

CREATE TABLE IF NOT EXISTS technicians (
    technician_id VARCHAR(16) PRIMARY KEY,
    full_name VARCHAR(100) NOT NULL,
    phone VARCHAR(24) NOT NULL,
    skills TEXT[] NOT NULL DEFAULT '{}',
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS customers (
    customer_id VARCHAR(16) PRIMARY KEY,
    full_name VARCHAR(100) NOT NULL,
    phone VARCHAR(24) NOT NULL UNIQUE,
    preferred_language VARCHAR(16) NOT NULL DEFAULT 'en',
    address TEXT NOT NULL,
    landmark TEXT,
    do_not_call BOOLEAN NOT NULL DEFAULT FALSE,
    dnc_updated_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS visits (
    visit_id VARCHAR(16) PRIMARY KEY,
    customer_id VARCHAR(16) NOT NULL REFERENCES customers(customer_id) ON DELETE CASCADE,
    appliance_type VARCHAR(64) NOT NULL,
    scheduled_date DATE NOT NULL,
    requested_slot VARCHAR(32) NOT NULL,
    assigned_technician_id VARCHAR(16) REFERENCES technicians(technician_id),
    status VARCHAR(40) NOT NULL DEFAULT 'booked'
        CHECK (status IN (
            'booked',
            'confirmed',
            'cancelled',
            'reschedule_requested',
            'rescheduled',
            'no_answer',
            'wrong_key',
            'needs_human',
            'urgent_human_handoff',
            'dnc_stopped',
            'waitlist_promoted'
        )),
    appliance_problem TEXT,
    address_landmark TEXT,
    preferred_time_slot VARCHAR(32),
    urgency_level VARCHAR(24) NOT NULL DEFAULT 'normal'
        CHECK (urgency_level IN ('normal', 'urgent', 'emergency')),
    decision_reason TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS waiting_list (
    waiting_id VARCHAR(16) PRIMARY KEY,
    customer_id VARCHAR(16) NOT NULL REFERENCES customers(customer_id) ON DELETE CASCADE,
    appliance_type VARCHAR(64) NOT NULL,
    appliance_problem TEXT NOT NULL,
    preferred_date DATE NOT NULL,
    preferred_slot VARCHAR(32),
    priority INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(32) NOT NULL DEFAULT 'waiting'
        CHECK (status IN ('waiting', 'promoted', 'expired', 'dnc_stopped')),
    assigned_visit_id VARCHAR(16) REFERENCES visits(visit_id),
    decision_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS call_responses (
    response_id SERIAL PRIMARY KEY,
    session_id VARCHAR(64) NOT NULL,
    visit_id VARCHAR(16) REFERENCES visits(visit_id) ON DELETE CASCADE,
    customer_id VARCHAR(16) NOT NULL REFERENCES customers(customer_id) ON DELETE CASCADE,
    dtmf_digit VARCHAR(16),
    outcome VARCHAR(40) NOT NULL
        CHECK (outcome IN (
            'confirmed',
            'cancelled',
            'reschedule_requested',
            'wrong_key',
            'no_answer',
            'dnc_requested',
            'urgent_handoff',
            'unclear_handoff'
        )),
    raw_reply TEXT,
    language_detected VARCHAR(16),
    trace_id VARCHAR(64),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS technician_schedule (
    schedule_id SERIAL PRIMARY KEY,
    technician_id VARCHAR(16) NOT NULL REFERENCES technicians(technician_id) ON DELETE CASCADE,
    schedule_date DATE NOT NULL,
    slot_label VARCHAR(32) NOT NULL
        CHECK (slot_label IN ('09:00-11:00', '11:30-13:30', '14:00-16:00', '16:30-18:30')),
    visit_id VARCHAR(16) REFERENCES visits(visit_id) ON DELETE SET NULL,
    waiting_id VARCHAR(16) REFERENCES waiting_list(waiting_id) ON DELETE SET NULL,
    customer_id VARCHAR(16) REFERENCES customers(customer_id) ON DELETE SET NULL,
    source_type VARCHAR(32) NOT NULL DEFAULT 'booked_visit'
        CHECK (source_type IN ('booked_visit', 'waitlist_fill', 'rescheduled_visit')),
    status VARCHAR(32) NOT NULL DEFAULT 'booked'
        CHECK (status IN ('booked', 'confirmed', 'waitlist_filled', 'rescheduled', 'held_for_human', 'released')),
    decision_reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_schedule_owner CHECK (visit_id IS NOT NULL OR waiting_id IS NOT NULL)
);

-- CRITICAL GUARDRAIL: Database-level prevention of double-booking the same technician slot.
-- Released slots remain as audit rows, while active slots are strictly unique.
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_technician_slot
    ON technician_schedule (technician_id, schedule_date, slot_label)
    WHERE status IN ('booked', 'confirmed', 'waitlist_filled', 'rescheduled', 'held_for_human');

CREATE INDEX IF NOT EXISTS idx_visits_date_status ON visits (scheduled_date, status);
CREATE INDEX IF NOT EXISTS idx_waiting_list_status ON waiting_list (preferred_date, status, priority);
CREATE INDEX IF NOT EXISTS idx_call_responses_visit ON call_responses (visit_id, created_at DESC);
