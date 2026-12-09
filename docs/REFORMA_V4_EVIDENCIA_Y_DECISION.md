# Reforma V4 · NBA · 10-12-2026

## Qué cambia
- `src/basketball_ai_lab/decision_audit.py` introduce **calibración candidata shadow** por mercado y versión, sin alterar un único pick ni una cuota archivada.
- El entrenamiento del residual solo emplea predicciones **ya liquidadas antes del instante de creación** de la selección evaluada. Se excluye el mismo evento. Umbral: 30 partidos independientes anteriores y contracción fija de 40 observaciones; no se optimiza mirando el holdout.
- Se comparan Brier y logloss originales y shadow; todas las propuestas contienen `promote: false`, aun cuando puntúen mejor. Es análisis, no aprendizaje desplegado.
- Las adicionales se puntúan aparte únicamente con precios de The Odds API archivados correctamente **antes** del salto inicial; no se mezclan cuotas justas `1/p`.
- El selector adicional `choose_extra` descarta ahora cotizaciones de mercado actualizadas/capturadas hace más de 24 horas, también al construir consenso de casas independientes. Si no existen dos casas recientes y contrapartes del mismo contrato, no se publica adicional.
- El workflow semanal de investigación publica `research/decision_audit.json` sin realizar solicitudes ESPN ni consumir The Odds API.

## Evidencia que motivó la intervención
- Top 3: 396 evaluadas / 335 aciertos (84,60 %), pero las cuotas son matemáticas y no comparables a ofertas.
- De las 17 adicionales reales liquidadas, hay 4 aciertos, 13 fallos y -9,26 unidades simuladas; únicamente 2 pertenecen al guard de mercado V3. No se puede evaluar ese guard como una estrategia validada con dos pruebas.
- La investigación walk-forward previa es exploratoria: una reconstrucción posterior de box scores no prueba que estuvieran disponibles en T. Los modos `strict_captured` y `historical_reconstruction` permanecen separados.
- En la versión V3, la diferencia entre precisión observada y probabilidad media puede deberse a calibración imperfecta y líneas teóricas; el nuevo informe permite medirlo sin confundirlo con edge.

## Puertas de calidad antes de V4 operativo
1. Nunca reescribir Top 3, adicionales, timestamps, precios o contratos existentes.
2. Evaluar sobre capturas prepartido verificables, sin resultados posteriores como features.
3. Comparar por mercado+versión y juegos únicos, no mezclar tres selecciones correlacionadas de un mismo partido como si fueran independientes.
4. Exigir mejora en Brier y logloss y evidencia prospectiva con cotizaciones **reales comparables** antes de aplicar recalibración en producción.
5. No obligar a llenar tres posiciones o publicar una adicional cuando no hay suficiente evidencia.
6. Mantener el presupuesto gratuito de cuota: la reforma no crea ninguna petición adicional.

Ejecutar: `PYTHONPATH=src python -m basketball_ai_lab.decision_audit`.

**Estado:** V4 es una capa de auditoría/política prudente sobre V3. No afirma rentabilidad ni altera automáticamente las probabilidades operativas.
