CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS domain;

CREATE TABLE IF NOT EXISTS domain.identities (
    user_id text PRIMARY KEY,
    tenant_id text NOT NULL,
    role text NOT NULL
);

CREATE TABLE IF NOT EXISTS domain.accounts (
    tenant_id text PRIMARY KEY,
    name text NOT NULL,
    plan text NOT NULL,
    region text NOT NULL,
    storage_used_gib integer NOT NULL,
    storage_limit_gib integer NOT NULL
);

CREATE TABLE IF NOT EXISTS domain.service_statuses (
    service_id text NOT NULL,
    region text NOT NULL,
    status text NOT NULL,
    incident_id text,
    description text NOT NULL,
    PRIMARY KEY (service_id, region)
);

CREATE TABLE IF NOT EXISTS domain.tickets (
    ticket_id text PRIMARY KEY,
    user_id text NOT NULL,
    tenant_id text NOT NULL,
    service_id text NOT NULL,
    subject text NOT NULL,
    description text NOT NULL,
    priority text NOT NULL,
    status text NOT NULL
);

CREATE TABLE IF NOT EXISTS domain.writes (
    user_id text NOT NULL,
    idempotency_key text NOT NULL,
    ticket_id text NOT NULL,
    PRIMARY KEY (user_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS domain.faults (
    name text PRIMARY KEY,
    armed boolean NOT NULL
);

CREATE TABLE IF NOT EXISTS dialogs (
    dialog_id text PRIMARY KEY,
    user_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS messages (
    message_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dialog_id text NOT NULL REFERENCES dialogs (dialog_id),
    user_id text NOT NULL,
    role text NOT NULL,
    content text NOT NULL,
    request_id text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_requests (
    request_id text PRIMARY KEY,
    dialog_id text NOT NULL REFERENCES dialogs (dialog_id),
    user_id text NOT NULL,
    idempotency_key text,
    status text NOT NULL,
    config_version text NOT NULL,
    question text NOT NULL,
    answer text,
    sources jsonb NOT NULL DEFAULT '[]',
    trace jsonb NOT NULL DEFAULT '{}',
    error text,
    first_text_ms integer,
    duration_ms integer,
    prompt_tokens integer,
    completion_tokens integer,
    cost_usd double precision,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS agent_requests_idem_idx
    ON agent_requests (user_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS proposals (
    proposal_id text PRIMARY KEY,
    user_id text NOT NULL,
    dialog_id text NOT NULL REFERENCES dialogs (dialog_id),
    request_id text,
    service_id text NOT NULL,
    subject text NOT NULL,
    description text NOT NULL,
    priority text NOT NULL,
    status text NOT NULL,
    ticket_id text,
    idempotency_key text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS proposals_idem_idx
    ON proposals (user_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    chunk_id text PRIMARY KEY,
    document_id text NOT NULL,
    version integer NOT NULL,
    source_kind text NOT NULL,
    scope text NOT NULL,
    tenant_id text,
    title text NOT NULL,
    text text NOT NULL,
    status text NOT NULL,
    embedding vector(1536),
    active boolean NOT NULL DEFAULT true
);

CREATE INDEX IF NOT EXISTS knowledge_chunks_embedding_idx
    ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS memory_facts (
    fact_id text PRIMARY KEY,
    user_id text NOT NULL,
    memory_key text NOT NULL,
    value text NOT NULL,
    version integer NOT NULL,
    deleted boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS memory_index (
    fact_id text NOT NULL,
    version integer NOT NULL,
    user_id text NOT NULL,
    embedding vector(1536) NOT NULL,
    PRIMARY KEY (fact_id, version)
);

CREATE INDEX IF NOT EXISTS memory_index_embedding_idx
    ON memory_index USING hnsw (embedding vector_cosine_ops);
