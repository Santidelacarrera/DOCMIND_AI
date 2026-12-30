# Integración Comercial de Billing y Pasarelas de Pago (Chile y Global)

> **Estado:** Arquitectura de adaptadores (con llamadas HTTP reales vía `httpx` para Stripe, Mercado Pago y Transbank cuando `BILLING_LIVE_ENABLED=true`, más modo Sandbox determinista por defecto), máquina de estados normalizada, idempotencia, conciliación, morosidad (dunning) y webhooks firmados **COMPLETADOS Y PROBADOS CON `MockTransport` Y EN SANDBOX**. La activación de cobros reales (`BILLING_LIVE_ENABLED=true`) contra cuentas comerciales está **BLOQUEADA POR CREDENCIALES COMERCIALES** del propietario. Los avisos reales de **Mercado Pago** ya se leen y se traducen, probados solo contra una API simulada: falta la prueba con cuentas de prueba (sección 5). Los eventos reales de Stripe y Transbank todavía se rechazan (ver «Formato de los eventos» en la sección 3).

---

## 1. Análisis comparativo para operación desde Chile

No todas las pasarelas ofrecen las mismas capacidades técnicas ni comerciales en Chile:

| Pasarela | Suscripciones nativas | Reembolsos API | Monedas soportadas | Ventajas en Chile | Limitaciones reales | Recomendación |
|---|---|---|---|---|---|---|
| **Stripe** (`stripe`) | Sí (`Subscription` + `Checkout`) | Sí | `USD`, `CLP` | Mejor máquina de estados SaaS B2B, dunning automático, webhooks firmados `Stripe-Signature`, cobro a tarjetas internacionales y chilenas Visa/Mastercard | **Chile no figura entre los países donde se puede abrir una cuenta** ([stripe.com/global](https://stripe.com/global), consultado el 30-12-2026 en una copia del 29-12). No procesa débito bancario Redcompra local sin tarjeta internacional habilitada | No sirve para una empresa constituida solo en Chile. Opción a futuro si hay una empresa en un país admitido |
| **Mercado Pago** (`mercadopago`) | Sí (`Preapproval`) | Sí | `CLP`, `USD` | Alta penetración en Chile/LATAM, cobro recurrente en CLP, billetera local y tarjetas nacionales | Sin prorrateo ni cancelación al final del período (DOCMIND la resuelve por su cuenta). La persona tiene que pagar con una cuenta de Mercado Pago del mismo correo con que contrata | **Recomendada como primera pasarela en Chile**. Es la única con sus avisos ya traducidos |
| **Transbank Webpay Plus / Oneclick Mall** (`transbank`) | **No** (requiere inscripción `Oneclick Mall` + cobros iniciados por el comercio) | Sí (`nullify` / reversa con ventana horaria) | `CLP`, `UF` | Estándar bancario nacional en Chile (Redcompra débito + crédito en cuotas) | Webpay Plus es transaccional; las suscripciones recurrentes exigen contrato comercial **Oneclick Mall** con Transbank y motor propio de cargos periódicos | **Recomendada para contratos Enterprise / Corporativos en Chile** que exigen Redcompra o facturación en UF |
| **Sandbox determinista** (`sandbox`) | Sí | Sí | `USD`, `CLP`, `UF` | Sin llamadas de red externas; paridad completa de estados y firmas HMAC para CI/E2E y previsualización | No ejecuta cobros reales | **Activa por defecto en `development` y `test`** |

---

## 2. Arquitectura desacoplada implementada

El módulo [`backend/app/billing_providers.py`](../backend/app/billing_providers.py) define el protocolo `PaymentProviderAdapter` y cuatro adaptadores (`SandboxPaymentAdapter`, `StripeAdapter`, `MercadoPagoAdapter`, `TransbankAdapter`), consumidos por [`backend/app/routers/billing.py`](../backend/app/routers/billing.py) y [`backend/app/plans.py`](../backend/app/plans.py).

### Máquina de estados normalizada (`OrganizationSubscription.status`)

Todos los estados externos de cada pasarela se normalizan a los 7 estados canónicos internos:

- `trialing`: periodo de prueba activo.
- `active`: suscripción al día; aplica todos los límites del plan contratado.
- `past_due`: 1 o 2 intentos de cobro fallidos; mantiene servicio mientras alerta al administrador (`failed_payment_count` 1..2).
- `unpaid`: 3 o más cobros fallidos consecutivos (morosidad); degrada automáticamente los límites efectivos al plan `FREE` hasta regularizar pago.
- `canceled`: suscripción cancelada; aplica límites `FREE`.
- `incomplete`: checkout iniciado pendiente de confirmación por webhook.
- `expired`: sesión o periodo expirado sin pago; aplica límites `FREE`.

### Tablas con Row-Level Security (migración `0012_saas_plans_intelligence`)

1. `organization_subscriptions`: estado normalizado, ciclo (`monthly`/`annual`), `payment_provider`, `external_customer_id`, `external_subscription_id`, `failed_payment_count`, `cancel_at_period_end`, `trial_ends_at`, `custom_limits`.
2. `billing_transactions`: historial de transacciones (`checkout`, `renewal`, `plan_change`, `refund`, `payment_succeeded`, `payment_failed`, `manual_sale`) con restricción única `(organization_id, idempotency_key)`.
3. `billing_webhook_events`: registro inmutable de eventos recibidos con restricción única `(provider, event_id)` para deduplicación estricta.

---

## 3. Endpoints comerciales y de webhooks

| Método y Ruta | Permiso | Función |
|---|---|---|
| `GET /api/v1/plans` | Público | Catálogo de planes configurables (`FREE`, `STARTER`, `PROFESSIONAL`, `BUSINESS`, `ENTERPRISE`) |
| `GET /api/v1/billing/providers` | `usage:read` / miembro | Catálogo de pasarelas y monedas; `self_service_plan_changes` y `online_payments_enabled` dicen qué puede ofrecer la pantalla |
| `GET /api/v1/billing/subscription` | `Role.admin` | Estado detallado de la suscripción de la organización |
| `PATCH /api/v1/billing/subscription` | `Role.owner` | Umbral de alerta. El plan y el ciclo, solo en `development`/`test`; fuera de ahí `403 PLAN_CHANGE_NOT_SELF_SERVICE` |
| `POST /api/v1/billing/checkout-preview` | `Role.owner` | Simulación de importe y límites antes de iniciar checkout |
| `POST /api/v1/billing/checkout` | `Role.owner` | Creación idempotente de cliente + sesión de checkout en la pasarela configurada (ver «Checkout») |
| `POST /api/v1/billing/subscription/cancel` | `Role.owner` | Cancelación inmediata o al final del periodo (`cancel_at_period_end`) |
| `POST /api/v1/billing/refund` | `Role.owner` | Reembolso de una transacción `succeeded`, solo en `development`/`test`; fuera de ahí `403 REFUND_REQUIRES_OPERATOR` (se hace en el panel de la pasarela) |
| `GET /api/v1/billing/transactions` | `Role.admin` | Historial de transacciones y eventos de webhook del tenant |
| `POST /api/v1/billing/reconcile` | `Role.owner` | Conciliación entre `OrganizationSubscription` y `Organization.plan` |
| `POST /api/v1/billing/webhooks/{provider}` | Firma HMAC | Recepción autenticada de eventos (`payment.succeeded`, `payment.failed`, `subscription.created`, `subscription.renewed`, `subscription.canceled`, `subscription.plan_changed`, `payment.refunded`, `payment_method.updated`) |

### Quién puede cambiar un plan

Fuera de `development` y `test`, un plan cambia de dos maneras: con un pago confirmado por webhook firmado, o cuando lo activa el operador tras una venta directa (`backend/scripts/set_plan.py`, guía en [VENTA_MANUAL.md](VENTA_MANUAL.md)). Una venta directa queda con `payment_provider = "manual"`: se cancela sin llamar a ninguna pasarela, no se reembolsa desde la API y solo un pago confirmado la reemplaza (los demás eventos de una pasarela anterior se registran sin tocar la suscripción).

### Checkout

- Fuera de `development` y `test` exige `BILLING_LIVE_ENABLED=true` (`409 ONLINE_PAYMENTS_DISABLED`) y solo acepta `BILLING_PROVIDER` (`422 PAYMENT_PROVIDER_NOT_AVAILABLE`).
- Un plan sin precio o con precio 0 (`ENTERPRISE`, `FREE`) no tiene checkout: `422 PLAN_NOT_PURCHASABLE_ONLINE`.
- **Idempotencia.** Con `idempotency_key` propia, la misma clave devuelve siempre la misma sesión. Sin ella, repetir la solicitud (mismo plan, ciclo, pasarela, moneda y precio) devuelve la sesión abierta durante 5 minutos: cubre el doble clic, la recarga y el reintento de red. Después, o tras un pago o una cancelación, se abre una sesión nueva con otra clave, porque las de la pasarela caducan.
- Un intento fallido nunca se devuelve como respuesta: se intenta de nuevo. Con clave propia se completa la misma fila, ya que `(organization_id, idempotency_key)` es única.

### Fin del período

`current_period_end` se cuenta desde el pago: un mes o un año, según el ciclo. Una cancelación al final del período (`cancel_at_period_end`) se aplica sola al llegar esa fecha: la suscripción se lee como `canceled` con los límites de `FREE`, sin tarea programada. Un período terminado sin cancelación no corta a nadie; `set_plan.py --list-due` los lista.

### Seguridad de Webhooks

1. **Verificación criptográfica HMAC-SHA256**: cabecera `X-Billing-Signature`, `Stripe-Signature` o `X-Signature` en formato `t=<unix_ts>,v1=<hex_hmac>`. Con cobros reales, Mercado Pago usa su propio esquema (ver «Mercado Pago: qué hace DOCMIND con cada aviso»).
   El formato propio de DOCMIND solo se acepta en `development` y `test`: fuera de ahí todas las rutas lo rechazan con `400 WEBHOOK_FORMAT_NOT_ACCEPTED`. El plan de una venta directa lo activa `set_plan.py`, que no usa estas rutas.
2. **Protección contra Replay**: rechaza con `400 WEBHOOK_TIMESTAMP_OUT_OF_RANGE` cualquier evento fuera de la ventana `BILLING_WEBHOOK_TOLERANCE_SECONDS` (300 s por defecto).
3. **Idempotencia**: si `(provider, event_id)` ya existe en `billing_webhook_events`, devuelve `200 {"received": true, "duplicate": true}` sin volver a aplicar efectos.
4. **El frontend nunca confirma pagos**: la redirección del navegador tras el checkout es meramente informativa; solo el webhook firmado activa o renueva la suscripción en producción.

### Formato de los eventos: qué falta traducir (antes de `BILLING_LIVE_ENABLED=true`)

`POST /api/v1/billing/webhooks/{provider}` lee el formato propio de DOCMIND: `event_id`, `event_type` (uno de los ocho de arriba), `organization_id` y `data.amount_cents`, firmado con `BILLING_WEBHOOK_SECRET` sobre `<ts>.<cuerpo>`. Ninguna pasarela manda ese formato. **Mercado Pago ya tiene traducción** y, con cobros reales encendidos, su ruta acepta solo avisos de Mercado Pago. Un evento real de Stripe se rechaza (`400 UNSUPPORTED_WEBHOOK_EVENT` en desarrollo, `400 WEBHOOK_FORMAT_NOT_ACCEPTED` fuera): falla cerrado, pero con cobros reales ninguna suscripción de esa pasarela se activaría.

| Pasarela | Qué manda | Qué hay que hacer |
|---|---|---|
| Stripe | Tipos propios (`invoice.paid`, `customer.subscription.updated`…) con el monto dentro de `data.object` (`amount_paid`, `amount`) en la unidad menor de la moneda. CLP no tiene decimales en Stripe: `15000` son 15.000 pesos. La firma `Stripe-Signature` sí sigue el esquema `t=…,v1=…` sobre `<t>.<cuerpo>`, con el secreto `whsec_…` del endpoint | Mapear cada tipo a un evento de DOCMIND, tomar el monto de `data.object`, y la organización de la `metadata` que se puso al crear el checkout o la suscripción |
| Mercado Pago | Solo el tema y el `data.id`, sin monto. La firma cubre el `data.id`, `x-request-id` y `ts`, no el cuerpo | **Hecho** (`MercadoPagoAdapter.read_notice` y `app/billing_notices.py`). Falta probarlo con cuentas de prueba (sección 5) |
| Transbank (Webpay Plus) | No manda webhooks. El pago se confirma cuando el backend hace el *commit* de la transacción con el `token_ws` que llega a la URL de retorno; un POST sin `token_ws` (tiempo agotado o cancelación) es un pago fallido | Un endpoint de retorno que haga el *commit* y registre el resultado como evento de DOCMIND, con la misma deduplicación |

En DOCMIND, `amount_cents` es siempre la unidad menor de la moneda: centavos en USD y pesos en CLP (el adaptador de Mercado Pago ya envía CLP sin dividir). La traducción tiene que respetar eso. El test `test_a_real_provider_event_is_refused_until_it_is_translated` fija el rechazo de lo que falta traducir.

### Mercado Pago: qué hace DOCMIND con cada aviso

Solo con `BILLING_LIVE_ENABLED=true`, `MERCADOPAGO_ACCESS_TOKEN` y `MERCADOPAGO_WEBHOOK_SECRET`. Si falta algo, no se procesa nada y se responde un error.

1. **Firma.** HMAC-SHA256 en hexadecimal de `id:<data.id>;request-id:<x-request-id>;ts:<ts>;` con la clave secreta de la aplicación. El `data.id` es el de la URL, en minúsculas, y una parte ausente se omite. La documentación dice que `ts` va en milisegundos, pero varios de sus ejemplos vienen en segundos: se aceptan los dos.
2. **Lectura por API.** El cuerpo no está firmado y no decide nada. Con el id firmado se pide el recurso a `api.mercadopago.com`; de ahí salen organización, monto, moneda y estado.
3. **Contraste.** Organización, plan, ciclo, moneda y monto tienen que calzar con el checkout que registró DOCMIND. Si no calzan, no se activa nada y el aviso queda para revisión.

| Aviso | Qué se consulta | Efecto |
|---|---|---|
| `subscription_authorized_payment`, pago `approved` | `GET /authorized_payments/{id}` y `GET /preapproval/{id}` | El primero activa el plan; los siguientes renuevan. El período se cuenta desde la fecha del cobro |
| `subscription_authorized_payment`, pago `rejected` | Lo mismo | Pago fallido: `past_due` y, al tercero seguido, `unpaid` con los límites de `FREE`. Cada intento cuenta una vez |
| `subscription_preapproval`, `authorized` | `GET /preapproval/{id}` | Ninguno: solo dice que hay un medio de pago válido, todavía sin cobro. Activar aquí sería dar servicio sin haber cobrado |
| `subscription_preapproval`, `cancelled` o `paused` | `GET /preapproval/{id}` | No habrá más cobros: el plan dura hasta el fin del período pagado (`cancel_at_period_end`). Si no queda período pagado, termina de inmediato |
| `payment`, `refunded`, `charged_back` o devolución parcial | `GET /v1/payments/{id}` | Se registra el movimiento. Por sí solo no cambia el plan; si además hay cancelación, una devolución total termina el servicio |
| `payment` aprobado o rechazado, y cualquier otro tema | — | `200` sin efecto: el cobro se lee desde `subscription_authorized_payment`, que es lo que une un pago con su suscripción |

- **Repetidos y desordenados.** La clave es el recurso y su estado (`payment:<id>:approved`), no el id del aviso. Un cobro más antiguo no retrocede el período, un rechazo atrasado no afecta un cobro ya pagado y los avisos de una suscripción reemplazada o abandonada no tocan la vigente.
- **API caída.** Responde `503` (o `502` si Mercado Pago rechaza la consulta) sin guardar nada, y Mercado Pago vuelve a avisar: cada 15 minutos y, desde el tercer intento, más espaciado.
- **Cancelar desde DOCMIND** cancela la suscripción en Mercado Pago en el acto, porque allá no existe la cancelación al final del período. Es irreversible: para volver hay que contratar de nuevo. Si Mercado Pago no responde, la cancelación falla y se puede repetir.
- **Avisos para revisión.** Quedan en `billing_webhook_events` con `status = 'review'` y el motivo en `error_message`, y en el registro de la API. Se vuelven a evaluar si Mercado Pago los repite:

```sql
SELECT created_at, organization_id, event_id, error_message
FROM billing_webhook_events WHERE status = 'review' ORDER BY created_at DESC;
```

| Motivo | Qué pasó |
|---|---|
| `CHECKOUT_NOT_FOUND`, `PLAN_MISMATCH`, `BILLING_CYCLE_MISMATCH`, `CURRENCY_MISMATCH`, `AMOUNT_MISMATCH`, `ORGANIZATION_MISMATCH`, `AMOUNT_UNREADABLE` | El cobro no es lo que se contrató. También ocurre si se cambia el monto o la descripción de la suscripción en el panel |
| `REPLACED_SUBSCRIPTION_CHARGED` | Se cobró una suscripción que ya fue reemplazada por otra: hay que cancelarla en el panel y ver la devolución |
| `PAID_AFTER_CANCELLATION` | Se cobró una suscripción cancelada de inmediato: el servicio no vuelve; hay que ver la devolución |
| `REFUND_MISMATCH` | La devolución no calza con el pago registrado |

---

## 4. Variables de entorno para activar producción

```env
BILLING_PROVIDER=mercadopago             # sandbox | stripe | mercadopago | transbank
BILLING_LIVE_ENABLED=false               # Cambiar a true SOLO con credenciales reales en producción
BILLING_WEBHOOK_SECRET=<secreto-hmac>    # Firma el formato propio de DOCMIND. Obligatorio con cobros reales, salvo en Mercado Pago
BILLING_WEBHOOK_TOLERANCE_SECONDS=300    # Entre 30 y 3600. Mercado Pago: ver la sección 5
STRIPE_SECRET_KEY=<sk_live_...>          # Obligatorio si BILLING_PROVIDER=stripe
MERCADOPAGO_ACCESS_TOKEN=<APP_USR-...>   # Obligatorio si BILLING_PROVIDER=mercadopago
MERCADOPAGO_WEBHOOK_SECRET=<clave>       # Obligatorio si BILLING_PROVIDER=mercadopago: la clave secreta de Webhooks. Distinta de BILLING_WEBHOOK_SECRET
TRANSBANK_API_KEY=<tbk-api-key>          # Obligatorio si BILLING_PROVIDER=transbank
TRANSBANK_COMMERCE_CODE=<codigo-comercio> # Código de comercio Transbank (producción)
PLANS_CONFIG_JSON=                       # JSON opcional para sobrescribir precios/límites sin redesplegar
PLAN_FEATURES_ENFORCED=false             # true: cada organización usa solo las funciones de su plan (VENTA_MANUAL.md)
```

---

## 5. Probar Mercado Pago con cuentas de prueba

Todo esto va en una instalación de staging con su propia base de datos. Las cuentas de prueba pagan con dinero ficticio, aunque la variable se llame `BILLING_LIVE_ENABLED`. Producción sigue con `BILLING_LIVE_ENABLED=false` hasta terminar la lista.

### Qué crea la persona dueña en Mercado Pago

1. En **Tus integraciones > Cuentas de prueba**, crear dos cuentas de **Chile**: una vendedora y una compradora. Si son de países distintos o se mezcla una cuenta real, la API responde `400`.
2. Iniciar sesión con la cuenta **vendedora de prueba** y crear ahí una aplicación. Copiar el Access Token desde **Credenciales > Credenciales de producción**: Suscripciones no emite credenciales de prueba, así que se usan las de producción *de la cuenta de prueba*, nunca las de la cuenta real.
3. En esa aplicación, **Webhooks > Configurar notificaciones**: URL `https://<api-de-staging>/api/v1/billing/webhooks/mercadopago`, eventos **Pagos** y **Planes y suscripciones**. Guardar y copiar la **clave secreta**.

### Variables en staging

```env
BILLING_PROVIDER=mercadopago
BILLING_LIVE_ENABLED=true
MERCADOPAGO_ACCESS_TOKEN=<Access Token de la cuenta vendedora de prueba>
MERCADOPAGO_WEBHOOK_SECRET=<clave secreta de Webhooks de esa aplicación>
BILLING_WEBHOOK_TOLERANCE_SECONDS=3600
```

La documentación no dice si un reintento trae un `ts` nuevo. Con 300 segundos y el `ts` original, todo reintento se rechazaría y se perdería el aviso de un pago; con 3600 alcanzan los tres primeros. Una firma repetida dentro de esa hora no aplica nada dos veces, porque el estado siempre se lee de la API.

### Pasos y resultado esperado

| # | Qué hacer | Resultado esperado |
|---|---|---|
| 1 | En el panel, **Simular notificación** del evento `payment` con un id inventado | `502 PAYMENT_PROVIDER_REJECTED`: la firma pasó y ese pago no existe. Un `400 SIGNATURE_MISMATCH` significa que la clave no es la de esa aplicación o que un proxy cambia `x-request-id` |
| 2 | Crear en DOCMIND una organización cuya dueña use el **correo de la cuenta compradora de prueba** y contratar `STARTER` mensual en CLP | Se abre la página de Mercado Pago con el monto en pesos. El plan sigue en `FREE` |
| 3 | Pagar como la cuenta compradora, con una tarjeta de prueba y titular `APRO` | Primero la suscripción queda `authorized` y nada cambia. Cuando el primer cobro se aprueba, el plan pasa a `STARTER` y el historial muestra `subscription_created` con el monto exacto |
| 4 | Revisar el cobro pequeño de validación de la tarjeta y su devolución | Sin efecto en el plan ni en el historial |
| 5 | Repetir los pasos 2 y 3 con otra organización y una tarjeta de prueba que rechace | La organización sigue en `FREE` |
| 6 | Detener la API, provocar un aviso y volver a encenderla | El aviso llega de nuevo y se aplica. Anotar si el `ts` del reintento es nuevo: si lo es, se puede bajar la tolerancia a 300 |
| 7 | Cancelar al final del período desde DOCMIND | En el panel la suscripción aparece cancelada. DOCMIND mantiene `STARTER` con `cancel_at_period_end` |
| 8 | Cancelar otra suscripción desde el panel | El mismo resultado, por aviso |
| 9 | Devolver un pago desde el panel, primero una parte y después el resto | Dos movimientos `payment_refunded` que suman el total. Confirma que el pago trae `external_reference`; si no lo trae, la devolución no se registra y en el registro de la API queda `has no organization reference` |
| 10 | Dejar correr un segundo cobro mensual | `subscription_renewed` y un mes más de período |
| 11 | Ejecutar la consulta de avisos en revisión | Sin filas, salvo las que se hayan provocado |

### Pendiente antes de encender cobros reales

- **Cambio de plan.** Contratar otro plan crea una suscripción nueva y **no cancela la anterior**, que sigue cobrando. El segundo cobro queda en revisión, pero la persona ya pagó dos veces. Hay que cancelar la anterior en el panel o resolverlo en el código.
- **Correo del pagador.** Mercado Pago rechaza el pago si la cuenta que paga no es la del correo de quien contrata. Hay que avisarlo en la pantalla o pedir ese correo.
- **Moneda.** El checkout de Mercado Pago para Chile tiene que ofrecer solo CLP; hoy también acepta `USD`.
- **Precio en CLP.** Se calcula a 950 pesos por dólar, fijo en el código. Definir precios en pesos e IVA.
- **Avisos perdidos.** Si un aviso nunca llega, nada consulta a Mercado Pago por su cuenta, y un período terminado sin cancelación no corta el servicio. Conviene comparar cada mes los pagos del panel con el historial.
- **Pago en disputa.** Un contracargo se registra como devolución. Si después se resuelve a favor, no se revierte solo.

### Fuentes (consultadas el 30-12-2026)

- [Webhooks](https://www.mercadopago.com.ar/developers/es/docs/your-integrations/notifications/webhooks): plazo de respuesta, reintentos, temas y panel.
- [Validación de la firma](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-orders/notifications.md): texto firmado, minúsculas, partes ausentes y `ts` en milisegundos.
- [Notificaciones de suscripciones](https://www.mercadopago.com.ar/developers/es/docs/subscriptions/subscription-notifications) y [gestión de suscripciones](https://www.mercadopago.com.ar/developers/es/docs/subscriptions/subscription-management).
- Referencia de la API: [crear](https://www.mercadopago.com.ar/developers/es/reference/online-payments/subscriptions/create-preapproval/post) y [consultar](https://www.mercadopago.com.mx/developers/en/reference/online-payments/subscriptions/get-preapproval/get.md) una suscripción, [cobro](https://www.mercadopago.com.ar/developers/en/reference/online-payments/subscriptions/get-authorized-payment/get.md) y [pago](https://www.mercadopago.com.ar/developers/es/reference/online-payments/subscriptions/get-payment/get).
- [Prueba de suscripciones con cuentas de prueba](https://www.mercadopago.com.mx/developers/es/docs/subscriptions/integration-test/payment-approval).

Las páginas de `mercadopago.cl` no se pudieron abrir en esa fecha: se usaron las de Argentina, Brasil y México, que describen la misma API.
