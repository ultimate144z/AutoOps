\set ON_ERROR_STOP on
\getenv policy_writer_password AUTOOPS_POLICY_WRITER_DB_PASSWORD
\getenv policy_reader_password AUTOOPS_POLICY_READER_DB_PASSWORD

BEGIN;

CREATE ROLE autoops_policy_writer LOGIN PASSWORD :'policy_writer_password';
CREATE ROLE autoops_policy_reader LOGIN PASSWORD :'policy_reader_password';
CREATE SCHEMA policy;
CREATE EXTENSION vector WITH SCHEMA policy VERSION '0.8.3';

CREATE TABLE policy.contract_clause (
    vendor_id varchar(64) NOT NULL,
    clause_id varchar(100) NOT NULL,
    doc_id varchar(64) NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    effective_from date NOT NULL,
    supersedes varchar(100)[] NOT NULL,
    document_sha256 varchar(64) NOT NULL CHECK (document_sha256 ~ '^[a-f0-9]{64}$'),
    body text CHECK (char_length(body) BETWEEN 1 AND 12000),
    page integer,
    bounds double precision[],
    PRIMARY KEY (vendor_id, clause_id),
    CHECK (num_nonnulls(body, page, bounds) IN (0, 3)),
    CHECK (page BETWEEN 1 AND 8),
    CHECK (cardinality(bounds) = 4 AND array_position(bounds, NULL) IS NULL
        AND 0 <= bounds[1] AND bounds[1] < bounds[3] AND bounds[3] <= 2000
        AND 0 <= bounds[2] AND bounds[2] < bounds[4] AND bounds[4] <= 2000)
);

CREATE INDEX ON policy.contract_clause (vendor_id, effective_from);

CREATE TABLE policy.clause_embedding (
    vendor_id varchar(64) NOT NULL,
    clause_id varchar(100) NOT NULL,
    model_sha256 varchar(64) NOT NULL CHECK (model_sha256 ~ '^[a-f0-9]{64}$'),
    embedding policy.vector(384) NOT NULL,
    PRIMARY KEY (vendor_id, clause_id, model_sha256),
    FOREIGN KEY (vendor_id, clause_id) REFERENCES policy.contract_clause (vendor_id, clause_id) ON DELETE CASCADE
);

GRANT USAGE ON SCHEMA policy TO autoops_policy_writer, autoops_policy_reader;
GRANT SELECT ON policy.contract_clause, policy.clause_embedding TO autoops_policy_reader;
GRANT SELECT, INSERT, DELETE ON policy.contract_clause TO autoops_policy_writer;
GRANT INSERT ON policy.clause_embedding TO autoops_policy_writer;

COMMIT;
