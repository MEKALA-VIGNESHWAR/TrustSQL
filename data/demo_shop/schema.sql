-- Deliberately messy schema for demo_shop (Section 7.1)
-- Traps included: abbreviated names, integer status codes, soft deletes,
-- duplicate customers, Y/N/NULL flags, category hierarchy, partial/nullable refunds,
-- multi-line orders (join explosion), and multiple payments per order.

CREATE TABLE IF NOT EXISTS city_mst (
    city_cd VARCHAR(10) PRIMARY KEY,
    city_nm VARCHAR(100) NOT NULL,
    state_nm VARCHAR(100) NOT NULL,
    region VARCHAR(30) NOT NULL
);

CREATE TABLE IF NOT EXISTS cat_mst (
    cat_id INTEGER PRIMARY KEY,
    cat_nm VARCHAR(100) NOT NULL,
    parent_cat_id INTEGER REFERENCES cat_mst(cat_id)
);

CREATE TABLE IF NOT EXISTS cust_mst (
    cust_id INTEGER PRIMARY KEY,
    nm VARCHAR(150) NOT NULL,
    ph VARCHAR(30) NOT NULL,
    reg_dt DATE NOT NULL,
    city_cd VARCHAR(10) NOT NULL REFERENCES city_mst(city_cd),
    flg_act CHAR(1) NULL
);

CREATE TABLE IF NOT EXISTS prod_mst (
    prod_id INTEGER PRIMARY KEY,
    prod_nm VARCHAR(150) NOT NULL,
    cat_id INTEGER NOT NULL REFERENCES cat_mst(cat_id),
    cost_prc NUMERIC(10, 2) NOT NULL,
    is_del BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS ord_hdr (
    ord_id INTEGER PRIMARY KEY,
    cust_id INTEGER NOT NULL REFERENCES cust_mst(cust_id),
    ord_dt TIMESTAMP NOT NULL,
    status_cd INTEGER NOT NULL,
    tot_amt NUMERIC(12, 2) NOT NULL,
    disc_amt NUMERIC(12, 2) NOT NULL DEFAULT 0.00,
    ship_amt NUMERIC(12, 2) NOT NULL DEFAULT 0.00
);

CREATE TABLE IF NOT EXISTS ord_dtl (
    dtl_id INTEGER PRIMARY KEY,
    ord_id INTEGER NOT NULL REFERENCES ord_hdr(ord_id),
    prod_id INTEGER NOT NULL REFERENCES prod_mst(prod_id),
    qty INTEGER NOT NULL,
    unit_prc NUMERIC(10, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS refund_txn (
    rf_id INTEGER PRIMARY KEY,
    ord_id INTEGER NOT NULL REFERENCES ord_hdr(ord_id),
    rf_amt NUMERIC(12, 2) NULL,
    rf_dt TIMESTAMP NULL
);

CREATE TABLE IF NOT EXISTS pay_txn (
    pay_id INTEGER PRIMARY KEY,
    ord_id INTEGER NOT NULL REFERENCES ord_hdr(ord_id),
    mode_cd VARCHAR(20) NOT NULL,
    pay_amt NUMERIC(12, 2) NOT NULL,
    pay_dt TIMESTAMP NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cust_city_cd ON cust_mst(city_cd);
CREATE INDEX IF NOT EXISTS idx_ord_hdr_cust_id ON ord_hdr(cust_id);
CREATE INDEX IF NOT EXISTS idx_ord_hdr_ord_dt ON ord_hdr(ord_dt);
CREATE INDEX IF NOT EXISTS idx_ord_hdr_status_cd ON ord_hdr(status_cd);
CREATE INDEX IF NOT EXISTS idx_ord_dtl_ord_id ON ord_dtl(ord_id);
CREATE INDEX IF NOT EXISTS idx_ord_dtl_prod_id ON ord_dtl(prod_id);
CREATE INDEX IF NOT EXISTS idx_refund_txn_ord_id ON refund_txn(ord_id);
CREATE INDEX IF NOT EXISTS idx_pay_txn_ord_id ON pay_txn(ord_id);
