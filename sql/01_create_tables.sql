-- =====================================================================
-- V2 Dispatch : e-commerce orders from portal vendors (UT / GH) to stores
-- Target      : V2RETAIL.ECOM_TEST (test) or V2RETAIL.ECOM (production),
--               chosen by the SET ECOM_SCHEMA line below
-- Phase 1     : ORDER_RAW, ORDER_HEAD, ORDER_ITEM, ORDER_ADDRESS
--
-- How to run  : Snowsight > new worksheet > paste this file > Run All
--               (Ctrl+Shift+Enter) with a role that can create schemas
--               in V2RETAIL.
-- Safe to re-run: only CREATE ... IF NOT EXISTS, nothing is dropped.
--
-- Column names match the vendor JSON keys (ET_HEAD / ET_ADD / ET_ITEM)
-- so the API can map them 1:1. Fields we don't split into columns stay
-- in the raw payload in ORDER_RAW.
--
-- Note: standard Snowflake tables do NOT enforce PRIMARY KEY / UNIQUE /
-- FOREIGN KEY. The API writes with MERGE on the key so a re-sent order
-- updates instead of duplicating.
--
-- Later phases (not in this script): STORE_CONFIG, ORDER_ASSIGNMENT,
-- ORDER_STATUS_LOG, rider / delivery and MPOS bill columns.
-- =====================================================================

-- >>> Which environment? Change ONLY this line. <<<
--     Test       : 'V2RETAIL.ECOM_TEST'
--     Production : 'V2RETAIL.ECOM'
SET ECOM_SCHEMA = 'V2RETAIL.ECOM_TEST';

CREATE SCHEMA IF NOT EXISTS IDENTIFIER($ECOM_SCHEMA)
  COMMENT = 'V2 Dispatch: e-com orders from portal vendors and store fulfilment status';

USE SCHEMA IDENTIFIER($ECOM_SCHEMA);

-- ---------------------------------------------------------------------
-- 1. Raw payload: every POST kept exactly as received (audit / replay)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ORDER_RAW (
    LOAD_ID            VARCHAR(36)    NOT NULL,             -- UUID made by the API
    SALES_ORDER_CODE   VARCHAR(50),                         -- NULL if the JSON had none
    VENDOR_NAME        VARCHAR(20)    NOT NULL,             -- UT / GH: who sent it (from the API key)
    PAYLOAD            VARIANT        NOT NULL,             -- full JSON body
    RECEIVED_AT        TIMESTAMP_NTZ  DEFAULT CURRENT_TIMESTAMP(),
    PROCESS_STATUS     VARCHAR(20)    DEFAULT 'RECEIVED',   -- RECEIVED / LOADED / REJECTED
    ERROR_MESSAGE      VARCHAR(2000),
    CONSTRAINT PK_ORDER_RAW PRIMARY KEY (LOAD_ID)
)
COMMENT = 'Every order JSON received from portal vendors, unchanged';

-- ---------------------------------------------------------------------
-- 2. Order header  (JSON ET_HEAD)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ORDER_HEAD (
    SALES_ORDER_CODE     VARCHAR(50)    NOT NULL,
    DISPLAY_ORDER_CODE   VARCHAR(50),
    ST_CD                VARCHAR(10),                       -- store suggested by vendor (routing decides)
    DISPLAY_ORDER_DATE   DATE,                              -- JSON '20260716'
    DISPLAY_ORDER_TIME   TIME,                              -- JSON '143000'
    CUSTOMER_CODE        VARCHAR(50),
    CUSTOMER_NAME        VARCHAR(200),
    CUSTOMER_GST_NO      VARCHAR(15),
    CHANNEL              VARCHAR(20),
    NOTIFICATION_EMAIL   VARCHAR(200),
    NOTIFICATION_MOBILE  VARCHAR(20),
    CASH_ON_DELIVERY     VARCHAR(5),                        -- as sent: X / YES / NO / blank
    IS_COD               BOOLEAN,                           -- cleaned: X or YES = TRUE
    PAYMENT_INSTRUMENT   VARCHAR(20),                       -- COD / PREPAID / UPI
    SHIPPING_CHARGES     NUMBER(12,2)   DEFAULT 0,
    GIFTWRAP_CHARGES     NUMBER(12,2)   DEFAULT 0,
    COD_CHARGES          NUMBER(12,2)   DEFAULT 0,
    PICK_FROM_STORE      VARCHAR(10),
    PREIMIMIM_DELIVERY   VARCHAR(5),                        -- vendor spelling kept on purpose
    VENDOR_NAME          VARCHAR(20)    NOT NULL,           -- UT / GH: set by the API from the
                                                            -- caller's API key, never from the JSON
    -- fulfilment (filled by our system, not by the vendor)
    ASSIGNED_STORE       VARCHAR(10),                       -- set by routing
    ORDER_STATUS         VARCHAR(20)    DEFAULT 'NEW',
    STATUS_UPDATED_AT    TIMESTAMP_NTZ,
    -- load audit
    LAST_LOAD_ID         VARCHAR(36),                       -- latest ORDER_RAW row for this order
    CREATED_AT           TIMESTAMP_NTZ  DEFAULT CURRENT_TIMESTAMP(),
    UPDATED_AT           TIMESTAMP_NTZ  DEFAULT CURRENT_TIMESTAMP(),
    CONSTRAINT PK_ORDER_HEAD PRIMARY KEY (SALES_ORDER_CODE)
)
COMMENT = 'E-com order header from vendor JSON ET_HEAD, plus fulfilment status';

-- ---------------------------------------------------------------------
-- 3. Order lines  (JSON ET_ITEM[])
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ORDER_ITEM (
    SALES_ORDER_CODE   VARCHAR(50)    NOT NULL,
    ITEM_NO            NUMBER(6,0)    NOT NULL,             -- JSON '01' stored as 1
    ITEM_SKU           VARCHAR(40)    NOT NULL,
    ST_CD              VARCHAR(10),
    MRP                NUMBER(12,2),
    SALE_VALUE         NUMBER(12,2),
    DISCOUNT           NUMBER(12,2),
    SHIPPING_CHARGES   NUMBER(12,2)   DEFAULT 0,
    CGST_RATE          NUMBER(5,2),                         -- JSON sends text '2.5'
    SGST_RATE          NUMBER(5,2),
    IGST_RATE          NUMBER(5,2),
    CGST_VALUE         NUMBER(12,2),
    SGST_VALUE         NUMBER(12,2),
    IGST_VALUE         NUMBER(12,2),
    -- fulfilment per line (lets a store mark one line not found)
    ITEM_STATUS        VARCHAR(20)    DEFAULT 'NEW',
    ITEM_REMARKS       VARCHAR(500),
    -- load audit
    LAST_LOAD_ID       VARCHAR(36),
    CREATED_AT         TIMESTAMP_NTZ  DEFAULT CURRENT_TIMESTAMP(),
    UPDATED_AT         TIMESTAMP_NTZ  DEFAULT CURRENT_TIMESTAMP(),
    CONSTRAINT PK_ORDER_ITEM PRIMARY KEY (SALES_ORDER_CODE, ITEM_NO),
    CONSTRAINT FK_ORDER_ITEM_HEAD FOREIGN KEY (SALES_ORDER_CODE)
        REFERENCES ORDER_HEAD (SALES_ORDER_CODE)
)
COMMENT = 'E-com order lines from vendor JSON ET_ITEM';

-- ---------------------------------------------------------------------
-- 4. Bill-to / ship-to address  (JSON ET_ADD)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ORDER_ADDRESS (
    SALES_ORDER_CODE      VARCHAR(50)    NOT NULL,
    BILL_TO_NAME1         VARCHAR(200),
    BILL_TO_NAME2         VARCHAR(200),
    BILL_TO_ADDRESSLINE1  VARCHAR(500),
    BILL_TO_ADDRESSLINE2  VARCHAR(500),
    BILL_TO_LATITUDE      NUMBER(10,7),
    BILL_TO_LONGITUDE     NUMBER(10,7),
    BILL_TO_CITY          VARCHAR(100),
    BILL_TO_STATE         VARCHAR(100),
    BILL_TO_COUNTRY       VARCHAR(50),
    BILL_TO_PINCODE       VARCHAR(10),
    BILL_TO_PHONE         VARCHAR(20),
    BILL_TO_EMAIL         VARCHAR(200),
    SHIP_TO_NAME          VARCHAR(200),
    SHIP_TO_NAME1         VARCHAR(200),
    SHIP_TO_ADDRESSLINE1  VARCHAR(500),
    SHIP_TO_ADDRESSLINE2  VARCHAR(500),
    SHIP_TO_LATITUDE      NUMBER(10,7),                     -- used for nearest-store routing
    SHIP_TO_LONGITUDE     NUMBER(10,7),
    SHIP_TO_CITY          VARCHAR(100),
    SHIP_TO_STATE         VARCHAR(100),
    SHIP_TO_COUNTRY       VARCHAR(50),
    SHIP_TO_PINCODE       VARCHAR(10),                      -- routing fallback when no lat/long
    SHIP_TO_PHONE         VARCHAR(20),
    SHIP_TO_EMAIL         VARCHAR(200),
    -- load audit
    LAST_LOAD_ID          VARCHAR(36),
    CREATED_AT            TIMESTAMP_NTZ  DEFAULT CURRENT_TIMESTAMP(),
    UPDATED_AT            TIMESTAMP_NTZ  DEFAULT CURRENT_TIMESTAMP(),
    CONSTRAINT PK_ORDER_ADDRESS PRIMARY KEY (SALES_ORDER_CODE),
    CONSTRAINT FK_ORDER_ADDRESS_HEAD FOREIGN KEY (SALES_ORDER_CODE)
        REFERENCES ORDER_HEAD (SALES_ORDER_CODE)
)
COMMENT = 'E-com bill-to / ship-to address from vendor JSON ET_ADD';
