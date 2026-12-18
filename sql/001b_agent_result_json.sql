SET NOCOUNT ON;
SET XACT_ABORT ON;

IF EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001b')
    RETURN;

IF COL_LENGTH('dbo.AgentOutputs', 'ResultJson') IS NOT NULL
    THROW 51005, 'Unexpected AgentOutputs.ResultJson column; migration stopped.', 1;

ALTER TABLE dbo.AgentOutputs ADD ResultJson NVARCHAR(MAX) NULL;
EXEC(N'ALTER TABLE dbo.AgentOutputs
    ADD CONSTRAINT CK_AgentOutputs_ResultJson
    CHECK (ResultJson IS NULL OR ISJSON(ResultJson) = 1)');

INSERT INTO dbo.SchemaMigrations (Version, Description)
VALUES ('001b', 'Persistencia exacta de contratos AgentResult');
