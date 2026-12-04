-- =====================================================================
-- Same order tables + procedures as sqlserver_01 / sqlserver_02, but in
-- schema ECOM_TEST of DataV2 (a second copy next to the dbo one).
-- Run with: sqlcmd -S 192.168.151.28 -E -C -d DataV2 -i sql\sqlserver_ECOM_TEST_setup.sql
-- Generated from the dbo scripts: change those, then re-make this one.
-- Safe to re-run.
-- =====================================================================
SET NOCOUNT ON;
GO
IF SCHEMA_ID(N'ECOM_TEST') IS NULL
    EXEC (N'CREATE SCHEMA ECOM_TEST AUTHORIZATION dbo');
GO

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
IF OBJECT_ID(N'ECOM_TEST.ORDER_RAW', N'U') IS NULL
CREATE TABLE ECOM_TEST.ORDER_RAW (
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
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ORDER_RAW_SALES_ORDER_CODE' AND object_id = OBJECT_ID(N'ECOM_TEST.ORDER_RAW'))
    CREATE INDEX IX_ORDER_RAW_SALES_ORDER_CODE ON ECOM_TEST.ORDER_RAW (SALES_ORDER_CODE);
GO

-- ---------------------------------------------------------------------
-- 2. Order header (JSON ET_HEAD) incl. MPOS billing columns from sql/02
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'ECOM_TEST.ORDER_HEAD', N'U') IS NULL
CREATE TABLE ECOM_TEST.ORDER_HEAD (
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
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ORDER_HEAD_STORE_STATUS' AND object_id = OBJECT_ID(N'ECOM_TEST.ORDER_HEAD'))
    CREATE INDEX IX_ORDER_HEAD_STORE_STATUS ON ECOM_TEST.ORDER_HEAD (ASSIGNED_STORE, ORDER_STATUS);
GO

-- ---------------------------------------------------------------------
-- 3. Order lines (JSON ET_ITEM[])
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'ECOM_TEST.ORDER_ITEM', N'U') IS NULL
CREATE TABLE ECOM_TEST.ORDER_ITEM (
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
        REFERENCES ECOM_TEST.ORDER_HEAD (SALES_ORDER_CODE)
);
GO

-- ---------------------------------------------------------------------
-- 4. Bill-to / ship-to address (JSON ET_ADD)
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'ECOM_TEST.ORDER_ADDRESS', N'U') IS NULL
CREATE TABLE ECOM_TEST.ORDER_ADDRESS (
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
        REFERENCES ECOM_TEST.ORDER_HEAD (SALES_ORDER_CODE)
);
GO

-- ---------------------------------------------------------------------
-- 5. Status history (sql/02): one row per status change
-- ---------------------------------------------------------------------
IF OBJECT_ID(N'ECOM_TEST.ORDER_STATUS_LOG', N'U') IS NULL
CREATE TABLE ECOM_TEST.ORDER_STATUS_LOG (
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
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ORDER_STATUS_LOG_ORDER' AND object_id = OBJECT_ID(N'ECOM_TEST.ORDER_STATUS_LOG'))
    CREATE INDEX IX_ORDER_STATUS_LOG_ORDER ON ECOM_TEST.ORDER_STATUS_LOG (SALES_ORDER_CODE, CHANGED_AT);
GO

GO

-- =====================================================================
-- V2 Dispatch : order distribution inside SQL Server
-- Target      : 192.168.151.28  database DataV2  default schema dbo
-- Run with    : sqlcmd -S 192.168.151.28 -E -C -d DataV2 -i sql\sqlserver_02_order_procs.sql
-- Safe to re-run (CREATE OR ALTER).
--
-- Does in T-SQL what app/models.py + app/repository.py do in Python, so
-- any API (Azure, .NET, Data API builder ...) only has to hand over the
-- JSON. Three ways to use it:
--
--   A. API calls ONE procedure and returns its result row as the reply:
--        EXEC ECOM_TEST.usp_ECOMM_ORDER_POST @VENDOR = 'UT', @PAYLOAD = N'{...}';
--
--   B. API only INSERTs into ECOM_TEST.ORDER_RAW (PROCESS_STATUS 'RECEIVED'),
--      and a SQL Agent job runs every minute:
--        EXEC ECOM_TEST.usp_PROCESS_PENDING_ORDERS;
--
--   C. Re-process one stored payload by hand:
--        EXEC ECOM_TEST.usp_PROCESS_ORDER_RAW @LOAD_ID = '...';
--
-- Result row (same fields as the Python API reply):
--   STATUS, HTTP_STATUS, ACTION, ERROR_CODE, MESSAGE, SALES_ORDER_CODE,
--   VENDOR, ITEMS, LOAD_ID, ERRORS (JSON list of {field, message})
-- =====================================================================
SET NOCOUNT ON;
GO

CREATE OR ALTER PROCEDURE ECOM_TEST.usp_PROCESS_ORDER_RAW
    @LOAD_ID       VARCHAR(36),
    @RETURN_RESULT BIT = 1
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    DECLARE @payload NVARCHAR(MAX), @vendor VARCHAR(20), @code NVARCHAR(4000);
    DECLARE @http INT, @status VARCHAR(10), @action VARCHAR(10), @errcode VARCHAR(40),
            @msg NVARCHAR(2000), @items INT, @errjson NVARCHAR(MAX);

    SELECT @payload = PAYLOAD, @vendor = VENDOR_NAME
    FROM ECOM_TEST.ORDER_RAW WHERE LOAD_ID = @LOAD_ID;
    IF @@ROWCOUNT = 0
        THROW 50001, 'LOAD_ID not found in ECOM_TEST.ORDER_RAW', 1;

    DECLARE @err TABLE (seq INT IDENTITY, field NVARCHAR(200), message NVARCHAR(500));

    -- -----------------------------------------------------------------
    -- 1. Shape: ET_HEAD / ET_ADD may come as a one-element list,
    --    ET_ITEM may come as a single object.
    -- -----------------------------------------------------------------
    DECLARE @head NVARCHAR(MAX), @add NVARCHAR(MAX), @itemsJson NVARCHAR(MAX),
            @ht INT, @at INT, @it INT, @n INT;

    IF ISJSON(@payload) = 0
    BEGIN
        SELECT @http = 400, @errcode = 'INVALID_JSON', @msg = N'body is not valid JSON';
        GOTO reject;
    END
    IF LEFT(LTRIM(@payload), 1) <> N'{'
    BEGIN
        INSERT @err VALUES (N'body', N'Input should be a valid dictionary or object');
        GOTO invalid;
    END

    SELECT @ht = [type], @head = [value] FROM OPENJSON(@payload) WHERE [key] = N'ET_HEAD';
    SELECT @at = [type], @add  = [value] FROM OPENJSON(@payload) WHERE [key] = N'ET_ADD';
    SELECT @it = [type], @itemsJson = [value] FROM OPENJSON(@payload) WHERE [key] = N'ET_ITEM';

    IF @ht = 4
    BEGIN
        SELECT @n = COUNT(*) FROM OPENJSON(@head);
        IF @n > 1 INSERT @err VALUES (N'body', CONCAT(N'ET_HEAD must hold one record, got ', @n));
        SELECT @ht = [type], @head = [value] FROM OPENJSON(@head) WHERE [key] = N'0';
        IF @n = 0 SELECT @ht = NULL, @head = NULL;
    END
    IF @at = 4
    BEGIN
        SELECT @n = COUNT(*) FROM OPENJSON(@add);
        IF @n > 1 INSERT @err VALUES (N'body', CONCAT(N'ET_ADD must hold one record, got ', @n));
        SELECT @at = [type], @add = [value] FROM OPENJSON(@add) WHERE [key] = N'0';
        IF @n = 0 SELECT @at = NULL, @add = NULL;
    END
    IF @it = 5 SELECT @itemsJson = N'[' + @itemsJson + N']', @it = 4;

    IF @ht IS NULL OR @ht = 0 INSERT @err VALUES (N'ET_HEAD', N'Field required');
    ELSE IF @ht <> 5 INSERT @err VALUES (N'ET_HEAD', N'Input should be a valid dictionary or object');
    IF @at IS NOT NULL AND @at NOT IN (0, 5) INSERT @err VALUES (N'ET_ADD', N'Input should be a valid dictionary or object');
    IF @it IS NULL OR @it = 0 INSERT @err VALUES (N'ET_ITEM', N'Field required');
    ELSE IF @it <> 4 INSERT @err VALUES (N'ET_ITEM', N'Input should be a valid list');
    ELSE
    BEGIN
        SELECT @n = COUNT(*) FROM OPENJSON(@itemsJson);
        IF @n = 0 INSERT @err VALUES (N'ET_ITEM', N'List should have at least 1 item after validation, not 0');
        IF @n > 500 INSERT @err VALUES (N'ET_ITEM', CONCAT(N'List should have at most 500 items after validation, not ', @n));
        INSERT @err SELECT CONCAT(N'ET_ITEM[', [key], N']'), N'Input should be a valid dictionary or object'
        FROM OPENJSON(@itemsJson) WHERE [type] <> 5;
    END
    IF EXISTS (SELECT 1 FROM @err) GOTO invalid;

    -- -----------------------------------------------------------------
    -- 2. Field list: block, name, kind, max length, required
    -- -----------------------------------------------------------------
    DECLARE @meta TABLE (blk CHAR(4), k VARCHAR(40), kind VARCHAR(5), maxlen INT, req BIT,
                         PRIMARY KEY (blk, k));
    INSERT @meta VALUES
      ('HEAD','SALES_ORDER_CODE','TEXT',50,1), ('HEAD','DISPLAY_ORDER_CODE','TEXT',50,0),
      ('HEAD','ST_CD','TEXT',10,0), ('HEAD','DISPLAY_ORDER_DATE','DATE',NULL,0),
      ('HEAD','DISPLAY_ORDER_TIME','TIME',NULL,0), ('HEAD','CUSTOMER_CODE','TEXT',50,0),
      ('HEAD','CUSTOMER_NAME','TEXT',200,0), ('HEAD','CUSTOMER_GST_NO','TEXT',15,0),
      ('HEAD','CHANNEL','TEXT',20,0), ('HEAD','NOTIFICATION_EMAIL','TEXT',200,0),
      ('HEAD','NOTIFICATION_MOBILE','TEXT',20,0), ('HEAD','CASH_ON_DELIVERY','COD',5,0),
      ('HEAD','PAYMENT_INSTRUMENT','TEXT',20,0), ('HEAD','SHIPPING_CHARGES','MONEY',NULL,0),
      ('HEAD','GIFTWRAP_CHARGES','MONEY',NULL,0), ('HEAD','COD_CHARGES','MONEY',NULL,0),
      ('HEAD','PICK_FROM_STORE','TEXT',10,0), ('HEAD','PREIMIMIM_DELIVERY','TEXT',5,0),
      ('ITEM','ITEM_NO','INO',NULL,1), ('ITEM','ITEM_SKU','TEXT',40,1), ('ITEM','ST_CD','TEXT',10,0),
      ('ITEM','MRP','MONEY',NULL,0), ('ITEM','SALE_VALUE','MONEY',NULL,0), ('ITEM','DISCOUNT','MONEY',NULL,0),
      ('ITEM','SHIPPING_CHARGES','MONEY',NULL,0),
      ('ITEM','CGST_RATE','RATE',NULL,0), ('ITEM','SGST_RATE','RATE',NULL,0), ('ITEM','IGST_RATE','RATE',NULL,0),
      ('ITEM','CGST_VALUE','MONEY',NULL,0), ('ITEM','SGST_VALUE','MONEY',NULL,0), ('ITEM','IGST_VALUE','MONEY',NULL,0),
      ('ADDR','BILL_TO_NAME1','TEXT',200,0), ('ADDR','BILL_TO_NAME2','TEXT',200,0),
      ('ADDR','BILL_TO_ADDRESSLINE1','TEXT',500,0), ('ADDR','BILL_TO_ADDRESSLINE2','TEXT',500,0),
      ('ADDR','BILL_TO_LATITUDE','COORD',NULL,0), ('ADDR','BILL_TO_LONGITUDE','COORD',NULL,0),
      ('ADDR','BILL_TO_CITY','TEXT',100,0), ('ADDR','BILL_TO_STATE','TEXT',100,0),
      ('ADDR','BILL_TO_COUNTRY','TEXT',50,0), ('ADDR','BILL_TO_PINCODE','TEXT',10,0),
      ('ADDR','BILL_TO_PHONE','TEXT',20,0), ('ADDR','BILL_TO_EMAIL','TEXT',200,0),
      ('ADDR','SHIP_TO_NAME','TEXT',200,0), ('ADDR','SHIP_TO_NAME1','TEXT',200,0),
      ('ADDR','SHIP_TO_ADDRESSLINE1','TEXT',500,0), ('ADDR','SHIP_TO_ADDRESSLINE2','TEXT',500,0),
      ('ADDR','SHIP_TO_LATITUDE','COORD',NULL,0), ('ADDR','SHIP_TO_LONGITUDE','COORD',NULL,0),
      ('ADDR','SHIP_TO_CITY','TEXT',100,0), ('ADDR','SHIP_TO_STATE','TEXT',100,0),
      ('ADDR','SHIP_TO_COUNTRY','TEXT',50,0), ('ADDR','SHIP_TO_PINCODE','TEXT',10,0),
      ('ADDR','SHIP_TO_PHONE','TEXT',20,0), ('ADDR','SHIP_TO_EMAIL','TEXT',200,0);

    -- -----------------------------------------------------------------
    -- 3. Every known field as text (unknown fields are ignored; they stay
    --    in ORDER_RAW.PAYLOAD)
    -- -----------------------------------------------------------------
    DECLARE @v TABLE (blk CHAR(4), idx INT, k VARCHAR(40), kind VARCHAR(5), maxlen INT,
                      jtype INT, txt NVARCHAR(MAX), num DECIMAL(38,10), val NVARCHAR(4000), path NVARCHAR(200));

    INSERT @v (blk, idx, k, kind, maxlen, jtype, txt)
    SELECT 'HEAD', 0, m.k, m.kind, m.maxlen, j.[type], j.[value]
    FROM OPENJSON(@head) j JOIN @meta m ON m.blk = 'HEAD' AND m.k = j.[key] COLLATE DATABASE_DEFAULT;

    IF @at = 5
        INSERT @v (blk, idx, k, kind, maxlen, jtype, txt)
        SELECT 'ADDR', 0, m.k, m.kind, m.maxlen, j.[type], j.[value]
        FROM OPENJSON(@add) j JOIN @meta m ON m.blk = 'ADDR' AND m.k = j.[key] COLLATE DATABASE_DEFAULT;

    INSERT @v (blk, idx, k, kind, maxlen, jtype, txt)
    SELECT 'ITEM', CAST(i.[key] AS INT), m.k, m.kind, m.maxlen, j.[type], j.[value]
    FROM OPENJSON(@itemsJson) i
    CROSS APPLY OPENJSON(i.[value]) j
    JOIN @meta m ON m.blk = 'ITEM' AND m.k = j.[key] COLLATE DATABASE_DEFAULT;

    UPDATE @v SET path = CASE blk WHEN 'HEAD' THEN N'ET_HEAD.' WHEN 'ADDR' THEN N'ET_ADD.'
                                  ELSE CONCAT(N'ET_ITEM[', idx, N'].') END + k;

    -- true/false, objects and lists are not accepted for any field
    INSERT @err SELECT path, CASE jtype WHEN 3 THEN N'expected a value, got true/false'
                                        ELSE N'expected a value, got an object or list' END
    FROM @v WHERE jtype IN (3, 4, 5);
    DELETE @v WHERE jtype IN (3, 4, 5);

    -- blank -> NULL, numbers -> decimal
    UPDATE @v SET txt = NULLIF(LTRIM(RTRIM(txt)), N'');
    UPDATE @v SET num = COALESCE(TRY_CONVERT(DECIMAL(38,10), txt),
                                 TRY_CONVERT(DECIMAL(38,10), TRY_CONVERT(FLOAT, txt)))
    WHERE txt IS NOT NULL AND (kind IN ('MONEY','RATE','COORD','INO') OR jtype = 2);

    -- -----------------------------------------------------------------
    -- 4. Check and clean each value into val (canonical text)
    -- -----------------------------------------------------------------
    -- text: a number sent as 201301.0 is kept as "201301"
    UPDATE @v SET val = CASE WHEN jtype = 2 AND num IS NOT NULL AND num = FLOOR(num)
                             THEN CONVERT(NVARCHAR(40), CONVERT(DECIMAL(38,0), num)) ELSE txt END
    WHERE kind IN ('TEXT','COD');
    INSERT @err SELECT path, CONCAT(N'String should have at most ', maxlen, N' characters')
    FROM @v WHERE kind IN ('TEXT','COD') AND LEN(val) > maxlen;

    -- COD flag
    UPDATE @v SET val = UPPER(val) WHERE kind = 'COD';
    INSERT @err SELECT path, CONCAT(N'Value error, CASH_ON_DELIVERY must be X / YES / NO, got ''', val, N'''')
    FROM @v WHERE kind = 'COD' AND val IS NOT NULL
      AND val NOT IN (N'X', N'YES', N'Y', N'TRUE', N'1', N'NO', N'N', N'FALSE', N'0');

    -- dates: 20260716, 2026-07-16, 16.07.2026
    UPDATE @v SET val = CONVERT(NVARCHAR(10), CASE
            WHEN txt LIKE '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' THEN TRY_CONVERT(DATE, txt, 112)
            WHEN txt LIKE '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' THEN TRY_CONVERT(DATE, txt, 23)
            WHEN txt LIKE '[0-9][0-9].[0-9][0-9].[0-9][0-9][0-9][0-9]' THEN TRY_CONVERT(DATE, txt, 104)
        END, 23)
    WHERE kind = 'DATE' AND txt IS NOT NULL;
    INSERT @err SELECT path, CONCAT(N'Value error, date must be YYYYMMDD, got ''', txt, N'''')
    FROM @v WHERE kind = 'DATE' AND txt IS NOT NULL AND val IS NULL;

    -- times: 143000, 93000, 14:30:00, 14:30
    UPDATE @v SET val = CONVERT(NVARCHAR(8), CASE
            WHEN txt NOT LIKE '%[^0-9]%' AND LEN(txt) <= 6
                THEN TRY_CONVERT(TIME(0), STUFF(STUFF(RIGHT(N'000000' + txt, 6), 5, 0, N':'), 3, 0, N':'))
            WHEN txt LIKE '[0-9][0-9]:[0-9][0-9]:[0-9][0-9]' OR txt LIKE '[0-9][0-9]:[0-9][0-9]'
                THEN TRY_CONVERT(TIME(0), txt)
        END, 108)
    WHERE kind = 'TIME' AND txt IS NOT NULL;
    INSERT @err SELECT path, CONCAT(N'Value error, time must be HHMMSS, got ''', txt, N'''')
    FROM @v WHERE kind = 'TIME' AND txt IS NOT NULL AND val IS NULL;

    -- numbers
    INSERT @err SELECT path, CONCAT(N'Value error, not a number: ''', txt, N'''')
    FROM @v WHERE kind IN ('MONEY','RATE','COORD') AND txt IS NOT NULL AND num IS NULL;
    INSERT @err SELECT path, N'Decimal input should have no more than 12 digits in total'
    FROM @v WHERE kind = 'MONEY' AND ABS(num) >= 10000000000;
    INSERT @err SELECT path, N'Decimal input should have no more than 2 decimal places'
    FROM @v WHERE kind IN ('MONEY','RATE') AND num <> ROUND(num, 2);
    INSERT @err SELECT path, CASE WHEN num < 0 THEN N'Input should be greater than or equal to 0'
                                  ELSE N'Input should be less than or equal to 100' END
    FROM @v WHERE kind = 'RATE' AND (num < 0 OR num > 100);
    INSERT @err SELECT path, CASE WHEN num < -180 THEN N'Input should be greater than or equal to -180'
                                  ELSE N'Input should be less than or equal to 180' END
    FROM @v WHERE kind = 'COORD' AND (num < -180 OR num > 180);
    INSERT @err SELECT path, N'Decimal input should have no more than 7 decimal places'
    FROM @v WHERE kind = 'COORD' AND num <> ROUND(num, 7);
    UPDATE @v SET val = CONVERT(NVARCHAR(60), num) WHERE kind IN ('MONEY','RATE','COORD');

    -- ITEM_NO: "01" -> 1
    INSERT @err SELECT path, CASE
            WHEN num IS NULL THEN CONCAT(N'Value error, ITEM_NO must be a number, got ''', txt, N'''')
            WHEN num <> FLOOR(num) THEN CONCAT(N'Value error, ITEM_NO must be a whole number, got ''', txt, N'''')
            WHEN num < 1 THEN N'Input should be greater than or equal to 1'
            ELSE N'Input should be less than or equal to 999999' END
    FROM @v WHERE kind = 'INO' AND txt IS NOT NULL
      AND (num IS NULL OR num <> FLOOR(num) OR num < 1 OR num > 999999);
    UPDATE @v SET val = CONVERT(NVARCHAR(10), CONVERT(INT, num))
    WHERE kind = 'INO' AND num = FLOOR(num) AND num BETWEEN 1 AND 999999;

    -- required fields
    INSERT @err SELECT N'ET_HEAD.' + m.k, N'Field required'
    FROM @meta m WHERE m.blk = 'HEAD' AND m.req = 1
      AND NOT EXISTS (SELECT 1 FROM @v v WHERE v.blk = 'HEAD' AND v.k = m.k AND v.txt IS NOT NULL);
    INSERT @err SELECT CONCAT(N'ET_ITEM[', i.[key], N'].', m.k), N'Field required'
    FROM OPENJSON(@itemsJson) i CROSS JOIN @meta m
    WHERE m.blk = 'ITEM' AND m.req = 1
      AND NOT EXISTS (SELECT 1 FROM @v v WHERE v.blk = 'ITEM' AND v.idx = CAST(i.[key] AS INT)
                                            AND v.k = m.k AND v.txt IS NOT NULL);

    -- the same ITEM_NO twice
    IF NOT EXISTS (SELECT 1 FROM @err)
        INSERT @err SELECT N'body', CONCAT(N'Value error, ITEM_NO ', val, N' appears twice in ET_ITEM')
        FROM @v WHERE blk = 'ITEM' AND k = 'ITEM_NO' GROUP BY val HAVING COUNT(*) > 1;

    IF EXISTS (SELECT 1 FROM @err) GOTO invalid;

    -- -----------------------------------------------------------------
    -- 5. Write head, items, address in ONE transaction
    -- -----------------------------------------------------------------
    SELECT @code = val FROM @v WHERE blk = 'HEAD' AND k = 'SALES_ORDER_CODE';
    SELECT @items = COUNT(*) FROM OPENJSON(@itemsJson);
    DECLARE @now DATETIME2(3) = CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'India Standard Time' AS DATETIME2(3));
    DECLARE @oldVendor VARCHAR(20), @oldStatus VARCHAR(20);

    BEGIN TRY
        BEGIN TRANSACTION;

        -- UPDLOCK + HOLDLOCK: a second copy of the same order waits here
        SELECT @oldVendor = VENDOR_NAME, @oldStatus = ORDER_STATUS
        FROM ECOM_TEST.ORDER_HEAD WITH (UPDLOCK, HOLDLOCK)
        WHERE SALES_ORDER_CODE = @code;

        IF @oldVendor IS NOT NULL AND @oldVendor <> @vendor
        BEGIN
            ROLLBACK TRANSACTION;
            SELECT @http = 409, @errcode = 'DUPLICATE_ORDER_CODE',
                   @msg = CONCAT(N'order ', @code, N' already exists for another vendor');
            GOTO reject;
        END
        IF @oldVendor IS NOT NULL AND ISNULL(@oldStatus, 'NEW') <> 'NEW'
        BEGIN
            ROLLBACK TRANSACTION;
            SELECT @http = 409, @errcode = 'ORDER_LOCKED',
                   @msg = CONCAT(N'order ', @code, N' is already ', @oldStatus, N' at the store and can''t be changed');
            GOTO reject;
        END
        SET @action = CASE WHEN @oldVendor IS NULL THEN 'CREATED' ELSE 'UPDATED' END;

        -- ORDER_HEAD
        MERGE ECOM_TEST.ORDER_HEAD WITH (HOLDLOCK) AS t
        USING (
            SELECT @code AS SALES_ORDER_CODE,
                   MAX(CASE WHEN k = 'DISPLAY_ORDER_CODE'  THEN val END) AS DISPLAY_ORDER_CODE,
                   MAX(CASE WHEN k = 'ST_CD'               THEN val END) AS ST_CD,
                   CAST(MAX(CASE WHEN k = 'DISPLAY_ORDER_DATE' THEN val END) AS DATE)    AS DISPLAY_ORDER_DATE,
                   CAST(MAX(CASE WHEN k = 'DISPLAY_ORDER_TIME' THEN val END) AS TIME(0)) AS DISPLAY_ORDER_TIME,
                   MAX(CASE WHEN k = 'CUSTOMER_CODE'       THEN val END) AS CUSTOMER_CODE,
                   MAX(CASE WHEN k = 'CUSTOMER_NAME'       THEN val END) AS CUSTOMER_NAME,
                   MAX(CASE WHEN k = 'CUSTOMER_GST_NO'     THEN val END) AS CUSTOMER_GST_NO,
                   MAX(CASE WHEN k = 'CHANNEL'             THEN val END) AS CHANNEL,
                   MAX(CASE WHEN k = 'NOTIFICATION_EMAIL'  THEN val END) AS NOTIFICATION_EMAIL,
                   MAX(CASE WHEN k = 'NOTIFICATION_MOBILE' THEN val END) AS NOTIFICATION_MOBILE,
                   MAX(CASE WHEN k = 'CASH_ON_DELIVERY'    THEN val END) AS CASH_ON_DELIVERY,
                   CAST(MAX(CASE WHEN k = 'CASH_ON_DELIVERY' THEN
                            CASE WHEN val IN (N'X', N'YES', N'Y', N'TRUE', N'1') THEN 1 ELSE 0 END END) AS BIT) AS IS_COD,
                   MAX(CASE WHEN k = 'PAYMENT_INSTRUMENT'  THEN val END) AS PAYMENT_INSTRUMENT,
                   CAST(MAX(CASE WHEN k = 'SHIPPING_CHARGES' THEN val END) AS DECIMAL(12,2)) AS SHIPPING_CHARGES,
                   CAST(MAX(CASE WHEN k = 'GIFTWRAP_CHARGES' THEN val END) AS DECIMAL(12,2)) AS GIFTWRAP_CHARGES,
                   CAST(MAX(CASE WHEN k = 'COD_CHARGES'      THEN val END) AS DECIMAL(12,2)) AS COD_CHARGES,
                   MAX(CASE WHEN k = 'PICK_FROM_STORE'     THEN val END) AS PICK_FROM_STORE,
                   MAX(CASE WHEN k = 'PREIMIMIM_DELIVERY'  THEN val END) AS PREIMIMIM_DELIVERY
            FROM @v WHERE blk = 'HEAD'
        ) AS s ON t.SALES_ORDER_CODE = s.SALES_ORDER_CODE
        WHEN MATCHED THEN UPDATE SET
            DISPLAY_ORDER_CODE = s.DISPLAY_ORDER_CODE, ST_CD = s.ST_CD,
            DISPLAY_ORDER_DATE = s.DISPLAY_ORDER_DATE, DISPLAY_ORDER_TIME = s.DISPLAY_ORDER_TIME,
            CUSTOMER_CODE = s.CUSTOMER_CODE, CUSTOMER_NAME = s.CUSTOMER_NAME, CUSTOMER_GST_NO = s.CUSTOMER_GST_NO,
            CHANNEL = s.CHANNEL, NOTIFICATION_EMAIL = s.NOTIFICATION_EMAIL, NOTIFICATION_MOBILE = s.NOTIFICATION_MOBILE,
            CASH_ON_DELIVERY = s.CASH_ON_DELIVERY, IS_COD = s.IS_COD, PAYMENT_INSTRUMENT = s.PAYMENT_INSTRUMENT,
            SHIPPING_CHARGES = s.SHIPPING_CHARGES, GIFTWRAP_CHARGES = s.GIFTWRAP_CHARGES, COD_CHARGES = s.COD_CHARGES,
            PICK_FROM_STORE = s.PICK_FROM_STORE, PREIMIMIM_DELIVERY = s.PREIMIMIM_DELIVERY,
            VENDOR_NAME = @vendor, LAST_LOAD_ID = @LOAD_ID, UPDATED_AT = @now
        WHEN NOT MATCHED THEN INSERT
            (SALES_ORDER_CODE, DISPLAY_ORDER_CODE, ST_CD, DISPLAY_ORDER_DATE, DISPLAY_ORDER_TIME,
             CUSTOMER_CODE, CUSTOMER_NAME, CUSTOMER_GST_NO, CHANNEL, NOTIFICATION_EMAIL, NOTIFICATION_MOBILE,
             CASH_ON_DELIVERY, IS_COD, PAYMENT_INSTRUMENT, SHIPPING_CHARGES, GIFTWRAP_CHARGES, COD_CHARGES,
             PICK_FROM_STORE, PREIMIMIM_DELIVERY, VENDOR_NAME, LAST_LOAD_ID, ORDER_STATUS)
        VALUES
            (s.SALES_ORDER_CODE, s.DISPLAY_ORDER_CODE, s.ST_CD, s.DISPLAY_ORDER_DATE, s.DISPLAY_ORDER_TIME,
             s.CUSTOMER_CODE, s.CUSTOMER_NAME, s.CUSTOMER_GST_NO, s.CHANNEL, s.NOTIFICATION_EMAIL, s.NOTIFICATION_MOBILE,
             s.CASH_ON_DELIVERY, s.IS_COD, s.PAYMENT_INSTRUMENT, s.SHIPPING_CHARGES, s.GIFTWRAP_CHARGES, s.COD_CHARGES,
             s.PICK_FROM_STORE, s.PREIMIMIM_DELIVERY, @vendor, @LOAD_ID, 'NEW');

        -- ORDER_ITEM (one row per ET_ITEM entry)
        MERGE ECOM_TEST.ORDER_ITEM WITH (HOLDLOCK) AS t
        USING (
            SELECT @code AS SALES_ORDER_CODE,
                   CAST(MAX(CASE WHEN k = 'ITEM_NO' THEN val END) AS INT) AS ITEM_NO,
                   MAX(CASE WHEN k = 'ITEM_SKU' THEN val END) AS ITEM_SKU,
                   MAX(CASE WHEN k = 'ST_CD'    THEN val END) AS ST_CD,
                   CAST(MAX(CASE WHEN k = 'MRP'              THEN val END) AS DECIMAL(12,2)) AS MRP,
                   CAST(MAX(CASE WHEN k = 'SALE_VALUE'       THEN val END) AS DECIMAL(12,2)) AS SALE_VALUE,
                   CAST(MAX(CASE WHEN k = 'DISCOUNT'         THEN val END) AS DECIMAL(12,2)) AS DISCOUNT,
                   CAST(MAX(CASE WHEN k = 'SHIPPING_CHARGES' THEN val END) AS DECIMAL(12,2)) AS SHIPPING_CHARGES,
                   CAST(MAX(CASE WHEN k = 'CGST_RATE'        THEN val END) AS DECIMAL(5,2))  AS CGST_RATE,
                   CAST(MAX(CASE WHEN k = 'SGST_RATE'        THEN val END) AS DECIMAL(5,2))  AS SGST_RATE,
                   CAST(MAX(CASE WHEN k = 'IGST_RATE'        THEN val END) AS DECIMAL(5,2))  AS IGST_RATE,
                   CAST(MAX(CASE WHEN k = 'CGST_VALUE'       THEN val END) AS DECIMAL(12,2)) AS CGST_VALUE,
                   CAST(MAX(CASE WHEN k = 'SGST_VALUE'       THEN val END) AS DECIMAL(12,2)) AS SGST_VALUE,
                   CAST(MAX(CASE WHEN k = 'IGST_VALUE'       THEN val END) AS DECIMAL(12,2)) AS IGST_VALUE
            FROM @v WHERE blk = 'ITEM' GROUP BY idx
        ) AS s ON t.SALES_ORDER_CODE = s.SALES_ORDER_CODE AND t.ITEM_NO = s.ITEM_NO
        WHEN MATCHED THEN UPDATE SET
            ITEM_SKU = s.ITEM_SKU, ST_CD = s.ST_CD, MRP = s.MRP, SALE_VALUE = s.SALE_VALUE, DISCOUNT = s.DISCOUNT,
            SHIPPING_CHARGES = s.SHIPPING_CHARGES, CGST_RATE = s.CGST_RATE, SGST_RATE = s.SGST_RATE,
            IGST_RATE = s.IGST_RATE, CGST_VALUE = s.CGST_VALUE, SGST_VALUE = s.SGST_VALUE, IGST_VALUE = s.IGST_VALUE,
            LAST_LOAD_ID = @LOAD_ID, UPDATED_AT = @now
        WHEN NOT MATCHED THEN INSERT
            (SALES_ORDER_CODE, ITEM_NO, ITEM_SKU, ST_CD, MRP, SALE_VALUE, DISCOUNT, SHIPPING_CHARGES,
             CGST_RATE, SGST_RATE, IGST_RATE, CGST_VALUE, SGST_VALUE, IGST_VALUE, LAST_LOAD_ID, ITEM_STATUS)
        VALUES
            (s.SALES_ORDER_CODE, s.ITEM_NO, s.ITEM_SKU, s.ST_CD, s.MRP, s.SALE_VALUE, s.DISCOUNT, s.SHIPPING_CHARGES,
             s.CGST_RATE, s.SGST_RATE, s.IGST_RATE, s.CGST_VALUE, s.SGST_VALUE, s.IGST_VALUE, @LOAD_ID, 'NEW');

        -- lines the vendor dropped on a re-send (only possible while NEW)
        DELETE t FROM ECOM_TEST.ORDER_ITEM t
        WHERE t.SALES_ORDER_CODE = @code
          AND t.ITEM_NO NOT IN (SELECT CAST(val AS INT) FROM @v WHERE blk = 'ITEM' AND k = 'ITEM_NO');

        -- ORDER_ADDRESS (only when ET_ADD was sent)
        IF @at = 5
            MERGE ECOM_TEST.ORDER_ADDRESS WITH (HOLDLOCK) AS t
            USING (
                SELECT @code AS SALES_ORDER_CODE,
                       MAX(CASE WHEN k = 'BILL_TO_NAME1'        THEN val END) AS BILL_TO_NAME1,
                       MAX(CASE WHEN k = 'BILL_TO_NAME2'        THEN val END) AS BILL_TO_NAME2,
                       MAX(CASE WHEN k = 'BILL_TO_ADDRESSLINE1' THEN val END) AS BILL_TO_ADDRESSLINE1,
                       MAX(CASE WHEN k = 'BILL_TO_ADDRESSLINE2' THEN val END) AS BILL_TO_ADDRESSLINE2,
                       CAST(MAX(CASE WHEN k = 'BILL_TO_LATITUDE'  THEN val END) AS DECIMAL(10,7)) AS BILL_TO_LATITUDE,
                       CAST(MAX(CASE WHEN k = 'BILL_TO_LONGITUDE' THEN val END) AS DECIMAL(10,7)) AS BILL_TO_LONGITUDE,
                       MAX(CASE WHEN k = 'BILL_TO_CITY'         THEN val END) AS BILL_TO_CITY,
                       MAX(CASE WHEN k = 'BILL_TO_STATE'        THEN val END) AS BILL_TO_STATE,
                       MAX(CASE WHEN k = 'BILL_TO_COUNTRY'      THEN val END) AS BILL_TO_COUNTRY,
                       MAX(CASE WHEN k = 'BILL_TO_PINCODE'      THEN val END) AS BILL_TO_PINCODE,
                       MAX(CASE WHEN k = 'BILL_TO_PHONE'        THEN val END) AS BILL_TO_PHONE,
                       MAX(CASE WHEN k = 'BILL_TO_EMAIL'        THEN val END) AS BILL_TO_EMAIL,
                       MAX(CASE WHEN k = 'SHIP_TO_NAME'         THEN val END) AS SHIP_TO_NAME,
                       MAX(CASE WHEN k = 'SHIP_TO_NAME1'        THEN val END) AS SHIP_TO_NAME1,
                       MAX(CASE WHEN k = 'SHIP_TO_ADDRESSLINE1' THEN val END) AS SHIP_TO_ADDRESSLINE1,
                       MAX(CASE WHEN k = 'SHIP_TO_ADDRESSLINE2' THEN val END) AS SHIP_TO_ADDRESSLINE2,
                       CAST(MAX(CASE WHEN k = 'SHIP_TO_LATITUDE'  THEN val END) AS DECIMAL(10,7)) AS SHIP_TO_LATITUDE,
                       CAST(MAX(CASE WHEN k = 'SHIP_TO_LONGITUDE' THEN val END) AS DECIMAL(10,7)) AS SHIP_TO_LONGITUDE,
                       MAX(CASE WHEN k = 'SHIP_TO_CITY'         THEN val END) AS SHIP_TO_CITY,
                       MAX(CASE WHEN k = 'SHIP_TO_STATE'        THEN val END) AS SHIP_TO_STATE,
                       MAX(CASE WHEN k = 'SHIP_TO_COUNTRY'      THEN val END) AS SHIP_TO_COUNTRY,
                       MAX(CASE WHEN k = 'SHIP_TO_PINCODE'      THEN val END) AS SHIP_TO_PINCODE,
                       MAX(CASE WHEN k = 'SHIP_TO_PHONE'        THEN val END) AS SHIP_TO_PHONE,
                       MAX(CASE WHEN k = 'SHIP_TO_EMAIL'        THEN val END) AS SHIP_TO_EMAIL
                FROM @v WHERE blk = 'ADDR'
            ) AS s ON t.SALES_ORDER_CODE = s.SALES_ORDER_CODE
            WHEN MATCHED THEN UPDATE SET
                BILL_TO_NAME1 = s.BILL_TO_NAME1, BILL_TO_NAME2 = s.BILL_TO_NAME2,
                BILL_TO_ADDRESSLINE1 = s.BILL_TO_ADDRESSLINE1, BILL_TO_ADDRESSLINE2 = s.BILL_TO_ADDRESSLINE2,
                BILL_TO_LATITUDE = s.BILL_TO_LATITUDE, BILL_TO_LONGITUDE = s.BILL_TO_LONGITUDE,
                BILL_TO_CITY = s.BILL_TO_CITY, BILL_TO_STATE = s.BILL_TO_STATE, BILL_TO_COUNTRY = s.BILL_TO_COUNTRY,
                BILL_TO_PINCODE = s.BILL_TO_PINCODE, BILL_TO_PHONE = s.BILL_TO_PHONE, BILL_TO_EMAIL = s.BILL_TO_EMAIL,
                SHIP_TO_NAME = s.SHIP_TO_NAME, SHIP_TO_NAME1 = s.SHIP_TO_NAME1,
                SHIP_TO_ADDRESSLINE1 = s.SHIP_TO_ADDRESSLINE1, SHIP_TO_ADDRESSLINE2 = s.SHIP_TO_ADDRESSLINE2,
                SHIP_TO_LATITUDE = s.SHIP_TO_LATITUDE, SHIP_TO_LONGITUDE = s.SHIP_TO_LONGITUDE,
                SHIP_TO_CITY = s.SHIP_TO_CITY, SHIP_TO_STATE = s.SHIP_TO_STATE, SHIP_TO_COUNTRY = s.SHIP_TO_COUNTRY,
                SHIP_TO_PINCODE = s.SHIP_TO_PINCODE, SHIP_TO_PHONE = s.SHIP_TO_PHONE, SHIP_TO_EMAIL = s.SHIP_TO_EMAIL,
                LAST_LOAD_ID = @LOAD_ID, UPDATED_AT = @now
            WHEN NOT MATCHED THEN INSERT
                (SALES_ORDER_CODE, BILL_TO_NAME1, BILL_TO_NAME2, BILL_TO_ADDRESSLINE1, BILL_TO_ADDRESSLINE2,
                 BILL_TO_LATITUDE, BILL_TO_LONGITUDE, BILL_TO_CITY, BILL_TO_STATE, BILL_TO_COUNTRY,
                 BILL_TO_PINCODE, BILL_TO_PHONE, BILL_TO_EMAIL, SHIP_TO_NAME, SHIP_TO_NAME1,
                 SHIP_TO_ADDRESSLINE1, SHIP_TO_ADDRESSLINE2, SHIP_TO_LATITUDE, SHIP_TO_LONGITUDE,
                 SHIP_TO_CITY, SHIP_TO_STATE, SHIP_TO_COUNTRY, SHIP_TO_PINCODE, SHIP_TO_PHONE, SHIP_TO_EMAIL,
                 LAST_LOAD_ID)
            VALUES
                (s.SALES_ORDER_CODE, s.BILL_TO_NAME1, s.BILL_TO_NAME2, s.BILL_TO_ADDRESSLINE1, s.BILL_TO_ADDRESSLINE2,
                 s.BILL_TO_LATITUDE, s.BILL_TO_LONGITUDE, s.BILL_TO_CITY, s.BILL_TO_STATE, s.BILL_TO_COUNTRY,
                 s.BILL_TO_PINCODE, s.BILL_TO_PHONE, s.BILL_TO_EMAIL, s.SHIP_TO_NAME, s.SHIP_TO_NAME1,
                 s.SHIP_TO_ADDRESSLINE1, s.SHIP_TO_ADDRESSLINE2, s.SHIP_TO_LATITUDE, s.SHIP_TO_LONGITUDE,
                 s.SHIP_TO_CITY, s.SHIP_TO_STATE, s.SHIP_TO_COUNTRY, s.SHIP_TO_PINCODE, s.SHIP_TO_PHONE, s.SHIP_TO_EMAIL,
                 @LOAD_ID);

        COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
        UPDATE ECOM_TEST.ORDER_RAW
        SET PROCESS_STATUS = 'FAILED', ERROR_MESSAGE = LEFT(CONCAT(N'database error: ', ERROR_MESSAGE()), 2000)
        WHERE LOAD_ID = @LOAD_ID;
        SELECT @status = 'ERROR', @http = 503, @errcode = 'DB_UNAVAILABLE', @msg = N'order not saved, please retry';
        GOTO done;
    END CATCH;

    UPDATE ECOM_TEST.ORDER_RAW SET PROCESS_STATUS = 'LOADED', ERROR_MESSAGE = NULL WHERE LOAD_ID = @LOAD_ID;
    SELECT @status = 'SUCCESS', @http = CASE @action WHEN 'CREATED' THEN 201 ELSE 200 END;
    GOTO done;

invalid:
    SELECT @http = 422, @errcode = 'VALIDATION_FAILED', @msg = N'order has invalid or missing fields',
           @errjson = (SELECT field, message FROM @err ORDER BY seq FOR JSON PATH);
    IF @code IS NULL AND ISJSON(@payload) = 1
        SET @code = COALESCE(JSON_VALUE(@payload, '$.ET_HEAD.SALES_ORDER_CODE'),
                             JSON_VALUE(@payload, '$.ET_HEAD[0].SALES_ORDER_CODE'));

reject:
    UPDATE ECOM_TEST.ORDER_RAW
    SET PROCESS_STATUS = 'REJECTED', ERROR_MESSAGE = LEFT(COALESCE(@errjson, @msg), 2000)
    WHERE LOAD_ID = @LOAD_ID;
    SET @status = 'ERROR';

done:
    IF @RETURN_RESULT = 1
        SELECT @status AS STATUS, @http AS HTTP_STATUS, @action AS ACTION, @errcode AS ERROR_CODE,
               CASE WHEN @status = 'ERROR' THEN @msg END AS MESSAGE,
               LEFT(@code, 50) AS SALES_ORDER_CODE, @vendor AS VENDOR,
               CASE WHEN @status = 'SUCCESS' THEN @items END AS ITEMS,
               @LOAD_ID AS LOAD_ID, @errjson AS ERRORS;
END
GO

-- ---------------------------------------------------------------------
-- One call per vendor POST: keep the JSON, then distribute it.
-- The API checks the vendor's key and passes the vendor name in.
-- ---------------------------------------------------------------------
CREATE OR ALTER PROCEDURE ECOM_TEST.usp_ECOMM_ORDER_POST
    @VENDOR  VARCHAR(20),
    @PAYLOAD NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @load_id VARCHAR(36) = LOWER(CONVERT(VARCHAR(36), NEWID()));
    DECLARE @code NVARCHAR(4000);

    IF NULLIF(LTRIM(RTRIM(@VENDOR)), '') IS NULL
        THROW 50002, '@VENDOR is required (UT / GH)', 1;

    IF ISJSON(@PAYLOAD) = 1
        SET @code = NULLIF(LTRIM(RTRIM(COALESCE(JSON_VALUE(@PAYLOAD, '$.ET_HEAD.SALES_ORDER_CODE'),
                                                JSON_VALUE(@PAYLOAD, '$.ET_HEAD[0].SALES_ORDER_CODE')))), N'');

    -- 1. the JSON exactly as received, before any checks
    INSERT INTO ECOM_TEST.ORDER_RAW (LOAD_ID, SALES_ORDER_CODE, VENDOR_NAME, PAYLOAD)
    VALUES (@load_id, LEFT(@code, 50), UPPER(LTRIM(RTRIM(@VENDOR))), COALESCE(@PAYLOAD, N'null'));

    -- 2. check and distribute; returns the reply row
    EXEC ECOM_TEST.usp_PROCESS_ORDER_RAW @LOAD_ID = @load_id, @RETURN_RESULT = 1;
END
GO

-- ---------------------------------------------------------------------
-- For an API that only INSERTs into ORDER_RAW: distribute every row
-- still RECEIVED, oldest first. Run it from a SQL Agent job.
-- ---------------------------------------------------------------------
CREATE OR ALTER PROCEDURE ECOM_TEST.usp_PROCESS_PENDING_ORDERS
    @MAX_ROWS INT = 500
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @id VARCHAR(36), @done INT = 0;
    DECLARE @todo TABLE (n INT IDENTITY, LOAD_ID VARCHAR(36));

    INSERT @todo (LOAD_ID)
    SELECT TOP (@MAX_ROWS) LOAD_ID FROM ECOM_TEST.ORDER_RAW
    WHERE PROCESS_STATUS = 'RECEIVED' ORDER BY RECEIVED_AT, LOAD_ID;

    WHILE 1 = 1
    BEGIN
        SELECT TOP 1 @id = LOAD_ID FROM @todo WHERE n > @done ORDER BY n;
        IF @@ROWCOUNT = 0 BREAK;
        SET @done += 1;
        BEGIN TRY
            EXEC ECOM_TEST.usp_PROCESS_ORDER_RAW @LOAD_ID = @id, @RETURN_RESULT = 0;
        END TRY
        BEGIN CATCH
            UPDATE ECOM_TEST.ORDER_RAW
            SET PROCESS_STATUS = 'FAILED', ERROR_MESSAGE = LEFT(ERROR_MESSAGE(), 2000)
            WHERE LOAD_ID = @id;
        END CATCH
    END

    SELECT PROCESS_STATUS, COUNT(*) AS ROWS_DONE
    FROM ECOM_TEST.ORDER_RAW WHERE LOAD_ID IN (SELECT LOAD_ID FROM @todo)
    GROUP BY PROCESS_STATUS;
END
GO
