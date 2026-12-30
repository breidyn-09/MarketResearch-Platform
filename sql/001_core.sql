SET NOCOUNT ON;
SET XACT_ABORT ON;

IF DB_NAME() <> N'MarketResearch'
    THROW 51000, 'Run migration 001 in the MarketResearch database.', 1;

IF OBJECT_ID(N'dbo.SchemaMigrations', N'U') IS NOT NULL
BEGIN
    IF EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001')
        RETURN;

    THROW 51001, 'SchemaMigrations exists without migration 001; refusing to alter an unknown schema.', 1;
END;

DECLARE @LegacyTables TABLE (TableName sysname PRIMARY KEY);
INSERT INTO @LegacyTables (TableName)
VALUES
    (N'AgentOutputs'),
    (N'EconomicData'),
    (N'FinalAnalyses'),
    (N'GeopoliticalEvents'),
    (N'MarketContexts'),
    (N'MarketData'),
    (N'NewsEvents'),
    (N'Outcomes'),
    (N'Sources');

IF EXISTS
(
    SELECT 1
    FROM sys.tables AS t
    WHERE NOT EXISTS
    (
        SELECT 1
        FROM sys.schemas AS s
        INNER JOIN @LegacyTables AS legacy
            ON legacy.TableName COLLATE DATABASE_DEFAULT = t.name COLLATE DATABASE_DEFAULT
        WHERE s.schema_id = t.schema_id
          AND s.name COLLATE DATABASE_DEFAULT = N'dbo'
    )
)
    THROW 51002, 'Unexpected user tables exist; migration stopped without changing the schema.', 1;

IF EXISTS
(
    SELECT 1
    FROM sys.tables AS t
    INNER JOIN sys.schemas AS s ON s.schema_id = t.schema_id
    INNER JOIN @LegacyTables AS legacy
        ON legacy.TableName COLLATE DATABASE_DEFAULT = t.name COLLATE DATABASE_DEFAULT
    INNER JOIN sys.partitions AS p
        ON p.object_id = t.object_id
       AND p.index_id IN (0, 1)
    WHERE s.name COLLATE DATABASE_DEFAULT = N'dbo'
      AND p.rows > 0
)
    THROW 51003, 'A legacy table contains rows; migration stopped without deleting data.', 1;

DROP TABLE IF EXISTS dbo.EconomicData;
DROP TABLE IF EXISTS dbo.FinalAnalyses;
DROP TABLE IF EXISTS dbo.GeopoliticalEvents;
DROP TABLE IF EXISTS dbo.NewsEvents;
DROP TABLE IF EXISTS dbo.Outcomes;
DROP TABLE IF EXISTS dbo.MarketData;
DROP TABLE IF EXISTS dbo.AgentOutputs;
DROP TABLE IF EXISTS dbo.MarketContexts;
DROP TABLE IF EXISTS dbo.Sources;

IF OBJECT_ID('dbo.SchemaMigrations') IS NULL
CREATE TABLE dbo.SchemaMigrations (
  Version VARCHAR(20) NOT NULL PRIMARY KEY,
  Description NVARCHAR(200) NOT NULL,
  AppliedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME());

IF OBJECT_ID('dbo.Sources') IS NULL
CREATE TABLE dbo.Sources (
  SourceId INT IDENTITY PRIMARY KEY,
  Name NVARCHAR(200) NOT NULL UNIQUE,
  Url NVARCHAR(500) NULL,
  SourceType VARCHAR(30) NOT NULL CHECK (SourceType IN ('MARKET','ECONOMIC','NEWS','OFFICIAL','AGGREGATOR','OTHER')),
  ReliabilityScore DECIMAL(4,3) NULL CHECK (ReliabilityScore BETWEEN 0 AND 1),
  IsPrimary BIT NOT NULL DEFAULT 0,
  IsActive BIT NOT NULL DEFAULT 1,
  CreatedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME());

IF OBJECT_ID('dbo.Assets') IS NULL
CREATE TABLE dbo.Assets (
  AssetId INT IDENTITY PRIMARY KEY,
  Symbol VARCHAR(20) NOT NULL UNIQUE,
  AssetClass VARCHAR(20) NOT NULL,
  BaseCurrency CHAR(3) NULL,
  QuoteCurrency CHAR(3) NULL,
  PipSize DECIMAL(10,6) NULL);

IF OBJECT_ID('dbo.ConfigSnapshots') IS NULL
CREATE TABLE dbo.ConfigSnapshots (
  ConfigId INT IDENTITY PRIMARY KEY,
  ConfigHash CHAR(64) NOT NULL UNIQUE,
  ConfigJson NVARCHAR(MAX) NOT NULL CHECK (ISJSON(ConfigJson) = 1),
  CreatedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME());

IF OBJECT_ID('dbo.AnalysisRuns') IS NULL
CREATE TABLE dbo.AnalysisRuns (
  RunId BIGINT IDENTITY PRIMARY KEY,
  AssetId INT NOT NULL REFERENCES dbo.Assets(AssetId),
  AsOfUtc DATETIME2(3) NOT NULL,
  Mode VARCHAR(10) NOT NULL CHECK (Mode IN ('LIVE','BACKTEST')),
  Status VARCHAR(12) NOT NULL CHECK (Status IN ('RUNNING','COMPLETED','PARTIAL','FAILED')),
  ConfigId INT NOT NULL REFERENCES dbo.ConfigSnapshots(ConfigId),
  CodeVersion VARCHAR(64) NULL,
  SchemaVersion VARCHAR(20) NOT NULL,
  StartedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  FinishedAtUtc DATETIME2(3) NULL);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_AnalysisRuns_Asset_AsOf')
CREATE INDEX IX_AnalysisRuns_Asset_AsOf ON dbo.AnalysisRuns (AssetId, AsOfUtc);

IF OBJECT_ID('dbo.MarketData') IS NULL
CREATE TABLE dbo.MarketData (
  MarketDataId BIGINT IDENTITY PRIMARY KEY,
  AssetId INT NOT NULL REFERENCES dbo.Assets(AssetId),
  Timeframe VARCHAR(3) NOT NULL CHECK (Timeframe IN ('M5','M15','H1','H4','D1')),
  BarOpenTimeUtc DATETIME2(0) NOT NULL,
  OpenPrice DECIMAL(18,6) NOT NULL,
  HighPrice DECIMAL(18,6) NOT NULL,
  LowPrice DECIMAL(18,6) NOT NULL,
  ClosePrice DECIMAL(18,6) NOT NULL,
  TickVolume BIGINT NULL,
  RealVolume BIGINT NULL,
  SpreadPoints INT NULL,
  IsClosedBar BIT NOT NULL,
  KnownTimeUtc DATETIME2(3) NOT NULL,
  IngestedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  SourceId INT NOT NULL REFERENCES dbo.Sources(SourceId),
  CONSTRAINT UQ_MarketData UNIQUE (AssetId, Timeframe, BarOpenTimeUtc, SourceId),
  CONSTRAINT CK_MarketData_Range CHECK (HighPrice >= LowPrice));
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_MarketData_Known')
CREATE INDEX IX_MarketData_Known ON dbo.MarketData (AssetId, Timeframe, KnownTimeUtc) INCLUDE (OpenPrice, HighPrice, LowPrice, ClosePrice, TickVolume, SpreadPoints);

IF OBJECT_ID('dbo.EconomicSeries') IS NULL
CREATE TABLE dbo.EconomicSeries (
  SeriesId INT IDENTITY PRIMARY KEY,
  SourceId INT NOT NULL REFERENCES dbo.Sources(SourceId),
  ProviderSeriesCode NVARCHAR(100) NOT NULL,
  Indicator NVARCHAR(150) NOT NULL,
  Country VARCHAR(10) NOT NULL,
  Unit NVARCHAR(50) NULL,
  Frequency VARCHAR(12) NULL,
  CONSTRAINT UQ_EconomicSeries UNIQUE (SourceId, ProviderSeriesCode));

IF OBJECT_ID('dbo.EconomicObservations') IS NULL
CREATE TABLE dbo.EconomicObservations (
  ObservationId BIGINT IDENTITY PRIMARY KEY,
  SeriesId INT NOT NULL REFERENCES dbo.EconomicSeries(SeriesId),
  ReferencePeriod DATE NOT NULL,
  ValueNumeric DECIMAL(28,8) NULL,
  KnownTimeUtc DATETIME2(3) NOT NULL,
  SupersededTimeUtc DATETIME2(3) NULL,
  IngestedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  RawDataJson NVARCHAR(MAX) NULL CHECK (RawDataJson IS NULL OR ISJSON(RawDataJson) = 1),
  CONSTRAINT UQ_EconObs UNIQUE (SeriesId, ReferencePeriod, KnownTimeUtc));
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_EconObs_Known')
CREATE INDEX IX_EconObs_Known ON dbo.EconomicObservations (SeriesId, KnownTimeUtc) INCLUDE (ReferencePeriod, ValueNumeric);

IF OBJECT_ID('dbo.EconomicReleases') IS NULL
CREATE TABLE dbo.EconomicReleases (
  ReleaseId BIGINT IDENTITY PRIMARY KEY,
  SeriesId INT NOT NULL REFERENCES dbo.EconomicSeries(SeriesId),
  ReferencePeriod DATE NOT NULL,
  ReleaseTimeUtc DATETIME2(3) NOT NULL,
  ActualValue DECIMAL(28,8) NULL,
  ForecastValue DECIMAL(28,8) NULL,
  PreviousValue DECIMAL(28,8) NULL,
  Importance TINYINT NULL CHECK (Importance BETWEEN 1 AND 3),
  KnownTimeUtc DATETIME2(3) NOT NULL,
  SourceId INT NOT NULL REFERENCES dbo.Sources(SourceId),
  RawDataJson NVARCHAR(MAX) NULL CHECK (RawDataJson IS NULL OR ISJSON(RawDataJson) = 1),
  CONSTRAINT UQ_EconRelease UNIQUE (SeriesId, ReferencePeriod, ReleaseTimeUtc));

IF OBJECT_ID('dbo.Entities') IS NULL
CREATE TABLE dbo.Entities (
  EntityId INT IDENTITY PRIMARY KEY,
  Name NVARCHAR(200) NOT NULL,
  EntityType VARCHAR(20) NOT NULL CHECK (EntityType IN ('COUNTRY','ORGANIZATION','PERSON','INSTITUTION','OTHER')),
  IsoCode VARCHAR(10) NULL,
  CONSTRAINT UQ_Entities UNIQUE (Name, EntityType));

IF OBJECT_ID('dbo.Events') IS NULL
CREATE TABLE dbo.Events (
  EventId BIGINT IDENTITY PRIMARY KEY,
  EventKind VARCHAR(15) NOT NULL CHECK (EventKind IN ('NEWS','GEOPOLITICAL')),
  EventTimeUtc DATETIME2(3) NULL,
  PublishedTimeUtc DATETIME2(3) NULL,
  KnownTimeUtc DATETIME2(3) NOT NULL,
  DiscoveredAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  Headline NVARCHAR(500) NOT NULL,
  Summary NVARCHAR(MAX) NULL,
  Language VARCHAR(10) NULL,
  EventType NVARCHAR(100) NULL,
  RelationshipType NVARCHAR(100) NULL,
  ClaimStatus VARCHAR(15) NOT NULL DEFAULT 'REPORT' CHECK (ClaimStatus IN ('REPORT','CLAIM','CONFIRMED_FACT')),
  ImportanceScore DECIMAL(5,4) NULL CHECK (ImportanceScore BETWEEN 0 AND 1),
  SentimentScore DECIMAL(5,4) NULL CHECK (SentimentScore BETWEEN -1 AND 1),
  SeverityScore DECIMAL(5,4) NULL CHECK (SeverityScore BETWEEN 0 AND 1),
  ContentHash CHAR(64) NOT NULL UNIQUE,
  RawDataJson NVARCHAR(MAX) NULL CHECK (RawDataJson IS NULL OR ISJSON(RawDataJson) = 1));
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name='IX_Events_Known')
CREATE INDEX IX_Events_Known ON dbo.Events (EventKind, KnownTimeUtc);

IF OBJECT_ID('dbo.EventSources') IS NULL
CREATE TABLE dbo.EventSources (
  EventSourceId BIGINT IDENTITY PRIMARY KEY,
  EventId BIGINT NOT NULL REFERENCES dbo.Events(EventId),
  SourceId INT NOT NULL REFERENCES dbo.Sources(SourceId),
  Url NVARCHAR(1000) NOT NULL,
  UrlHash CHAR(64) NOT NULL,
  PublishedTimeUtc DATETIME2(3) NULL,
  IsOriginalSource BIT NOT NULL DEFAULT 0,
  IndependenceGroup NVARCHAR(150) NULL,
  CopyOfEventSourceId BIGINT NULL REFERENCES dbo.EventSources(EventSourceId),
  CONSTRAINT UQ_EventSources UNIQUE (EventId, UrlHash));

IF OBJECT_ID('dbo.EventEntities') IS NULL
CREATE TABLE dbo.EventEntities (
  EventId BIGINT NOT NULL REFERENCES dbo.Events(EventId),
  EntityId INT NOT NULL REFERENCES dbo.Entities(EntityId),
  Role VARCHAR(30) NOT NULL,
  PRIMARY KEY (EventId, EntityId, Role));

IF OBJECT_ID('dbo.EventAssets') IS NULL
CREATE TABLE dbo.EventAssets (
  EventId BIGINT NOT NULL REFERENCES dbo.Events(EventId),
  AssetId INT NOT NULL REFERENCES dbo.Assets(AssetId),
  RelevanceScore DECIMAL(4,3) NULL CHECK (RelevanceScore BETWEEN 0 AND 1),
  TransmissionChannel NVARCHAR(200) NULL,
  PRIMARY KEY (EventId, AssetId));

IF OBJECT_ID('dbo.AgentOutputs') IS NULL
CREATE TABLE dbo.AgentOutputs (
  AgentOutputId BIGINT IDENTITY PRIMARY KEY,
  RunId BIGINT NOT NULL REFERENCES dbo.AnalysisRuns(RunId),
  AgentName VARCHAR(30) NOT NULL,
  AgentVersion VARCHAR(20) NOT NULL,
  ModelName NVARCHAR(100) NULL,
  Status VARCHAR(10) NOT NULL CHECK (Status IN ('OK','PARTIAL','FAILED')),
  AssetId INT NOT NULL REFERENCES dbo.Assets(AssetId),
  AnalysisTimeUtc DATETIME2(3) NOT NULL,
  Observation NVARCHAR(MAX) NULL,
  Interpretation NVARCHAR(MAX) NULL,
  ConfidenceScore DECIMAL(5,4) NULL CHECK (ConfidenceScore BETWEEN 0 AND 1),
  BiasScore DECIMAL(5,4) NULL CHECK (BiasScore BETWEEN -1 AND 1),
  DataJson NVARCHAR(MAX) NULL CHECK (DataJson IS NULL OR ISJSON(DataJson) = 1),
  ErrorMessage NVARCHAR(MAX) NULL,
  CreatedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  CONSTRAINT UQ_AgentOutputs UNIQUE (RunId, AgentName));

IF OBJECT_ID('dbo.AgentOutputEvidence') IS NULL
CREATE TABLE dbo.AgentOutputEvidence (
  EvidenceId BIGINT IDENTITY PRIMARY KEY,
  AgentOutputId BIGINT NOT NULL REFERENCES dbo.AgentOutputs(AgentOutputId),
  MarketDataId BIGINT NULL REFERENCES dbo.MarketData(MarketDataId),
  ObservationId BIGINT NULL REFERENCES dbo.EconomicObservations(ObservationId),
  ReleaseId BIGINT NULL REFERENCES dbo.EconomicReleases(ReleaseId),
  EventId BIGINT NULL REFERENCES dbo.Events(EventId),
  UpstreamAgentOutputId BIGINT NULL REFERENCES dbo.AgentOutputs(AgentOutputId),
  Role NVARCHAR(200) NULL,
  CONSTRAINT CK_Evidence_One CHECK (
    (CASE WHEN MarketDataId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN ObservationId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN ReleaseId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN EventId IS NULL THEN 0 ELSE 1 END +
     CASE WHEN UpstreamAgentOutputId IS NULL THEN 0 ELSE 1 END) = 1));

IF OBJECT_ID('dbo.MarketContexts') IS NULL
CREATE TABLE dbo.MarketContexts (
  MarketContextId BIGINT IDENTITY PRIMARY KEY,
  RunId BIGINT NOT NULL UNIQUE REFERENCES dbo.AnalysisRuns(RunId),
  AssetId INT NOT NULL REFERENCES dbo.Assets(AssetId),
  ContextTimeUtc DATETIME2(3) NOT NULL,
  Regime VARCHAR(40) NULL,
  OverallState VARCHAR(20) NOT NULL CHECK (OverallState IN ('BULLISH','BEARISH','NEUTRAL','CONFLICTING','WAIT','INSUFFICIENT_DATA')),
  OverallConfidence DECIMAL(5,4) NULL CHECK (OverallConfidence BETWEEN 0 AND 1),
  UncertaintyScore DECIMAL(5,4) NULL CHECK (UncertaintyScore BETWEEN 0 AND 1),
  ContextJson NVARCHAR(MAX) NOT NULL CHECK (ISJSON(ContextJson) = 1),
  ContractVersion VARCHAR(20) NOT NULL,
  CreatedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME());

IF OBJECT_ID('dbo.ContextInputs') IS NULL
CREATE TABLE dbo.ContextInputs (
  MarketContextId BIGINT NOT NULL REFERENCES dbo.MarketContexts(MarketContextId),
  AgentOutputId BIGINT NOT NULL REFERENCES dbo.AgentOutputs(AgentOutputId),
  PRIMARY KEY (MarketContextId, AgentOutputId));

IF OBJECT_ID('dbo.FinalAnalyses') IS NULL
CREATE TABLE dbo.FinalAnalyses (
  FinalAnalysisId BIGINT IDENTITY PRIMARY KEY,
  MarketContextId BIGINT NOT NULL REFERENCES dbo.MarketContexts(MarketContextId),
  AnalysisTimeUtc DATETIME2(3) NOT NULL,
  AnalysisText NVARCHAR(MAX) NOT NULL,
  State VARCHAR(20) NOT NULL,
  ConfidenceScore DECIMAL(5,4) NULL CHECK (ConfidenceScore BETWEEN 0 AND 1),
  ModelName NVARCHAR(100) NULL,
  PromptVersion VARCHAR(20) NULL,
  CreatedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME());

IF OBJECT_ID('dbo.SignalDefinitions') IS NULL
CREATE TABLE dbo.SignalDefinitions (
  SignalDefId INT IDENTITY PRIMARY KEY,
  Name VARCHAR(80) NOT NULL,
  Version VARCHAR(20) NOT NULL,
  DefinitionJson NVARCHAR(MAX) NOT NULL CHECK (ISJSON(DefinitionJson) = 1),
  FrozenAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  CONSTRAINT UQ_SignalDef UNIQUE (Name, Version));

IF OBJECT_ID('dbo.Signals') IS NULL
CREATE TABLE dbo.Signals (
  SignalId BIGINT IDENTITY PRIMARY KEY,
  RunId BIGINT NOT NULL REFERENCES dbo.AnalysisRuns(RunId),
  SignalDefId INT NOT NULL REFERENCES dbo.SignalDefinitions(SignalDefId),
  Direction VARCHAR(5) NOT NULL CHECK (Direction IN ('LONG','SHORT')),
  SignalTimeUtc DATETIME2(3) NOT NULL,
  ReferencePrice DECIMAL(18,6) NOT NULL,
  DetailsJson NVARCHAR(MAX) NULL CHECK (DetailsJson IS NULL OR ISJSON(DetailsJson) = 1));

IF OBJECT_ID('dbo.Outcomes') IS NULL
CREATE TABLE dbo.Outcomes (
  OutcomeId BIGINT IDENTITY PRIMARY KEY,
  MarketContextId BIGINT NOT NULL REFERENCES dbo.MarketContexts(MarketContextId),
  SignalId BIGINT NULL REFERENCES dbo.Signals(SignalId),
  HorizonMinutes INT NOT NULL CHECK (HorizonMinutes > 0),
  EvaluationTimeUtc DATETIME2(3) NOT NULL,
  FuturePrice DECIMAL(18,6) NOT NULL,
  ReturnValue DECIMAL(18,8) NOT NULL,
  MaxAdverseExcursion DECIMAL(18,8) NULL,
  MaxFavorableExcursion DECIMAL(18,8) NULL,
  OutcomeState VARCHAR(15) NOT NULL CHECK (OutcomeState IN ('CONFIRMED','FALSE_SIGNAL','INCONCLUSIVE')),
  OutcomeJson NVARCHAR(MAX) NULL CHECK (OutcomeJson IS NULL OR ISJSON(OutcomeJson) = 1),
  CreatedAtUtc DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  CONSTRAINT UQ_Outcomes UNIQUE (MarketContextId, SignalId, HorizonMinutes));

IF NOT EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001')
INSERT INTO dbo.SchemaMigrations (Version, Description) VALUES ('001', 'Esquema base');
