SET NOCOUNT ON;
SET XACT_ABORT ON;

IF EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001c')
    RETURN;

IF COL_LENGTH('dbo.MarketData', 'BrokerTimeZone') IS NOT NULL
    OR COL_LENGTH('dbo.MarketData', 'BrokerUtcOffsetMinutes') IS NOT NULL
    THROW 51006, 'Unexpected broker clock columns; migration stopped.', 1;

ALTER TABLE dbo.MarketData
    ADD BrokerTimeZone NVARCHAR(64) NULL,
        BrokerUtcOffsetMinutes SMALLINT NULL;

EXEC(N'ALTER TABLE dbo.MarketData
    ADD CONSTRAINT CK_MarketData_BrokerClock
    CHECK (
        (BrokerTimeZone IS NULL AND BrokerUtcOffsetMinutes IS NULL)
        OR (BrokerTimeZone IS NOT NULL AND BrokerUtcOffsetMinutes BETWEEN -840 AND 840)
    )');

INSERT INTO dbo.SchemaMigrations (Version, Description)
VALUES ('001c', 'Offset UTC del bróker por barra y zona IANA');
