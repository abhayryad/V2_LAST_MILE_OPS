-- =====================================================================
-- V2 Dispatch : store billing (MPOS bill) + status history
-- Run AFTER 01_create_tables.sql, same way: Snowsight > Run All.
-- Safe to re-run: only ADD COLUMN IF NOT EXISTS / CREATE IF NOT EXISTS.
-- =====================================================================

-- >>> Which environment? Change ONLY this line. <<<
SET ECOM_SCHEMA = 'V2RETAIL.ECOM_TEST';

USE SCHEMA IDENTIFIER($ECOM_SCHEMA);

-- MPOS bill the store made for this order
ALTER TABLE ORDER_HEAD ADD COLUMN IF NOT EXISTS MPOS_BILL_NO      VARCHAR(50);
ALTER TABLE ORDER_HEAD ADD COLUMN IF NOT EXISTS MPOS_BILL_DATE    DATE;
ALTER TABLE ORDER_HEAD ADD COLUMN IF NOT EXISTS MPOS_BILL_AMOUNT  NUMBER(12,2);
ALTER TABLE ORDER_HEAD ADD COLUMN IF NOT EXISTS BILLED_BY         VARCHAR(100);
ALTER TABLE ORDER_HEAD ADD COLUMN IF NOT EXISTS BILLED_AT         TIMESTAMP_NTZ;
ALTER TABLE ORDER_HEAD ADD COLUMN IF NOT EXISTS DELIVERED_AT      TIMESTAMP_NTZ;
ALTER TABLE ORDER_HEAD ADD COLUMN IF NOT EXISTS STORE_REMARKS     VARCHAR(500);

-- One row per status change: who, when, from -> to
CREATE TABLE IF NOT EXISTS ORDER_STATUS_LOG (
    LOG_ID             NUMBER(38,0)   AUTOINCREMENT START 1 INCREMENT 1,
    SALES_ORDER_CODE   VARCHAR(50)    NOT NULL,
    ST_CD              VARCHAR(10),                         -- store that made the change
    FROM_STATUS        VARCHAR(20),
    TO_STATUS          VARCHAR(20)    NOT NULL,
    REMARKS            VARCHAR(500),                        -- reject reason, bill note ...
    CHANGED_BY         VARCHAR(100)   NOT NULL,             -- staff name
    CHANGED_AT         TIMESTAMP_NTZ  DEFAULT CURRENT_TIMESTAMP(),
    CONSTRAINT PK_ORDER_STATUS_LOG PRIMARY KEY (LOG_ID)
)
COMMENT = 'Every order status change made from the store portal';
