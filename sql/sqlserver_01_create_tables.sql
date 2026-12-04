-- =====================================================================
-- V2 Dispatch : SQL Server version of sql/01 + sql/02 (Snowflake)
-- Target      : 192.168.151.28  database DataV2  default schema dbo
-- Run with    : sqlcmd -S 192.168.151.28 -E -C -d DataV2 -i sql\sqlserver_01_create_tables.sql
-- Safe to re-run: creates only what is missing, nothing is dropped.
--
-- Type mapping from Snowflake:
--   VARIANT -> NVARCHAR(MAX) (no JSON check: invalid bodies must still be saved), TIMESTAMP_NTZ -> DATETIME2(3),
--   NUMBER(p,s) -> DECIMAL(p,s), BOOLEAN -> BIT, AUTOINCREMENT -> IDENTITY.
-- Unlike Snowflake, SQL Server enforces the PK / FK constraints.
-- Timestamps default to India time (server-independent).
-- =====================================================================
SET NOCOUNT ON;
SET XACT_ABORT ON;
GO

-- ---------------------------------------------------------------------
-- 1. Raw payload: every POST kept exactly as received (audit / replay)
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'dbo.ORDER_RAW', N'U') IS NULL
CREATE TABLE dbo.ORDER_RAW (
    LOAD_ID            VARCHAR(36)    NOT NULL,
    SALES_ORDER_CODE   VARCHAR(50)    NULL,
    VENDOR_NAME        VARCHAR(20)    NOT NULL,
    PAYLOAD            NVARCHAR(MAX)  NOT NULL,
    RECEIVED_AT        DATETIME2(3)   NOT NULL CONSTRAINT DF_ORDER_RAW_RECEIVED_AT
                           DEFAULT (CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))),
    PROCESS_STATUS     VARCHAR(20)    NULL CONSTRAINT DF_ORDER_RAW_PROCESS_STATUS DEFAULT ('RECEIVED'),
    ERROR_MESSAGE      VARCHAR(2000)  NULL,
    CONSTRAINT PK_ORDER_RAW PRIMARY KEY (LOAD_ID)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ORDER_RAW_SALES_ORDER_CODE' AND object_id = OBJECT_ID(N'dbo.ORDER_RAW'))
    CREATE INDEX IX_ORDER_RAW_SALES_ORDER_CODE ON dbo.ORDER_RAW (SALES_ORDER_CODE);
GO

-- ---------------------------------------------------------------------
-- 2. Order header (JSON ET_HEAD) incl. MPOS billing columns from sql/02
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'dbo.ORDER_HEAD', N'U') IS NULL
CREATE TABLE dbo.ORDER_HEAD (
    SALES_ORDER_CODE     VARCHAR(50)    NOT NULL,
    DISPLAY_ORDER_CODE   VARCHAR(50)    NULL,
    ST_CD                VARCHAR(10)    NULL,
    DISPLAY_ORDER_DATE   DATE           NULL,
    DISPLAY_ORDER_TIME   TIME(0)        NULL,
    CUSTOMER_CODE        VARCHAR(50)    NULL,
    CUSTOMER_NAME        NVARCHAR(200)  NULL,
    CUSTOMER_GST_NO      VARCHAR(15)    NULL,
    CHANNEL              VARCHAR(20)    NULL,
    NOTIFICATION_EMAIL   VARCHAR(200)   NULL,
    NOTIFICATION_MOBILE  VARCHAR(20)    NULL,
    CASH_ON_DELIVERY     VARCHAR(5)     NULL,
    IS_COD               BIT            NULL,
    PAYMENT_INSTRUMENT   VARCHAR(20)    NULL,
    SHIPPING_CHARGES     DECIMAL(12,2)  NULL CONSTRAINT DF_ORDER_HEAD_SHIPPING DEFAULT (0),
    GIFTWRAP_CHARGES     DECIMAL(12,2)  NULL CONSTRAINT DF_ORDER_HEAD_GIFTWRAP DEFAULT (0),
    COD_CHARGES          DECIMAL(12,2)  NULL CONSTRAINT DF_ORDER_HEAD_COD DEFAULT (0),
    PICK_FROM_STORE      VARCHAR(10)    NULL,
    PREIMIMIM_DELIVERY   VARCHAR(5)     NULL,      -- vendor spelling kept on purpose
    VENDOR_NAME          VARCHAR(20)    NOT NULL,
    ASSIGNED_STORE       VARCHAR(10)    NULL,
    ORDER_STATUS         VARCHAR(20)    NULL CONSTRAINT DF_ORDER_HEAD_STATUS DEFAULT ('NEW'),
    STATUS_UPDATED_AT    DATETIME2(3)   NULL,
    LAST_LOAD_ID         VARCHAR(36)    NULL,
    CREATED_AT           DATETIME2(3)   NOT NULL CONSTRAINT DF_ORDER_HEAD_CREATED_AT
                             DEFAULT (CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))),
    UPDATED_AT           DATETIME2(3)   NOT NULL CONSTRAINT DF_ORDER_HEAD_UPDATED_AT
                             DEFAULT (CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))),
    -- MPOS bill (sql/02)
    MPOS_BILL_NO         VARCHAR(50)    NULL,
    MPOS_BILL_DATE       DATE           NULL,
    MPOS_BILL_AMOUNT     DECIMAL(12,2)  NULL,
    BILLED_BY            NVARCHAR(100)  NULL,
    BILLED_AT            DATETIME2(3)   NULL,
    DELIVERED_AT         DATETIME2(3)   NULL,
    STORE_REMARKS        NVARCHAR(500)  NULL,
    CONSTRAINT PK_ORDER_HEAD PRIMARY KEY (SALES_ORDER_CODE)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ORDER_HEAD_STORE_STATUS' AND object_id = OBJECT_ID(N'dbo.ORDER_HEAD'))
    CREATE INDEX IX_ORDER_HEAD_STORE_STATUS ON dbo.ORDER_HEAD (ASSIGNED_STORE, ORDER_STATUS);
GO

-- ---------------------------------------------------------------------
-- 3. Order lines (JSON ET_ITEM[])
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'dbo.ORDER_ITEM', N'U') IS NULL
CREATE TABLE dbo.ORDER_ITEM (
    SALES_ORDER_CODE   VARCHAR(50)    NOT NULL,
    ITEM_NO            INT            NOT NULL,
    ITEM_SKU           VARCHAR(40)    NOT NULL,
    ST_CD              VARCHAR(10)    NULL,
    MRP                DECIMAL(12,2)  NULL,
    SALE_VALUE         DECIMAL(12,2)  NULL,
    DISCOUNT           DECIMAL(12,2)  NULL,
    SHIPPING_CHARGES   DECIMAL(12,2)  NULL CONSTRAINT DF_ORDER_ITEM_SHIPPING DEFAULT (0),
    CGST_RATE          DECIMAL(5,2)   NULL,
    SGST_RATE          DECIMAL(5,2)   NULL,
    IGST_RATE          DECIMAL(5,2)   NULL,
    CGST_VALUE         DECIMAL(12,2)  NULL,
    SGST_VALUE         DECIMAL(12,2)  NULL,
    IGST_VALUE         DECIMAL(12,2)  NULL,
    ITEM_STATUS        VARCHAR(20)    NULL CONSTRAINT DF_ORDER_ITEM_STATUS DEFAULT ('NEW'),
    ITEM_REMARKS       NVARCHAR(500)  NULL,
    LAST_LOAD_ID       VARCHAR(36)    NULL,
    CREATED_AT         DATETIME2(3)   NOT NULL CONSTRAINT DF_ORDER_ITEM_CREATED_AT
                           DEFAULT (CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))),
    UPDATED_AT         DATETIME2(3)   NOT NULL CONSTRAINT DF_ORDER_ITEM_UPDATED_AT
                           DEFAULT (CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))),
    CONSTRAINT PK_ORDER_ITEM PRIMARY KEY (SALES_ORDER_CODE, ITEM_NO),
    CONSTRAINT FK_ORDER_ITEM_HEAD FOREIGN KEY (SALES_ORDER_CODE)
        REFERENCES dbo.ORDER_HEAD (SALES_ORDER_CODE)
);
GO

-- ---------------------------------------------------------------------
-- 4. Bill-to / ship-to address (JSON ET_ADD)
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'dbo.ORDER_ADDRESS', N'U') IS NULL
CREATE TABLE dbo.ORDER_ADDRESS (
    SALES_ORDER_CODE      VARCHAR(50)    NOT NULL,
    BILL_TO_NAME1         NVARCHAR(200)  NULL,
    BILL_TO_NAME2         NVARCHAR(200)  NULL,
    BILL_TO_ADDRESSLINE1  NVARCHAR(500)  NULL,
    BILL_TO_ADDRESSLINE2  NVARCHAR(500)  NULL,
    BILL_TO_LATITUDE      DECIMAL(10,7)  NULL,
    BILL_TO_LONGITUDE     DECIMAL(10,7)  NULL,
    BILL_TO_CITY          NVARCHAR(100)  NULL,
    BILL_TO_STATE         NVARCHAR(100)  NULL,
    BILL_TO_COUNTRY       NVARCHAR(50)   NULL,
    BILL_TO_PINCODE       VARCHAR(10)    NULL,
    BILL_TO_PHONE         VARCHAR(20)    NULL,
    BILL_TO_EMAIL         VARCHAR(200)   NULL,
    SHIP_TO_NAME          NVARCHAR(200)  NULL,
    SHIP_TO_NAME1         NVARCHAR(200)  NULL,
    SHIP_TO_ADDRESSLINE1  NVARCHAR(500)  NULL,
    SHIP_TO_ADDRESSLINE2  NVARCHAR(500)  NULL,
    SHIP_TO_LATITUDE      DECIMAL(10,7)  NULL,
    SHIP_TO_LONGITUDE     DECIMAL(10,7)  NULL,
    SHIP_TO_CITY          NVARCHAR(100)  NULL,
    SHIP_TO_STATE         NVARCHAR(100)  NULL,
    SHIP_TO_COUNTRY       NVARCHAR(50)   NULL,
    SHIP_TO_PINCODE       VARCHAR(10)    NULL,
    SHIP_TO_PHONE         VARCHAR(20)    NULL,
    SHIP_TO_EMAIL         VARCHAR(200)   NULL,
    LAST_LOAD_ID          VARCHAR(36)    NULL,
    CREATED_AT            DATETIME2(3)   NOT NULL CONSTRAINT DF_ORDER_ADDRESS_CREATED_AT
                              DEFAULT (CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))),
    UPDATED_AT            DATETIME2(3)   NOT NULL CONSTRAINT DF_ORDER_ADDRESS_UPDATED_AT
                              DEFAULT (CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))),
    CONSTRAINT PK_ORDER_ADDRESS PRIMARY KEY (SALES_ORDER_CODE),
    CONSTRAINT FK_ORDER_ADDRESS_HEAD FOREIGN KEY (SALES_ORDER_CODE)
        REFERENCES dbo.ORDER_HEAD (SALES_ORDER_CODE)
);
GO

-- ---------------------------------------------------------------------
-- 5. Status history (sql/02): one row per status change
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'dbo.ORDER_STATUS_LOG', N'U') IS NULL
CREATE TABLE dbo.ORDER_STATUS_LOG (
    LOG_ID             BIGINT IDENTITY(1,1) NOT NULL,
    SALES_ORDER_CODE   VARCHAR(50)    NOT NULL,
    ST_CD              VARCHAR(10)    NULL,
    FROM_STATUS        VARCHAR(20)    NULL,
    TO_STATUS          VARCHAR(20)    NOT NULL,
    REMARKS            NVARCHAR(500)  NULL,
    CHANGED_BY         NVARCHAR(100)  NOT NULL,
    CHANGED_AT         DATETIME2(3)   NOT NULL CONSTRAINT DF_ORDER_STATUS_LOG_CHANGED_AT
                           DEFAULT (CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3))),
    CONSTRAINT PK_ORDER_STATUS_LOG PRIMARY KEY (LOG_ID)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ORDER_STATUS_LOG_ORDER' AND object_id = OBJECT_ID(N'dbo.ORDER_STATUS_LOG'))
    CREATE INDEX IX_ORDER_STATUS_LOG_ORDER ON dbo.ORDER_STATUS_LOG (SALES_ORDER_CODE, CHANGED_AT);
GO
