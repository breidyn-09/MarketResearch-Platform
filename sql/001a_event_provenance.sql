SET NOCOUNT ON;
SET XACT_ABORT ON;

IF EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001a')
    RETURN;

IF COL_LENGTH('dbo.EventSources', 'KnownTimeUtc') IS NOT NULL
   OR COL_LENGTH('dbo.EventEntities', 'KnownTimeUtc') IS NOT NULL
   OR COL_LENGTH('dbo.EventAssets', 'KnownTimeUtc') IS NOT NULL
    THROW 51004, 'Unexpected event provenance columns; migration stopped.', 1;

ALTER TABLE dbo.EventSources ADD KnownTimeUtc DATETIME2(3) NULL;
ALTER TABLE dbo.EventEntities ADD KnownTimeUtc DATETIME2(3) NULL;
ALTER TABLE dbo.EventAssets ADD KnownTimeUtc DATETIME2(3) NULL;

-- Existing links have no recorded availability time. Use the migration time
-- conservatively so historical queries cannot treat them as already known.
EXEC(N'UPDATE dbo.EventSources SET KnownTimeUtc = SYSUTCDATETIME();');
EXEC(N'UPDATE dbo.EventEntities SET KnownTimeUtc = SYSUTCDATETIME();');
EXEC(N'UPDATE dbo.EventAssets SET KnownTimeUtc = SYSUTCDATETIME();');

ALTER TABLE dbo.EventSources ALTER COLUMN KnownTimeUtc DATETIME2(3) NOT NULL;
ALTER TABLE dbo.EventEntities ALTER COLUMN KnownTimeUtc DATETIME2(3) NOT NULL;
ALTER TABLE dbo.EventAssets ALTER COLUMN KnownTimeUtc DATETIME2(3) NOT NULL;

INSERT INTO dbo.SchemaMigrations (Version, Description)
VALUES ('001a', 'Tiempos de disponibilidad de relaciones de eventos');
