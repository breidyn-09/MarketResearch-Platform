SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COL_LENGTH('dbo.MarketData', 'PointSize') IS NOT NULL
   AND NOT EXISTS (
       SELECT 1
       FROM sys.columns
       WHERE object_id = OBJECT_ID('dbo.MarketData')
         AND name = 'PointSize'
         AND system_type_id = 106 -- decimal
         AND precision = 18
         AND scale = 10
   )
    THROW 51007, 'Unexpected market point-size column definition; migration stopped.', 1;

IF COL_LENGTH('dbo.MarketData', 'PointSize') IS NULL
    ALTER TABLE dbo.MarketData ADD PointSize DECIMAL(18,10) NULL;

IF NOT EXISTS (
    SELECT 1
    FROM sys.check_constraints
    WHERE parent_object_id = OBJECT_ID('dbo.MarketData')
      AND name = 'CK_MarketData_PointSize'
)
    EXEC sys.sp_executesql N'
        ALTER TABLE dbo.MarketData
            ADD CONSTRAINT CK_MarketData_PointSize
            CHECK (PointSize IS NULL OR PointSize > 0);';

IF NOT EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001e')
    INSERT INTO dbo.SchemaMigrations (Version, Description)
    VALUES ('001e', 'Tamaño de punto del símbolo MT5 por barra');
