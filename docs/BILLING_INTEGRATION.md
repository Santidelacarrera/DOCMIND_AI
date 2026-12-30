# Integración Comercial de Billing y Pasarelas de Pago (Chile y Global)

> **Estado:** Arquitectura de adaptadores (con llamadas HTTP reales vía `httpx` para Stripe, Mercado Pago y Transbank cuando `BILLING_LIVE_ENABLED=true`, más modo Sandbox determinista por defecto), máquina de estados normalizada, idempotencia, conciliación, morosidad (dunning) y webhooks firmados **COMPLETADOS Y PROBADOS CON `MockTransport` Y EN SANDBOX**. La activación de cobros reales (`BILLING_LIVE_ENABLED=true`) contra cuentas comerciales está **BLOQUEADA POR CREDENCIALES COMERCIALES** del propietario. Además falta traducir el formato de los eventos de cada pasarela al de DOCMIND (ver «Formato de los eventos» en la sección 3): hoy un evento real se rechaza.

---

## 1. Análisis comparativo para operación desde Chile

No todas las pasarelas ofrecen las mismas capacidades técnicas ni comerciales en Chile:

| Pasarela | Suscripciones nativas | Reembolsos API | Monedas soportadas | Ventajas en Chile | Limitaciones reales | Recomendación |
|---|---|---|---|---|---|---|
| **Stripe** (`stripe`) | Sí (`Subscription` + `Checkout`) | Sí | `USD`, `CLP` | Mejor máquina de estados SaaS B2B, dunning automático, webhooks firmados `Stripe-Signature`, cobro a tarjetas internacionales y chilenas Visa/Mastercard | No procesa débito bancario Redcompra local sin tarjeta internacional habilitada | **Recomendada como pasarela primaria B2B** (clientes corporativos e internacionales en USD/CLP) |
| **Mercado Pago** (`mercadopago`) | Sí (`Preapproval`) | Sí | `CLP`, `USD` | Alta penetración en Chile/LATAM, cobro recurrente en CLP, billetera local y tarjetas nacionales | Conciliación de preapprovals tiene menor flexibilidad de prorrateo al cambiar de plan que Stripe | **Recomendada como pasarela secundaria local en CLP** para PYMEs chilenas |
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

1. **Verificación criptográfica HMAC-SHA256**: cabecera `X-Billing-Signature`, `Stripe-Signature` o `X-Signature` en formato `t=<unix_ts>,v1=<hex_hmac>`.
2. **Protección contra Replay**: rechaza con `400 WEBHOOK_TIMESTAMP_OUT_OF_RANGE` cualquier evento fuera de la ventana `BILLING_WEBHOOK_TOLERANCE_SECONDS` (300 s por defecto).
3. **Idempotencia**: si `(provider, event_id)` ya existe en `billing_webhook_events`, devuelve `200 {"received": true, "duplicate": true}` sin volver a aplicar efectos.
4. **El frontend nunca confirma pagos**: la redirección del navegador tras el checkout es meramente informativa; solo el webhook firmado activa o renueva la suscripción en producción.

### Formato de los eventos: falta traducir el de cada pasarela (antes de `BILLING_LIVE_ENABLED=true`)

`POST /api/v1/billing/webhooks/{provider}` solo lee el formato propio de DOCMIND: `event_id`, `event_type` (uno de los ocho de arriba), `organization_id` y `data.amount_cents`, firmado con `BILLING_WEBHOOK_SECRET` sobre `<ts>.<cuerpo>`. Ninguna pasarela manda ese formato, así que hoy un evento real se rechaza con `400 UNSUPPORTED_WEBHOOK_EVENT` aunque la firma sea válida. Falla cerrado (no se activa ni se cobra nada por error), pero también significa que con cobros reales ninguna suscripción se activaría. Falta una traducción por pasarela antes de `_parse_common_event`:

| Pasarela | Qué manda | Qué hay que hacer |
|---|---|---|
| Stripe | Tipos propios (`invoice.paid`, `customer.subscription.updated`…) con el monto dentro de `data.object` (`amount_paid`, `amount`) en la unidad menor de la moneda. CLP no tiene decimales en Stripe: `15000` son 15.000 pesos. La firma `Stripe-Signature` sí sigue el esquema `t=…,v1=…` sobre `<t>.<cuerpo>`, con el secreto `whsec_…` del endpoint | Mapear cada tipo a un evento de DOCMIND, tomar el monto de `data.object`, y la organización de la `metadata` que se puso al crear el checkout o la suscripción |
| Mercado Pago | Solo `type`, `action` y `data.id`, sin monto. La firma de `x-signature` no cubre el cuerpo: se calcula sobre el `data.id`, la cabecera `x-request-id` y `ts` | Verificar con ese esquema, pedir el pago a la API con `data.id` y convertir su monto (en Mercado Pago viene como número en la unidad mayor) a la unidad menor que guarda DOCMIND |
| Transbank (Webpay Plus) | No manda webhooks. El pago se confirma cuando el backend hace el *commit* de la transacción con el `token_ws` que llega a la URL de retorno; un POST sin `token_ws` (tiempo agotado o cancelación) es un pago fallido | Un endpoint de retorno que haga el *commit* y registre el resultado como evento de DOCMIND, con la misma deduplicación |

En DOCMIND, `amount_cents` es siempre la unidad menor de la moneda: centavos en USD y pesos en CLP (el adaptador de Mercado Pago ya envía CLP sin dividir). La traducción tiene que respetar eso. El test `test_a_real_provider_event_is_refused_until_it_is_translated` fija el comportamiento actual.

---

## 4. Variables de entorno para activar producción

```env
BILLING_PROVIDER=stripe                  # sandbox | stripe | mercadopago | transbank
BILLING_LIVE_ENABLED=false               # Cambiar a true SOLO con credenciales reales en producción
BILLING_WEBHOOK_SECRET=<secreto-hmac>    # Obligatorio cuando BILLING_LIVE_ENABLED=true
BILLING_WEBHOOK_TOLERANCE_SECONDS=300
STRIPE_SECRET_KEY=<sk_live_...>          # Obligatorio si BILLING_PROVIDER=stripe
MERCADOPAGO_ACCESS_TOKEN=<APP_USR-...>   # Obligatorio si BILLING_PROVIDER=mercadopago
TRANSBANK_API_KEY=<tbk-api-key>          # Obligatorio si BILLING_PROVIDER=transbank
TRANSBANK_COMMERCE_CODE=<codigo-comercio> # Código de comercio Transbank (producción)
PLANS_CONFIG_JSON=                       # JSON opcional para sobrescribir precios/límites sin redesplegar
PLAN_FEATURES_ENFORCED=false             # true: cada organización usa solo las funciones de su plan (VENTA_MANUAL.md)
```
