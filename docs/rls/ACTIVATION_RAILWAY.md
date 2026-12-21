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

Las migraciones siempre corren con la conexión del dueño, que se salta todas las políticas. Por eso **esa conexión no debe quedar en `api`, `worker` ni `scheduler`**, que atienden tráfico. Dos formas de correrlas:

- **Desde tu máquina** (recomendado para staging), con la conexión del dueño solo en esa terminal.
- **Con un servicio aparte en Railway** (por ejemplo `migrate`): misma imagen del backend, comando de inicio `alembic upgrade head`, y solo ahí la variable `MIGRATION_DATABASE_URL`. Se ejecuta en cada release y termina; ningún servicio con tráfico la tiene.

Si hoy el servicio `api` corre `alembic upgrade head` al arrancar o como paso previo al despliegue, mueve ese paso al servicio `migrate` antes de seguir: con RLS, `api` conecta como `docmind_app` y no puede cambiar el esquema.

Alembic prefiere `MIGRATION_DATABASE_URL` a `DATABASE_URL`. Pásala solo como variable de entorno de esa terminal o de ese servicio: no la escribas en `backend/.env`, donde quedaría junto a la configuración de la aplicación. Para no dejar la contraseña en el historial de la terminal:

```bash
cd backend
read -rs -p "Conexión del dueño: " MIGRATION_DATABASE_URL && export MIGRATION_DATABASE_URL && echo
alembic upgrade head
unset MIGRATION_DATABASE_URL
```

**Si la migración falla a mitad:** Alembic corre las migraciones pendientes en una sola transacción y PostgreSQL deshace los cambios de esquema si algo falla, con una excepción: la migración `0012` agrega valores al tipo `plan` con `ALTER TYPE ... ADD VALUE`, que PostgreSQL no permite dentro de una transacción, así que esa parte se confirma aparte y lo anterior a ella queda aplicado. Si la base viene de antes de la `0012`, una falla posterior puede dejarla a mitad de camino. En los demás casos lo normal es que la base quede como estaba; vuelve a correr `alembic upgrade head` una vez corregida la causa. Si la base quedó inconsistente, restaura la copia del inicio: en Railway, PostgreSQL → Backups → Restore sobre la copia que tomaste; si usaste `pg_dump -Fc`, `pg_restore --clean --if-exists --no-owner -d "<conexión del dueño>" copia.dump`. Después repite este paso.

## 3. Chequeo previo (solo lectura)

Desde una máquina con acceso a la base, con las dos conexiones nuevas. Las contraseñas se leen sin que queden en la pantalla ni en el historial:

```bash
cd backend
read -rs -p "Conexión de docmind_app: " DATABASE_URL && export DATABASE_URL && echo
read -rs -p "Conexión de docmind_system: " DATABASE_SYSTEM_URL && export DATABASE_SYSTEM_URL && echo
python -m app.rls_preflight
unset DATABASE_URL DATABASE_SYSTEM_URL
```

Cada conexión tiene la forma `postgresql+psycopg://<rol>:<clave>@<host>:<puerto>/<base>`. El chequeo no imprime las conexiones.

Debe imprimir `[OK]` (o `[WARN]`) en todas las líneas y salir con código 0. `[WARN]` en `no_rows_visible_without_context` significa que las tablas están vacías y el chequeo no pudo probar nada: carga un documento de prueba y vuelve a correrlo.

| Chequeo | Qué comprueba |
|---|---|
| `app_role_is_subject_to_policies` | `docmind_app` no es superusuario, no tiene `BYPASSRLS` y no es dueño de tablas |
| `every_tenant_table_has_rls_and_a_policy` | Cada tabla con datos de clientes tiene RLS activado y su política |
| `every_policy_filters_by_the_organization` | Cada política compara una columna con la organización o el usuario del contexto (o pasa por la fila padre) y ninguna tiene una rama `OR true` / `OR 1 = 1`. Es una revisión del texto de la política, no una prueba: ver el párrafo de abajo |
| `no_table_forces_rls` | Ninguna tabla usa `FORCE ROW LEVEL SECURITY` (ver abajo) |
| `lookup_functions_exist` | Existen las funciones `docmind_api_key_org`, `docmind_invitation_org` y `docmind_job_org` |
| `no_rows_visible_without_context` | Sin organización en contexto, `docmind_app` no ve ninguna fila de ninguna tabla protegida, mientras `docmind_system` sí ve datos |
| `system_role_has_bypassrls_not_superuser` | `docmind_system` puede hacer tareas entre organizaciones sin ser superusuario |

Si algo falla, no sigas: el texto después de `FAIL` dice qué falta.

**Revisa las políticas a mano también.** El chequeo de políticas lee el texto que guarda PostgreSQL y no reconoce todas las formas de dejar una tabla abierta: una rama como `OR organization_id IS NOT NULL` u `OR 2 = 2` pasaría. Antes de activar, mira la salida de esta consulta (solo lectura) y confirma que cada fila compara `organization_id`, `user_id`, `actor_id` o `id` con `current_setting('app.org_id' …)` o `current_setting('app.user_id' …)`, o que pasa por su tabla padre con `EXISTS (SELECT 1 FROM <padre> p WHERE p.id = …)`, sin ninguna otra rama `OR`. Solo dos políticas tienen una rama `OR` a propósito: `organizations` en `USING` (las organizaciones de las que el usuario es miembro) y `audit_logs` en `WITH CHECK` (eventos sin organización del propio usuario); ambas comparan con `app.user_id`:

```sql
SELECT tablename, policyname, qual, with_check FROM pg_policies WHERE schemaname = 'public' ORDER BY tablename;
```

## 4. Cambiar las variables en Railway

En el entorno de staging, para los servicios `api`, `worker` y `scheduler` (no `web`):

| Variable | Valor nuevo |
|---|---|
| `DATABASE_URL` | conexión de `docmind_app` |
| `DATABASE_SYSTEM_URL` | conexión de `docmind_system` |
| `RLS_ENFORCED` | `true` |

`MIGRATION_DATABASE_URL` no va en ninguno de estos tres servicios (paso 2). Railway vuelve a desplegar cada servicio al guardar.

### Por qué no `FORCE ROW LEVEL SECURITY`

Con `FORCE`, las políticas también se aplicarían al dueño de las tablas. Las funciones de búsqueda (`docmind_api_key_org`, `docmind_invitation_org`, `docmind_job_org`) son `SECURITY DEFINER` del dueño y se usan justo antes de conocer la organización: con `FORCE` devolverían vacío y fallarían la autenticación con clave API, las invitaciones y el reclamo de trabajos (ADR-004). La aplicación ya conecta como `docmind_app`, al que sí se le aplican todas las políticas, y el dueño queda solo para migraciones fuera del tráfico. Ninguna migración usa `FORCE`, y el chequeo previo falla si alguna tabla lo tiene.

## 5. Verificar

- `GET /ready` responde 200. Si responde 503 con `RLS_ROLE_UNSAFE`, la `DATABASE_URL` sigue apuntando a un rol que se salta las políticas.
- `python backend/scripts/staging_smoke.py --base-url <url de la api de staging> --ask` termina sin errores.
- Durante un día de uso normal, los logs de `api` y `worker` no muestran errores `row-level security`.

## Volver atrás

En los tres servicios: `DATABASE_URL` vuelve a la conexión del dueño, se borra `DATABASE_SYSTEM_URL` y `RLS_ENFORCED=false`. No hay datos que migrar; las políticas pueden quedarse en la base porque no afectan al dueño de las tablas.
