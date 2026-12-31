\set ON_ERROR_STOP on
\getenv workflow_password AUTOOPS_WORKFLOW_DB_PASSWORD
\getenv audit_password AUTOOPS_WORKFLOW_AUDIT_DB_PASSWORD
\getenv executor_password AUTOOPS_OUTBOX_DB_PASSWORD

BEGIN;

CREATE ROLE autoops_workflow LOGIN PASSWORD :'workflow_password';
CREATE ROLE autoops_workflow_audit LOGIN PASSWORD :'audit_password';
CREATE ROLE autoops_outbox_executor LOGIN PASSWORD :'executor_password';
CREATE SCHEMA autoops;

CREATE TABLE autoops.review_case (
    case_id varchar(64) PRIMARY KEY,
    invoice_id varchar(64) NOT NULL,
    reviewed_hash varchar(64) NOT NULL CHECK (reviewed_hash ~ '^[a-f0-9]{64}$'),
    review_revision integer NOT NULL CHECK (review_revision > 0),
    editor_ids varchar(64)[] NOT NULL CHECK (array_position(editor_ids, NULL) IS NULL),
    status varchar(18) NOT NULL CHECK (status IN ('AWAITING_APPROVAL', 'EXECUTING', 'CLOSED', 'NEEDS_REVIEW')),
    UNIQUE (case_id, invoice_id)
);

CREATE UNIQUE INDEX review_case_invoice_idx ON autoops.review_case (invoice_id)
    WHERE status IN ('AWAITING_APPROVAL', 'EXECUTING');

CREATE TABLE autoops.outbox (
    idempotency_key varchar(64) PRIMARY KEY CHECK (idempotency_key ~ '^[a-f0-9]{64}$'),
    case_id varchar(64) NOT NULL UNIQUE,
    invoice_id varchar(64) NOT NULL,
    approval_nonce varchar(32) NOT NULL UNIQUE CHECK (approval_nonce ~ '^[a-f0-9]{32}$'),
    approver_id varchar(64) NOT NULL,
    approver_role varchar(16) NOT NULL CHECK (approver_role IN ('AP_CLERK', 'AP_MANAGER', 'CONTROLLER')),
    payload_hash varchar(64) NOT NULL CHECK (payload_hash ~ '^[a-f0-9]{64}$'),
    action varchar(24) NOT NULL CHECK (action IN (
        'RELEASE_FOR_PAYMENT', 'HOLD_INVOICE', 'SHORT_PAY', 'REQUEST_CREDIT_MEMO', 'REJECT_INVOICE'
    )),
    amount numeric(14, 2),
    ledger_version bigint NOT NULL CHECK (ledger_version > 0),
    invoice_version bigint NOT NULL CHECK (invoice_version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status varchar(12) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'DELIVERING', 'DONE', 'BLOCKED')),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    lease_token uuid,
    lease_ends_at timestamptz,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    erp_action_id varchar(64),
    last_error varchar(64),
    FOREIGN KEY (case_id, invoice_id) REFERENCES autoops.review_case (case_id, invoice_id),
    CHECK (CASE action
        WHEN 'RELEASE_FOR_PAYMENT' THEN amount IS NOT NULL AND amount >= 0
        WHEN 'SHORT_PAY' THEN amount IS NOT NULL AND amount > 0
        WHEN 'REQUEST_CREDIT_MEMO' THEN amount IS NOT NULL AND amount > 0
        ELSE amount IS NULL
    END),
    CHECK ((status = 'DELIVERING' AND num_nonnulls(lease_token, lease_ends_at) = 2)
        OR (status <> 'DELIVERING' AND num_nonnulls(lease_token, lease_ends_at) = 0)),
    CHECK ((status = 'DONE') = (erp_action_id IS NOT NULL))
);

CREATE INDEX outbox_eligible_idx ON autoops.outbox (available_at, created_at)
    WHERE status IN ('PENDING', 'DELIVERING');

GRANT USAGE ON SCHEMA autoops TO autoops_workflow, autoops_workflow_audit, autoops_outbox_executor;
GRANT SELECT, INSERT ON autoops.review_case TO autoops_workflow;
GRANT UPDATE (reviewed_hash, review_revision, editor_ids, status) ON autoops.review_case TO autoops_workflow;
GRANT INSERT ON autoops.outbox TO autoops_workflow;
GRANT SELECT ON autoops.review_case, autoops.outbox TO autoops_workflow_audit;
GRANT SELECT ON autoops.review_case, autoops.outbox TO autoops_outbox_executor;
GRANT UPDATE (status) ON autoops.review_case TO autoops_outbox_executor;
GRANT UPDATE (status, available_at, lease_token, lease_ends_at, attempts, erp_action_id, last_error)
    ON autoops.outbox TO autoops_outbox_executor;

COMMIT;
