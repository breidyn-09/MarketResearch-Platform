SET NOCOUNT ON;
SET XACT_ABORT ON;

IF EXISTS (SELECT 1 FROM dbo.SchemaMigrations WHERE Version = '001d')
    RETURN;

IF COL_LENGTH('dbo.AgentOutputEvidence', 'Role') IS NULL
    THROW 51007, 'AgentOutputEvidence.Role is missing; migration stopped.', 1;

IF EXISTS (SELECT 1 FROM dbo.AgentOutputEvidence WHERE LEN(Role) > 200)
    THROW 51008, 'AgentOutputEvidence.Role exceeds the new supported length.', 1;

ALTER TABLE dbo.AgentOutputEvidence ALTER COLUMN Role NVARCHAR(200) NULL;

INSERT INTO dbo.SchemaMigrations (Version, Description)
VALUES ('001d', 'Etiquetas extensas de rol en evidencia de agentes');
