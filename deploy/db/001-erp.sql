\set ON_ERROR_STOP on
\getenv erp_password AUTOOPS_ERP_DB_PASSWORD
BEGIN;

CREATE ROLE autoops_erp LOGIN PASSWORD :'erp_password';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA erp;

CREATE TABLE erp.ledger (
    "Id" integer PRIMARY KEY CHECK ("Id" = 1),
    "Version" bigint NOT NULL CHECK ("Version" > 0)
);
INSERT INTO erp.ledger ("Id", "Version") VALUES (1, 1);

CREATE TABLE erp.purchase_orders (
    "Id" varchar(64) PRIMARY KEY,
    "VendorId" varchar(64) NOT NULL,
    "Status" varchar(6) NOT NULL CHECK ("Status" IN ('OPEN', 'CLOSED')),
    "Document" jsonb NOT NULL
);
CREATE INDEX ON erp.purchase_orders ("VendorId", "Status", "Id");

CREATE TABLE erp.invoices (
    "Id" varchar(64) PRIMARY KEY,
    "VendorId" varchar(64) NOT NULL,
    "InvoiceNumber" varchar(64) NOT NULL,
    "Status" varchar(16) NOT NULL CHECK ("Status" IN (
        'PENDING', 'HELD', 'RELEASED', 'SHORT_PAID', 'REJECTED', 'CREDIT_REQUESTED'
    )),
    "Version" bigint NOT NULL CHECK ("Version" > 0),
    "Document" jsonb NOT NULL
);
CREATE INDEX ON erp.invoices ("VendorId", "Id");
CREATE UNIQUE INDEX once_released_per_vendor_invoice ON erp.invoices ("VendorId", "InvoiceNumber")
    WHERE "Status" IN ('RELEASED', 'SHORT_PAID');

CREATE TABLE erp.goods_receipts (
    "Number" varchar(64) PRIMARY KEY,
    "ContentHash" varchar(64) NOT NULL CHECK ("ContentHash" ~ '^[0-9a-f]{64}$'),
    "Document" jsonb NOT NULL
);

CREATE TABLE erp.receipt_orders (
    "OrderId" varchar(64) REFERENCES erp.purchase_orders ("Id"),
    "Number" varchar(64) REFERENCES erp.goods_receipts ("Number"),
    PRIMARY KEY ("OrderId", "Number")
);

CREATE TABLE erp.actions (
    "Id" varchar(32) PRIMARY KEY,
    "InvoiceId" varchar(64) NOT NULL REFERENCES erp.invoices ("Id"),
    "Key" varchar(64) NOT NULL UNIQUE CHECK ("Key" ~ '^[0-9a-f]{64}$'),
    "RequestHash" varchar(64) NOT NULL CHECK ("RequestHash" ~ '^[0-9a-f]{64}$'),
    "Result" jsonb NOT NULL
);
CREATE INDEX ON erp.actions ("InvoiceId");

GRANT USAGE ON SCHEMA erp TO autoops_erp;
GRANT SELECT ON ALL TABLES IN SCHEMA erp TO autoops_erp;
GRANT INSERT ON erp.purchase_orders, erp.invoices, erp.goods_receipts, erp.receipt_orders, erp.actions TO autoops_erp;
GRANT UPDATE ("Version") ON erp.ledger TO autoops_erp;
GRANT UPDATE ("Version", "Status") ON erp.invoices TO autoops_erp;
COMMIT;
