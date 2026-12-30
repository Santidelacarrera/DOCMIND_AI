# Guion de demostración empresarial (≈ 20 minutos)

Para mostrar DocMind AI a un cliente o a ingenieros, o para probarlo por tu cuenta. Todo es ficticio: empresas, personas, RUT y documentos. No hace falta ninguna cuenta externa ni clave de IA. La demo técnica sin interfaz está en [DEMO.md](DEMO.md).

## Preparación (una vez)

Necesitas Docker con Compose. Desde la raíz del repositorio:

```bash
cp .env.example .env
```

En `.env`, cambia el valor de esta línea, que hace que el sistema lea los documentos con reglas, sin red, sin clave y sin IA:

```bash
LLM_PROVIDER=rules
```

Opcional, también en `.env`: `FREE_PAGES_PER_MONTH=200` si vas a subir muchos archivos en vivo (la demo usa 17 de las 20 páginas mensuales del plan gratuito) y `CONVERSATION_ENCRYPTION_KEY` con un texto largo y aleatorio para que el asistente guarde sus conversaciones.

Levanta el sistema y siembra la empresa de demostración:

```bash
docker compose up --build -d --wait
docker compose exec api python scripts/seed_demo.py
```

El script te pide una contraseña de 12 caracteres o más, crea con ella la cuenta `demo-aurora@example.com` y termina con «Demo lista» y un resumen de qué mirar en cada pantalla. Después entra en <http://localhost:3000>.

* **La contraseña:** deja que el script la pida; no se ve al escribirla ni queda guardada. `--password` y `DEMO_PASSWORD` son para pruebas automáticas: escritas en un comando quedan en el historial de la terminal.
* **Repetir:** con la misma cuenta y su contraseña agrega solo lo que falte; reconoce los documentos por su nombre y no duplica. Las fechas se calculan el día en que se siembra: si la demo es semanas después, usa otra cuenta (`--email demo-marzo@example.com`) para tener vencimientos próximos.
* **Sin Docker:** `python scripts/seed_demo.py --base-url http://localhost:8000` desde `backend/`, con la API, el worker y Redis en marcha. Sin Tesseract y Poppler agrega `--no-scan`; sin `QDRANT_URL` no hay preguntas con cita.
* **Otro servidor:** el script se niega a usar una dirección que no sea de este equipo, salvo con `--allow-remote`. `LLM_PROVIDER=rules` no arranca en staging ni producción.
* **Si algo queda pendiente** lo dice con su código (`[FALTA] …`) y termina con error. Un documento que no avanza casi siempre es el worker detenido: `docker compose ps`.

### Qué queda cargado

| Documentos | Para mostrar |
|---|---|
| 3 facturas de *Comercial Andes Ejemplo* | Meses distintos, una vencida, dos por vencer y un monto atípico |
| Factura de *Transportes Ejemplo Norte* | RUT del receptor con dígito verificador incorrecto |
| Factura 880 de *Servicios Digitales Ejemplo*, dos veces | Folio repetido |
| Factura 901 | IVA que no es el 19 % del neto |
| Nota de crédito, factura exenta y boleta | La nota resta; la exenta no lleva IVA; la boleta no trae neto ni IVA |
| Factura escaneada de *Ferreteria Ejemplo Centro* | OCR |
| Contrato de mantención y contrato de arriendo | Términos próximos, cláusulas de riesgo, comparación |
| Política de vacaciones (Word) | Preguntas con cita |

Hay dos proyectos (*Compras* y *Contratos y personal*), tres esquemas y tres reglas de alerta. Todos los RUT son ficticios y pasan el dígito verificador, salvo el que está mal a propósito.

### Qué es y qué no es `rules`

Son reglas que buscan rótulos como «Folio:», «Neto:» o «Fecha de vencimiento:». Los valores salen de verdad del documento, con su página y su texto, y pasan por la misma validación, revisión y exportación que con un modelo. **No es IA y no hay que presentarlo como tal:** la ficha del documento dice «Extraído por reglas, sin IA». Lee los campos de los esquemas de DTE chileno y contrato; un campo con otro nombre queda vacío, y un documento con otro diseño puede quedar casi vacío. Por eso no sirve para mostrar qué pasaría con las facturas reales del cliente. Para eso está el piloto con un modelo ([LLM_PRODUCTION_SETUP.md](LLM_PRODUCTION_SETUP.md), [PILOT.md](PILOT.md)).

`LLM_PROVIDER=mock`, el valor por defecto, devuelve siempre los mismos valores de prueba sin leer el documento. El script se detiene si el servidor lo usa.

## Recorrido

Qué decir va en cursiva. Abre antes una ventana privada para el paso 9.

### 1. Panel y proyectos (2 min)
**Panel**: documentos, pendientes de revisión y consumo. **Miembros**: roles (owner, admin, member, viewer) y permisos por proyecto. *Cada persona ve solo los proyectos a los que tiene acceso; lo decide el servidor, no la pantalla.*

### 2. Documentos (2 min)
En **Documentos** filtra por folio `880` o por monto. Sube algo en vivo: un PDF, Word o Excel ficticio. *Se revisa el tipo real del archivo, su tamaño y sus páginas; Word o Excel con macros se rechaza, y un archivo idéntico en el mismo proyecto no se guarda dos veces.*

### 3. Una factura y su evidencia (3 min)
Abre `factura_andes_4588.pdf`: tipo, folio, fechas, emisor, receptor, RUT y montos, cada uno con el texto literal del que salió. Abre también la escaneada: su texto viene del OCR y, si una palabra se leyó con duda, el campo pide revisión. *Un valor que no se encuentra en el documento se marca; no se da por bueno.*

### 4. Revisión humana (3 min)
En **Revisión humana** abre `factura_transportes_1207_rut_invalido.pdf`. El RUT del receptor termina en 8 y debería terminar en 7. Corrígelo a `77654321-7` con un motivo y aprueba. Los contratos también esperan: la contraparte y la ley aplicable siempre las confirma una persona. *Queda registrado quién corrigió, qué valor había y por qué.* Exporta la extracción a Excel.

### 5. Tributario (3 min)
En **Tributario**: folio repetido, IVA descuadrado y, si no hiciste el paso anterior, el RUT inválido. Cada hallazgo nombra el documento y el texto en que se apoya. En la pestaña de exportación baja el libro de compras: entran los documentos recibidos por el RUT de la empresa, así que la factura del RUT malo aparece recién después de corregirla. *Es una ayuda para revisar, no reemplaza al contador ni consulta al SII.*

### 6. Panel financiero (2 min)
Totales por mes, principales proveedores y el valor atípico (los equipos de climatización). La nota de crédito resta. *La factura repetida está sumada dos veces: el sistema la señala, pero no la borra por su cuenta.*

### 7. Vencimientos (2 min)
En **Alertas**, los avisos de lo que vence en 30 días, la factura sobre $5.000.000 y los campos con baja confianza. En **Calendario**, las mismas fechas y las de los contratos, con su documento; se puede descargar para otro calendario.

### 8. Contratos y preguntas (3 min)
En **Riesgos contractuales** analiza `contrato_mantencion_andes.pdf`: renovación automática, multa sin tope, término anticipado. En **Comparación**, los dos contratos. *Es un análisis orientativo por reglas; no reemplaza a un abogado.*

Abre la consulta con citas en <http://localhost:3000/ask> (también con Ctrl+K, «Consulta rápida») o el **Asistente** y pregunta «¿Cuántos días de vacaciones tienen los empleados?»: responde 23 días, con el documento y la página. Luego «¿Cuál es el color favorito del gerente?»: dice que no encontró información. *Con esta configuración no redacta nada: copia la frase del documento y cita de dónde viene.* La búsqueda de la demo compara palabras (`EMBEDDING_PROVIDER=hashing`): si reformulas mucho la pregunta puede no encontrar la respuesta, así que ensaya antes las que vayas a usar.

### 9. Aislamiento entre empresas (2 min)
En la ventana privada crea otra organización, por ejemplo *Orion Demo*, y haz la misma pregunta: no ve nada de Aurora. Pega ahí la dirección de un documento de Aurora: no se puede abrir, igual que si no existiera. *La separación se prueba en cada cambio del código, en la API, en el índice de búsqueda y con seguridad por fila en PostgreSQL.*

## Preguntas difíciles y respuestas honestas

* *¿Esto que vi es IA?* La extracción de esta demo, no: son reglas. Con un modelo configurado, el resto del recorrido es el mismo.
* *¿Qué precisión tiene con mis documentos?* No está medida. Lo medido hasta ahora es con documentos sintéticos y no dice cómo le irá a los tuyos. Se responde con un piloto de 30 a 50 documentos tuyos anonimizados ([PILOT.md](PILOT.md), [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md)).
* *¿Dónde van mis datos?* En esta demo, a ninguna parte: todo corre en este equipo. Con un modelo externo, el texto del documento va al proveedor elegido ([LOCAL_PROCESSING.md](LOCAL_PROCESSING.md)).
* *¿Se equivoca?* Sí. Por eso cada valor lleva su evidencia y lo dudoso espera a una persona. Un valor con evidencia tampoco es una garantía: puede haber varios candidatos en la página.
* *¿Está conectado con el SII?* No. Lee el documento o el XML del DTE y revisa RUT, IVA y folios; no valida la firma electrónica ni consulta al SII.
* *¿Está en producción?* Es apto para un piloto controlado ([DECISIONS_2026-11-10.md](DECISIONS_2026-11-10.md)). Lo que falta está en [PRODUCTION_CHECKLIST.md](PRODUCTION_CHECKLIST.md).

## Después de la demo

`docker compose down -v` borra la base, los archivos y el índice de este equipo, con todo lo que hayas cargado.
