SET NOCOUNT ON;
SET XACT_ABORT ON;

IF EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001f')
    RETURN;

IF OBJECT_ID('dbo.EventClaims', 'U') IS NOT NULL
    THROW 51009, 'EventClaims already exists without migration 001f; migration stopped.', 1;

CREATE TABLE dbo.EventClaims (
  ClaimId BIGINT IDENTITY PRIMARY KEY,
  EventSourceId BIGINT NOT NULL REFERENCES dbo.EventSources(EventSourceId),
  ClaimText NVARCHAR(MAX) NOT NULL,
  ClaimHash CHAR(64) NOT NULL,
  ExtractionStatus VARCHAR(20) NOT NULL DEFAULT 'EXTRACTED',
  AttributionRole VARCHAR(30) NOT NULL,
  AttributedActorText NVARCHAR(200) NULL,
  AttributedActorRole NVARCHAR(100) NULL,
  StructuredSubject NVARCHAR(200) NULL,
  StructuredPeriod NVARCHAR(30) NULL,
  StructuredValue NVARCHAR(80) NULL,
  ExtractionMethod VARCHAR(40) NOT NULL,
  ExtractorVersion VARCHAR(30) NOT NULL,
  PublishedTimeUtc DATETIME2(3) NULL,
  AvailableTimeUtc DATETIME2(3) NOT NULL,
  ObservedTimeUtc DATETIME2(3) NOT NULL,
  ExtractedTimeUtc DATETIME2(3) NOT NULL,
  KnownTimeUtc DATETIME2(3) NOT NULL,
  CONSTRAINT UQ_EventClaims_Source_Hash UNIQUE (EventSourceId, ClaimHash),
  CONSTRAINT CK_EventClaims_AttributionRole
    CHECK (AttributionRole IN ('PUBLISHER_REPORT','EXPLICIT_SPEAKER','EXPLICIT_SOURCE','UNSPECIFIED')),
  CONSTRAINT CK_EventClaims_ExtractionStatus
    CHECK (ExtractionStatus = 'EXTRACTED'),
  CONSTRAINT CK_EventClaims_ExtractionMethod
    CHECK (ExtractionMethod IN ('VERBATIM_HEADLINE','VERBATIM_SUMMARY_SENTENCE')),
  CONSTRAINT CK_EventClaims_CompleteStructuredAssertion CHECK (
    (StructuredSubject IS NULL AND StructuredPeriod IS NULL AND StructuredValue IS NULL)
    OR
    (StructuredSubject IS NOT NULL AND StructuredPeriod IS NOT NULL AND StructuredValue IS NOT NULL)
  ),
  CONSTRAINT CK_EventClaims_KnownTime CHECK (
    KnownTimeUtc >= AvailableTimeUtc AND KnownTimeUtc >= ExtractedTimeUtc
  )
);

CREATE INDEX IX_EventClaims_Source_Known
    ON dbo.EventClaims (EventSourceId, KnownTimeUtc, ClaimId);

IF COL_LENGTH('dbo.AgentOutputEvidence', 'ClaimId') IS NOT NULL
    THROW 51010, 'AgentOutputEvidence.ClaimId already exists without migration 001f; migration stopped.', 1;

ALTER TABLE dbo.AgentOutputEvidence DROP CONSTRAINT CK_Evidence_One;
ALTER TABLE dbo.AgentOutputEvidence
    ADD ClaimId BIGINT NULL REFERENCES dbo.EventClaims(ClaimId);
EXEC(N'ALTER TABLE dbo.AgentOutputEvidence ADD CONSTRAINT CK_Evidence_One CHECK (
    (CASE WHEN MarketDataId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN ObservationId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN ReleaseId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN EventId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN ClaimId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN UpstreamAgentOutputId IS NULL THEN 0 ELSE 1 END) = 1
)');

INSERT INTO dbo.SchemaMigrations (Version, Description)
VALUES ('001f', 'Afirmaciones literales con procedencia y temporalidad');
