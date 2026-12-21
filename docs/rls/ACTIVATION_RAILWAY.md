# Activar RLS en staging (Railway)

Guía paso a paso para activar Row-Level Security (fase 3, [RLS_DESIGN.md](../RLS_DESIGN.md)) en el entorno `docmind-ai-staging` de Railway. El código ya está listo y probado en CI (job `backend-postgres-rls`); activar solo cambia credenciales y variables. **Nada de esto se hace automáticamente: lo ejecuta el propietario.**

## Antes de empezar

- Haz una copia de la base de staging (Railway → servicio PostgreSQL → Backups) o un `pg_dump`.
- Ten a mano la conexión del dueño actual de las tablas (la `DATABASE_URL` que usan hoy `api`, `worker` y `scheduler`). Esa conexión pasa a llamarse **conexión de migraciones**.
- Genera dos contraseñas nuevas en tu gestor de secretos: una para `docmind_app` y otra para `docmind_system`.

## 1. Crear los roles (una vez, como administrador)

Conéctate a la base de staging con la conexión del dueño (Railway → PostgreSQL → Connect → `psql`) y ejecuta [`roles.sql`](roles.sql), reemplazando `<from-secret-manager>` por las dos contraseñas. No guardes las contraseñas en el repositorio.

Comprueba:

```sql
SELECT rolname, rolsuper, rolbypassrls FROM pg_roles WHERE rolname IN ('docmind_app', 'docmind_system');
-- docmind_app: f, f    docmind_system: f, t
```

## 2. Migraciones al día (como dueño)

Las migraciones siempre corren con la conexión del dueño. Si el paso de release de Railway ejecuta `alembic upgrade head`, agrega la variable `MIGRATION_DATABASE_URL` con la conexión de migraciones a ese servicio: Alembic la usa en lugar de `DATABASE_URL`, que pasará a ser `docmind_app` y no puede cambiar el esquema.

```bash
cd backend
MIGRATION_DATABASE_URL='<conexión del dueño>' alembic upgrade head
```

## 3. Chequeo previo (solo lectura)

Desde una máquina con acceso a la base, con las dos conexiones nuevas:

```bash
cd backend
DATABASE_URL='postgresql+psycopg://docmind_app:<clave>@<host>:<puerto>/<base>' \
DATABASE_SYSTEM_URL='postgresql+psycopg://docmind_system:<clave>@<host>:<puerto>/<base>' \
python -m app.rls_preflight
```

Debe imprimir `[OK]` en todas las líneas y salir con código 0:

| Chequeo | Qué comprueba |
|---|---|
| `app_role_is_subject_to_policies` | `docmind_app` no es superusuario, no tiene `BYPASSRLS` y no es dueño de tablas |
| `every_tenant_table_has_rls_and_a_policy` | Cada tabla con datos de clientes tiene RLS activado y su política |
| `lookup_functions_exist` | Existen las funciones `docmind_api_key_org`, `docmind_invitation_org` y `docmind_job_org` |
| `no_rows_visible_without_context` | Sin organización en contexto, `docmind_app` no ve ningún documento |
| `system_role_has_bypassrls_not_superuser` | `docmind_system` puede hacer tareas entre organizaciones sin ser superusuario |

Si algo falla, no sigas: el texto después de `FAIL` dice qué falta.

## 4. Cambiar las variables en Railway

En el entorno de staging, para los servicios `api`, `worker` y `scheduler` (no `web`):

| Variable | Valor nuevo |
|---|---|
| `DATABASE_URL` | conexión de `docmind_app` |
| `DATABASE_SYSTEM_URL` | conexión de `docmind_system` |
| `RLS_ENFORCED` | `true` |
| `MIGRATION_DATABASE_URL` | conexión del dueño (solo en el servicio que corre las migraciones) |

Railway vuelve a desplegar cada servicio al guardar.

## 5. Verificar

- `GET /ready` responde 200. Si responde 503 con `RLS_ROLE_UNSAFE`, la `DATABASE_URL` sigue apuntando a un rol que se salta las políticas.
- `python backend/scripts/staging_smoke.py --base-url <url de la api de staging> --ask` termina sin errores.
- Durante un día de uso normal, los logs de `api` y `worker` no muestran errores `row-level security`.

## Volver atrás

En los tres servicios: `DATABASE_URL` vuelve a la conexión del dueño, se borra `DATABASE_SYSTEM_URL` y `RLS_ENFORCED=false`. No hay datos que migrar; las políticas pueden quedarse en la base porque no afectan al dueño de las tablas.
