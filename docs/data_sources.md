# Fuentes iniciales

Verificación de documentación oficial: 2026-12-17. Las URLs guardadas en `dbo.Sources` son endpoints de datos o feeds oficiales. Las puntuaciones de fiabilidad se dejan `NULL` hasta medirlas con un método documentado.

| Registro | Tipo | URL guardada | Verificación y alcance |
| --- | --- | --- | --- |
| MetaTrader 5 terminal (broker feed) | MARKET | [Integración Python](https://www.mql5.com/en/docs/python_metatrader5) | El paquete Python se comunica con el terminal MT5. Se deja inactivo hasta confirmar una cuenta de bróker; el terminal está instalado, pero no se verificó una sesión demo. |
| FRED / ALFRED | ECONOMIC | [Documentación de FRED API](https://fred.stlouisfed.org/docs/api/fred/) | La documentación cubre acceso a FRED y ALFRED. Se deja inactivo hasta que exista una clave API gratuita en la configuración local. |
| ECB Data Portal | ECONOMIC | `https://data-api.ecb.europa.eu/service/` | El [servicio SDMX del BCE](https://data.ecb.europa.eu/help/api/overview) da acceso programático a datos y metadatos estadísticos. |
| Eurostat Statistics API | ECONOMIC | `https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/` | La [documentación oficial](https://ec.europa.eu/eurostat/en/web/user-guides/data-browser/api-data-access/api-introduction) describe las APIs REST gratuitas y sus endpoints. El sistema almacenará su hora de disponibilidad como aproximada porque la API expone la versión más reciente, no vintages. |
| GDELT DOC 2.0 | AGGREGATOR | `https://api.gdeltproject.org/api/v2/doc/doc` | La [documentación del API](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/) documenta búsqueda de artículos y modos JSON/RSS. Se usa para descubrimiento, no para verificar hechos. |
| ECB Press Releases RSS | OFFICIAL | `https://www.ecb.europa.eu/rss/press.html` | Feed enlazado desde la [página oficial de RSS del BCE](https://www.ecb.europa.eu/home/html/rss.en.html). |
| Federal Reserve Monetary Policy RSS | OFFICIAL | `https://www.federalreserve.gov/feeds/press_monetary.xml` | Feed de comunicados de política monetaria enlazado desde la [página oficial de RSS de la Reserva Federal](https://www.federalreserve.gov/feeds/feeds.htm). |
| BLS Employment Situation RSS | OFFICIAL | `https://www.bls.gov/feed/empsit.rss` | Feed enlazado desde la [página oficial RSS del BLS](https://www.bls.gov/feed/). |
| BLS Consumer Price Index RSS | OFFICIAL | `https://www.bls.gov/feed/cpi.rss` | Feed enlazado desde la [página oficial RSS del BLS](https://www.bls.gov/feed/). |
| Eurostat Statistics Updates RSS | OFFICIAL | `https://ec.europa.eu/eurostat/api/dissemination/catalogue/rss/en/statistics-update.rss` | Feed descrito en la [documentación RSS del catálogo de Eurostat](https://ec.europa.eu/eurostat/web/user-guides/data-browser/api-data-access/api-detailed-guidelines/catalogue-api/rss). Informa cambios del catálogo y datasets; no sustituye al feed de noticias. |

Los feeds de noticias de Eurostat se generan a partir de alertas configuradas por tema. No se inventó una URL de noticias: la integración podrá guardar el feed específico cuando se configure una alerta en el sitio oficial. Las filas de `Sources` registran fuentes previstas; por sí solas no prueban que una descarga haya ocurrido o que una credencial esté configurada.

El activo inicial es `EURUSD`, clase `FX`, monedas `EUR` y `USD`, con `PipSize=0.0001` (convención estándar de pip). Debe revisarse si el bróker usa una definición de instrumento distinta.
