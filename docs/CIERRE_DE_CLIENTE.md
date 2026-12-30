# Cierre de un cliente

Qué hacer cuando un cliente termina su contrato: entregarle todo lo suyo y borrarlo de DocuMind. Lo hace un operador a mano con `backend/scripts/close_organization.py`; no hay botón ni endpoint. **Borrar no tiene vuelta atrás.**

> **Los plazos los fija el abogado, no esta guía.** Cuántos días hay para entregar y para borrar, y qué registros exige conservar la ley (por ejemplo, los tributarios), sale del contrato y del DPA ([borrador](DPA_TEMPLATE_CL_21719.md), punto 3.6), que un abogado tiene que revisar.

## Antes de empezar

1. Ten por escrito la solicitud del cliente y la fecha acordada.
2. Avisa a las personas del cliente: **las conversaciones con el asistente son privadas de cada una y no van en el export**. Quien las quiera las exporta con su cuenta en Privacidad, antes del cierre.
3. Cancela la suscripción en la pasarela de pago, si la hay. El cierre se niega mientras siga activa (una cancelación «al final del período» cuenta como activa hasta que el período termina). Un plan vendido por transferencia no impide cerrar, porque no hay cobros que detener.
4. Usa el mismo entorno que el worker: base de datos (con RLS, `DATABASE_SYSTEM_URL`), almacenamiento y `QDRANT_URL`. El script se niega si el almacenamiento no parece ser el de esa organización o si falta Qdrant y hay documentos indexados.
5. Prepara una carpeta en disco cifrado, con espacio para todos los archivos del cliente. En Docker, móntala, porque el contenedor es de solo lectura:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm -v /ruta/cifrada:/salida worker \
  python scripts/close_organization.py --organization-id <ORG_ID>
```

## Pasos

Los comandos van desde `backend/`. Cada uno imprime una línea JSON; si se detiene, trae un código, qué hacer, y termina con estado 1.

**1. Simular.** No escribe nada. Muestra el nombre, las filas por tabla, los archivos, los bytes de la versión actual de cada documento y, en `blockers`, lo que impediría borrar.

```bash
python scripts/close_organization.py --organization-id <ORG_ID>
```

**2. Exportar.**

```bash
python scripts/close_organization.py --organization-id <ORG_ID> --export /salida/cliente.zip
```

| En el zip | Qué es |
|---|---|
| `documentos/<id>/v<n>-<nombre>` | Cada original y sus versiones |
| `extracciones/<id>.json` y `extracciones.csv` | La última extracción de cada documento, con sus correcciones |
| `organizacion.json`, `miembros.json`, `proyectos.json` | Datos de la organización, personas con su rol y proyectos |
| `reglas/`, `aprobaciones/` | Esquemas, clasificación, alertas, automatizaciones, flujos, webhooks y aprobaciones |
| `auditoria.json` | El historial de auditoría |
| `indice.json` | SHA-256 y tamaño de cada archivo, qué no se incluye y por qué, y `problems` |

No lleva contraseñas, claves de API, invitaciones, secretos ni la dirección completa de los webhooks (solo el servidor), ni los documentos que el cliente ya había eliminado. Si `problems` no es 0, falta algún original en el almacenamiento o no coincide con su hash: revísalo antes de seguir.

**3. Entregar.** Envía el zip por un canal seguro y espera la confirmación escrita del cliente de que lo abrió.

**4. Borrar.** Pide el nombre exacto y el export, que se vuelve a verificar: si después de exportar alguien cambió un documento, una corrección, un proyecto, una regla o una aprobación, se niega y hay que exportar de nuevo.

```bash
python scripts/close_organization.py --organization-id <ORG_ID> --delete \
  --confirm-name "<nombre exacto>" --export-file /salida/cliente.zip
```

`--skip-export` en lugar de `--export-file` borra sin export; úsalo solo si el cliente renunció a él por escrito.

**5. Comprobar y limpiar.** Repite el paso 1: debe responder `ORGANIZATION_NOT_FOUND` con la fecha del cierre. Borra tu copia del zip cuando venza el plazo acordado.

## Si se detiene a medias

El orden es: dejar la organización en solo lectura, borrar vectores, borrar archivos y, al final, todas las filas en una sola transacción. Si falla el almacenamiento o Qdrant, **no se borra ninguna fila** y basta con repetir el mismo comando, con el mismo export. Mientras tanto las personas solo pueden leer, y las claves de API, las invitaciones pendientes y los webhooks quedan apagados.

Si el cliente se arrepiente antes de que se borren archivos (por ejemplo, con `VECTOR_STORE_UNAVAILABLE`), los roles anteriores están en la última fila de auditoría `organization.closing`. Al devolverlos, un cierre posterior empieza de cero; las claves hay que crearlas de nuevo y los vectores se rehacen con `scripts/reindex_vectors.py --organization-id <ORG_ID>`.

## Qué queda

- **Una constancia sin datos personales**: una fila de auditoría `organization.closed` con el id de la organización, los conteos y si hubo export verificado.
- **Cuentas de las personas.** Quien pertenece a otra organización sigue igual. La cuenta de los demás se elimina si nada más la nombra. Si algo la nombra (el historial de otra organización o sus propios registros de inicio de sesión), se conserva la fila para que ese historial siga siendo cierto, pero vacía: correo y contraseña al azar, sin segundo factor y desactivada. El correo queda libre para registrarse de nuevo. Quien ya había salido de la organización antes del cierre no se toca.
- **Copias de seguridad.** Las hechas antes del cierre siguen conteniendo todo. Con el servicio `backup` incluido se borran al superar `BACKUP_RETENTION_DAYS` (14 por defecto), y solo cuando corre la copia siguiente: cuenta unos 16 días. Con una base gestionada (Railway u otra) mandan sus propios plazos, igual que en las copias fuera del servidor, los snapshots de Qdrant, las versiones antiguas del bucket y los logs. Díselo al cliente con fecha.
- **Si restauras una copia anterior al cierre, el cliente vuelve**: repite el borrado antes de abrir el servicio.

---
Relacionado: [DATA_RETENTION.md](DATA_RETENTION.md), [BACKUP_AND_RESTORE.md](BACKUP_AND_RESTORE.md), [PRIVACY.md](PRIVACY.md)
