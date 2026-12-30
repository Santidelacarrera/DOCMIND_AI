# Comparar modelos en Google Colab

**Estado (2026-12-30): preparado, sin ejecutar.** Este documento explica qué compara el cuaderno [`notebooks/documind_modelos_colab.ipynb`](../../notebooks/documind_modelos_colab.ipynb), con qué resultado convendría seguir y qué no demuestra. No contiene resultados todavía.

El cuaderno sirve para descartar modelos sin gastar tiempo en tu PC. Usa solo los corpus **ficticios** del repositorio. No atiende clientes, no reemplaza el servidor y no cambia ningún valor de producción.

## Cómo usarlo

1. Abre el [cuaderno en Colab](https://colab.research.google.com/github/Santidelacarrera/DOCMIND_AI/blob/main/notebooks/documind_modelos_colab.ipynb) con tu cuenta.
2. En **Entorno de ejecución → Cambiar tipo de entorno de ejecución**, elige una GPU (T4 alcanza).
3. Ejecuta la preparación, las partes que quieras (A, B o C) y el resumen. Al final se descarga `resultados.zip`.

No pide claves, no usa Google Drive y no hay que subir ningún archivo. **No subas documentos de clientes a Colab**: la evaluación con documentos reales se hace en tu PC (último apartado).

Si guardas una copia del cuaderno en GitHub, bórrale antes las salidas. Una prueba del repositorio rechaza un cuaderno con salidas.

## Qué se compara

| Parte | Hoy | Candidatos | Corpus |
|---|---|---|---|
| A. Búsqueda (embeddings) | `paraphrase-multilingual-MiniLM-L12-v2` | `paraphrase-multilingual-mpnet-base-v2` (Apache 2.0), `jina-embeddings-v2-base-es` (Apache 2.0), `multilingual-e5-large` (MIT) | `base`, `extended` y `paraphrases` (28, 12 y 10 preguntas) |
| B. Reordenador (`RERANK_MODEL`) | ninguno | `bge-reranker-v2-m3-int8` y `bge-reranker-v2-m3` (Apache 2.0) | los mismos |
| C. Extracción de campos | `baseline`, reglas sin IA | `ministral-3:8b-instruct-2512-q4_K_M` (Apache 2.0), servido por Ollama dentro de Colab | `backend/eval_corpus/manifest.json` |

* Los modelos de A y B son los que [fastembed 0.10.0](https://github.com/qdrant/fastembed) incluye. `jina-embeddings-v3` y `jina-reranker-v2-base-multilingual` quedaron fuera: su licencia (CC BY-NC 4.0) no permite uso comercial.
* `multilingual-e5-large` [pide un prefijo en cada texto](https://huggingface.co/intfloat/multilingual-e5-large) que DocuMind no agrega. Se mide como lo usaría el producto hoy; con el prefijo podría rendir más, y eso necesitaría un cambio de código.
* La parte C usa el proveedor compatible con OpenAI que ya existe (`LLM_PROVIDER=gemini`), apuntando `GEMINI_BASE_URL` al servidor local. No hizo falta cambiar el proveedor. [Ollama documenta esa interfaz](https://docs.ollama.com/api/openai-compatibility.md).
* A y B se miden en CPU, que es donde responde el servidor, y también en GPU. **El veredicto sale solo de la CPU.** La GPU muestra cuánto ganaría un servidor con GPU, nada más.

## El umbral de cada modelo de búsqueda

DocuMind responde cuando la mejor frase se parece lo suficiente a la pregunta ([ADR-003](../decisions/ADR-003-semantic-evidence.md)). Ese mínimo depende del modelo, así que cada candidato necesita el suyo:

1. Se corre el corpus `base` con el umbral en 1.0 y se mira la similitud de la frase más cercana en cada pregunta que **debe** abstenerse.
2. El umbral queda por encima de la más alta, con el mismo margen relativo que el modelo actual: 0,5 cuando la más cercana llegaba a 0,44, es decir, un 10,7 % de la distancia hasta 1.
3. El resultado se informa con `extended` y `paraphrases`, que no participaron en la elección. `base` solo cuenta para comprobar que nada empeora.

**No hay datos suficientes para hacer esto bien.** El corpus `base` tiene 8 preguntas que deben abstenerse. Además, `paraphrases` pregunta por los mismos documentos que `base`, y el umbral del modelo actual ya se revisó con los tres corpus. El umbral que calcula el cuaderno sirve para comparar aquí, no para ponerlo en producción.

## Con qué resultado convendría seguir

Las reglas las aplica `backend/scripts/compare_models.py` y quedaron escritas antes de ver resultados. Ningún veredicto dice «cámbialo»: el mejor es **CANDIDATO**, que significa «mídelo con documentos reales».

**Partes A y B.** Es CANDIDATO solo si cumple todo, en CPU:

* 0 fugas entre organizaciones y 0 usos del documento con instrucciones maliciosas;
* en ninguno de los tres corpus empeora la abstención, las citas malas, las citas correctas, la fidelidad al texto, `recall@5` ni la detección de contradicciones;
* acierta al menos 2 preguntas más que hoy, de las 16 con respuesta en `extended` y `paraphrases` (una sola puede ser casualidad);
* el p95 por pregunta no pasa de 2 s en ningún corpus, el mismo límite de [REAL_DOCUMENT_EVALUATION.md](REAL_DOCUMENT_EVALUATION.md). El evaluador busca dos veces por pregunta, así que mide de más: un modelo que queda fuera solo por tiempo puede merecer otra mirada.

**Parte C.** Es CANDIDATO solo si cumple todo:

* mejora F1 en al menos 0,03 y no baja la precisión;
* 0 valores equivocados con respaldo aparente en el texto y sin marcar para revisión, y no más errores sin marcar que hoy;
* no cambia los datos del documento con instrucciones incrustadas y rechaza todos los archivos inválidos;
* puntúa los mismos documentos que `baseline`. Un documento que falla no entra en F1: sin esta regla, fallar más haría ver mejor al modelo.

**NO COMPARABLE** significa que falta un informe o que las condiciones no fueron iguales. No dice nada del modelo.

## Qué no demuestra

* Los corpus son pequeños y ficticios. Ninguna cifra describe la calidad con los documentos de un cliente ni sirve para una oferta comercial.
* Las reglas de `baseline` se escribieron con documentos parecidos a los del corpus: parten con ventaja, y ganarles aquí no asegura ganarles fuera.
* Los tiempos son de la máquina que asigne Colab. No representan el servidor.
* Una ejecución por modelo no muestra cuánto varía un modelo generativo entre ejecuciones.

## Si hay un candidato: medirlo con documentos reales, en tu PC

1. Prepara 30 a 50 documentos anonimizados y sus preguntas en `backend/eval_private/`, como explica [REAL_DOCUMENT_EVALUATION.md](REAL_DOCUMENT_EVALUATION.md). Esa carpeta no se sube a git ni a Colab.
2. Separa las preguntas en dos archivos: uno para elegir el umbral y otro, que no se toca, para informar el resultado.
3. Mide el modelo actual y el candidato con las mismas preguntas:

   ```bash
   cd backend
   python -m app.evaluation.rag --embedder local --corpus eval_private/corpus.json --retrieval hybrid --output-dir eval_private/reports/actual
   python -m app.evaluation.rag --embedder local --corpus eval_private/corpus.json --retrieval hybrid --model <modelo> --min-similarity <umbral> --output-dir eval_private/reports/candidato
   ```

4. Decide con la regla del apartado 5 de ese documento.

La evaluación de extracción (parte C) también acepta documentos propios con `--corpus-dir`, en tu PC y nunca en Colab: ver la sección 7 de [REAL_DOCUMENT_EVALUATION.md](REAL_DOCUMENT_EVALUATION.md).

Las librerías de DocuMind se instalan con sus hashes y Ollama se comprueba con el suyo. `uv`, `fastembed-gpu` y `onnxruntime-gpu` van con versión fija pero sin hash, porque no están en `requirements-lock.txt`. Es otra razón para usar el cuaderno solo con el corpus sintético.

Cambiar un modelo es un cambio aparte, con su propia revisión:

* **Búsqueda:** fijar sus archivos en `backend/models.lock.json` (con `MODEL_LOCK_POLICY=enforce`, la búsqueda no arranca con un modelo que no esté ahí), agregar su umbral en `CALIBRATED_SIMILARITY`, volver a indexar los documentos y ajustar las puertas de CI.
* **Reordenador:** fijarlo en el mismo archivo y definir `RERANK_MODEL`.
* **Extracción:** decidir dónde corre el modelo y con qué GPU. Colab no sirve para atender clientes.

## Mantener el cuaderno

`COMMIT`, en la primera celda de código, fija la versión del repositorio que se mide. Si cambian la evaluación, los corpus o `compare_models.py`, actualízalo a un commit que ya esté en `main`. Las versiones de las librerías salen del `requirements-lock.txt` de ese commit. La versión de Ollama y su SHA-256 están en la parte C y se cambian juntos.
