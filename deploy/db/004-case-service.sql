\set ON_ERROR_STOP on
\getenv checkpoint_password AUTOOPS_CHECKPOINT_DB_PASSWORD

BEGIN;

CREATE ROLE autoops_checkpoint LOGIN PASSWORD :'checkpoint_password';
CREATE SCHEMA workflow_checkpoint AUTHORIZATION autoops_checkpoint;
ALTER ROLE autoops_checkpoint SET search_path = workflow_checkpoint, pg_catalog;

CREATE TABLE autoops.case_work (
    case_id varchar(64) PRIMARY KEY,
    invoice_id varchar(64) NOT NULL,
    as_of date NOT NULL,
    created_by varchar(64) NOT NULL,
    status varchar(24) NOT NULL DEFAULT 'PROCESSING'
        CHECK (status IN ('PROCESSING', 'REVIEW', 'NEEDS_HUMAN', 'DRAFT_READY', 'CLOSED')),
    graph_run integer NOT NULL DEFAULT 1 CHECK (graph_run > 0),
    recover_after timestamptz NOT NULL DEFAULT clock_timestamp(),
    record jsonb CHECK (record IS NULL OR jsonb_typeof(record) = 'object'),
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE UNIQUE INDEX case_work_processing_invoice_idx ON autoops.case_work (invoice_id)
    WHERE status = 'PROCESSING';

CREATE TABLE autoops.case_event (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id varchar(64) NOT NULL,
    kind varchar(32) NOT NULL,
    actor_id varchar(64),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX case_event_case_idx ON autoops.case_event (case_id, event_id);

GRANT SELECT, INSERT ON autoops.case_work TO autoops_workflow;
GRANT UPDATE (status, graph_run, record, recover_after, as_of) ON autoops.case_work TO autoops_workflow;
GRANT SELECT, INSERT ON autoops.case_event TO autoops_workflow;
GRANT USAGE ON SEQUENCE autoops.case_event_event_id_seq TO autoops_workflow;
GRANT SELECT ON autoops.case_work, autoops.case_event TO autoops_workflow_audit;
GRANT SELECT ON autoops.outbox TO autoops_workflow;

ALTER TABLE autoops.outbox ALTER COLUMN approval_nonce DROP NOT NULL;
ALTER TABLE autoops.outbox ALTER COLUMN approver_id DROP NOT NULL;
ALTER TABLE autoops.outbox DROP CONSTRAINT outbox_approver_role_check;
ALTER TABLE autoops.outbox ADD CONSTRAINT outbox_principal_check CHECK (
    (approver_role = 'SYSTEM' AND approver_id IS NULL AND approval_nonce IS NULL AND action = 'RELEASE_FOR_PAYMENT')
    OR (approver_role IN ('AP_CLERK', 'AP_MANAGER', 'CONTROLLER') AND approver_id IS NOT NULL AND approval_nonce IS NOT NULL)
);

CREATE FUNCTION autoops.audit_review_transition() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO autoops.case_event (case_id, kind) VALUES (NEW.case_id, NEW.status);
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION autoops.audit_review_transition() FROM PUBLIC;
CREATE TRIGGER review_case_status_event AFTER UPDATE OF status ON autoops.review_case
    FOR EACH ROW EXECUTE FUNCTION autoops.audit_review_transition();

COMMIT;
