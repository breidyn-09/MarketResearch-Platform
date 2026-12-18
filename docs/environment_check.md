# T00: verificación del entorno

Fecha de comprobación: 2026-12-17
Directorio inspeccionado: `C:\Users\Lenovo\Documents\Codex\2026-12-17\hol`

## Resultado

T00 quedó verificada con los datos que el usuario comprobó desde PowerShell. Python 3.12.10 está disponible y la conexión a SQL Server funcionó con autenticación Windows. El lanzador `py` no detecta Python 3.12, aunque se puede ejecutar por su ruta completa. La base `MarketResearch` ya existe; no se creó ni modificó.

## Comprobaciones

| Componente | Resultado observado | Estado |
| --- | --- | --- |
| Directorio | Solo estaban `work/` y `outputs/`; no había archivos de proyecto. | Verificado |
| Git | `git version 2.56.1.windows.1`; el directorio no pertenece a un repositorio Git (`git rev-parse` falló). | Verificado |
| Python | `py -0p` muestra Python 3.14.3 en `C:\Program Files\Python314\python.exe`, pero no detecta 3.12. La búsqueda de rutas encontró `C:\Users\Lenovo\AppData\Local\Programs\Python\Python312\python.exe`; ejecutarlo directamente confirmó Python 3.12.10 y pip 25.0.1. `py -3.12` todavía falla con “No suitable Python runtime found”. | Versión requerida disponible; problema de detección del lanzador `py`. Puede usarse la ruta completa mientras tanto. |
| SQL Server instalado | El registro contiene la instancia `SQLSERVER2026`, versión de instalación `16.0.1000.6`, edición `Developer Edition`. La clave del servicio apunta a `sqlservr.exe` con `-sSQLSERVER2026`. | Instalación registrada; runtime no confirmado |
| Autenticación SQL | El registro de la instancia contiene `LoginMode=2` (modo mixto configurado). | Configuración de registro verificada; inicio de sesión efectivo no probado |
| Servicio SQL | El usuario confirmó que `MSSQL$SQLSERVER2026` aparece como `running` en su PowerShell. El entorno de esta sesión no puede consultar el servicio y no ve un proceso `sqlservr.exe`. | Running según el usuario; acceso desde esta sesión no confirmado |
| Protocolos SQL | Registro: Shared Memory habilitado, TCP/IP deshabilitado, Named Pipes deshabilitado; SQL Browser está configurado en inicio manual. | Configuración leída; no se modificó |
| Conexión y base | El resultado de `sqlcmd` ejecutado por el usuario confirma `ServerName=bre\SQLSERVER2026`, `ProductVersion=16.0.1230.4`, `Developer Edition (64-bit)`, `IntegratedOnly=0` y `MarketResearchDbId=9`. La conexión con `-E` funcionó. La prueba PyODBC desde el PowerShell del usuario ejecutó `SELECT 1` correctamente (`1 passed in 0.71s`). | Conexión Windows confirmada; modo mixto confirmado; la base existe; T03 verificada. |
| Driver ODBC | El registro de 64 bits lista `ODBC Driver 17 for SQL Server` y `SQL Server`; no lista el Driver 18. `sqlcmd.exe` está instalado y usa Microsoft ODBC Driver 17. La consulta PowerShell por CIM no pudo acceder al recurso, por eso se contrastó el registro. | Driver 17 disponible; Driver 18 ausente |
| MetaTrader 5 | Existe `C:\Program Files\MetaTrader 5\terminal64.exe`, versión de archivo/producto `5.0.0.6140`. En T10, el usuario inició sesión en una cuenta demo Exness; el terminal recibió cotizaciones y expuso el símbolo `EURUSDm`. La ingesta y la comparación de velas H1/M5 están documentadas en [`mt5_clock_check.md`](mt5_clock_check.md). | Última versión confirmada; feed demo verificado |
| Paquetes Python 3.12 | En el Python global 3.12.10 no estaban instalados `MetaTrader5`, `pyodbc`, `pytest`, `ruff` ni `mypy`. El entorno `.venv` del proyecto tiene `pyodbc`, `pytest`, `ruff`, `mypy` y la base de datos `tzdata`; MetaTrader5 se declara como extra opcional de Windows. | Entorno virtual listo; conector MT5 requiere instalar el extra y disponer de una sesión demo con feed |

## Bloqueos y continuación

1. Opcionalmente, reparar o registrar Python 3.12.10 para que `py -3.12` lo detecte. El entorno virtual del proyecto funciona.

## Validación T11 FRED/ALFRED — 2026-12-18

El usuario configuró la clave en `.env` (ignorado por Git). La ingesta real activó el registro `FRED / ALFRED` y guardó 24,114 observaciones entre CPIAUCSL, FEDFUNDS, GDPC1, PAYEMS y UNRATE. Una repetición no agregó filas. La prueba optativa de integración consultó revisiones reales de UNRATE, verificó que dos cortes `as_of` devolvieran los vintages correctos y terminó con `1 passed`; las inserciones de prueba quedaron revertidas. Ver [`data_sources.md`](data_sources.md) para los conteos y la regla de disponibilidad al final del día UTC.

T00 y T03 están completadas. T01 y T02 también pasaron sus pruebas.

Antes de T04, la base contenía nueve tablas heredadas: `AgentOutputs`, `EconomicData`, `FinalAnalyses`, `GeopoliticalEvents`, `MarketContexts`, `MarketData`, `NewsEvents`, `Outcomes` y `Sources`. La consulta reportó cero filas en cada una. Seis (`AgentOutputs`, `FinalAnalyses`, `MarketContexts`, `MarketData`, `Outcomes`, `Sources`) también aparecen en el esquema objetivo con definiciones distintas. El script T04 comprueba otra vez que no haya filas ni tablas inesperadas y después reemplaza las nueve estructuras heredadas por el esquema de 22 tablas.

## Cierre de T04 y T05

El usuario ejecutó la migración en su SQL Server y la prueba de repetición pasó. La comprobación de T04 se amplió para contrastar las tablas y el número de claves foráneas y restricciones CHECK de cada tabla mediante `INFORMATION_SCHEMA`. La ejecución desde PyCharm con Python 3.12 mostró una prueba aprobada.

El usuario insertó EURUSD y las fuentes iniciales. La prueba de integración de T05 ejecutó el sembrado dos veces y terminó con `1 passed in 0.99s`. El entorno de comandos de Codex no pudo conectarse a la instancia local, por lo que la comprobación real se realizó en la sesión del usuario.

## Verificación T12: BCE y Eurostat — 2026-12-18

La prueba optativa en vivo consultó las tres series de tasas del BCE y el HICP de Eurostat y terminó con `1 passed`. La descarga real mediante `marketresearch ingest-europe` insertó **27,923 observaciones**: 10,214 para depósito (`DFR`), 7,183 para refinanciación principal (`MRR_FR`), 10,214 para facilidad marginal (`MLFR`) y 312 para HICP anual (`prc_hicp_minr`). La serie HICP cubre diciembre de 2000 a noviembre de 2026; las series del BCE llegan al 18 de diciembre de 2026. La consulta SQL confirmó ambos registros de fuente activos. La segunda ejecución insertó **cero** filas y clasificó las 27,923 como repeticiones. El HICP conserva las banderas estadísticas en el JSON crudo. Consulta [`data_sources.md`](data_sources.md) para la regla aproximada de `KnownTimeUtc` y la limitación de vintages de Eurostat.

La validación de código terminó con `120 passed, 6 skipped`; el test optativo en vivo de ECB/Eurostat pasó por separado (`1 passed`). Ruff informó `All checks passed!` y mypy `Success: no issues found in 40 source files`.
