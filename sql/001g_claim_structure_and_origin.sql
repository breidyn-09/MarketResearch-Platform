SET NOCOUNT ON;
SET XACT_ABORT ON;

IF EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001g')
    RETURN;

IF COL_LENGTH('dbo.EventClaims', 'StructuredActor') IS NOT NULL
   OR COL_LENGTH('dbo.EventSources', 'OriginUrl') IS NOT NULL
    THROW 51011, 'Structured claim/origin columns already exist without migration 001g; migration stopped.', 1;

ALTER TABLE dbo.EventClaims DROP CONSTRAINT UQ_EventClaims_Source_Hash;
ALTER TABLE dbo.EventClaims ADD CONSTRAINT UQ_EventClaims_Source_Hash_Version
  UNIQUE (EventSourceId, ClaimHash, ExtractorVersion);

ALTER TABLE dbo.EventClaims ADD
  StructuredActor NVARCHAR(200) NULL,
  StructuredAction NVARCHAR(200) NULL,
  StructuredTarget NVARCHAR(300) NULL,
  StructuredPlace NVARCHAR(200) NULL,
  QuantityText NVARCHAR(200) NULL,
  UnitText NVARCHAR(80) NULL,
  PeriodText NVARCHAR(100) NULL,
  ExtractionConfidence DECIMAL(5,4) NULL;

EXEC(N'ALTER TABLE dbo.EventClaims ADD CONSTRAINT CK_EventClaims_ExtractionConfidence
    CHECK (ExtractionConfidence IS NULL OR (ExtractionConfidence >= 0 AND ExtractionConfidence <= 1))');

ALTER TABLE dbo.EventSources ADD
  OriginUrl NVARCHAR(1000) NULL,
  OriginMethod VARCHAR(32) NOT NULL
      CONSTRAINT DF_EventSources_OriginMethod DEFAULT ('UNRESOLVED');

EXEC(N'ALTER TABLE dbo.EventSources ADD CONSTRAINT CK_EventSources_OriginMethod CHECK (
  OriginMethod IN (''UNRESOLVED'', ''EXPLICIT_ORIGINAL_URL'', ''EXPLICIT_CANONICAL_URL'', ''OFFICIAL_FEED_ITEM'')
)');

INSERT INTO dbo.SchemaMigrations (Version, Description)
VALUES ('001g', 'Estructura conservadora de afirmaciones y linaje explícito de fuentes');
