# Vender por transferencia, paso a paso

Guía para quien opera DocuMind. Sirve mientras no haya cobros en línea ([BILLING_INTEGRATION.md](BILLING_INTEGRATION.md)) y también después, para clientes que pagan con transferencia u orden de compra.

Fuera de `development` y `test` ninguna organización cambia de plan desde la aplicación sin un pago. El plan lo activas tú con `backend/scripts/set_plan.py`. El script corre donde corre la API (en el contenedor, desde `/app`) y lee todas las organizaciones, así que lo usa solo quien opera el servicio:

```bash
docker compose exec api python scripts/set_plan.py --help
```

Sin `--yes` el script solo muestra lo que haría. Revisa la organización, el plan y la fecha antes de repetirlo con `--yes`.

## 1. Acordar y cobrar

1. El cliente se registra y crea su organización. Pídele el correo de la persona dueña de la cuenta.
2. Acuerda por escrito el plan, el ciclo (mensual o anual), el precio y la moneda. Los precios de `GET /api/v1/plans` son de referencia.
3. Envía los datos de transferencia y espera a ver el abono en tu cuenta. Un comprobante no es un abono.

## 2. Emitir la factura, fuera de DocuMind

DocuMind no emite documentos tributarios. Emite la factura electrónica en el SII o en tu sistema de facturación. El script registra el pago como referencia interna y nada más.

## 3. Activar el plan

```bash
python scripts/set_plan.py --owner-email duena@example.com --plan PROFESSIONAL --cycle monthly \
  --until 2027-01-31 --reference TRF-000123 --amount 141550 --currency CLP
```

- `--until` es el último día pagado, completo hasta las 23:59 de Chile. Sin esa opción se cuenta un mes (o un año) desde hoy.
- `--reference` identifica la venta: el número de la transferencia o de la factura. Repetir el mismo comando no registra la venta dos veces ni cambia el plan, y la misma referencia con otros datos se rechaza.
- `--amount` va sin separador de miles: `141550` en CLP; `149.50` en USD o UF.
- Si la persona es dueña de más de una organización, el script las muestra y no escribe nada. Repite con `--organization-id`.
- Para corregir el plan o la fecha de una venta ya registrada, repite el comando sin `--reference` ni `--amount`, y siempre con `--until`. Sin `--until`, repetir el mismo plan cuenta como renovación: corregir solo el ciclo sumaría un período más al actual.

Para ENTERPRISE, agrega los límites pactados. Lo que no indiques queda con el valor del plan, y `null` significa sin límite:

```bash
python scripts/set_plan.py --organization-id <ORG_ID> --plan ENTERPRISE --cycle annual \
  --reference OC-4500 --amount 6000000 --custom-limits '{"max_users": 250, "max_documents": 100000}'
```

El cambio queda en la auditoría de la organización como `billing.plan.set_by_operator`, y la venta en su historial de transacciones. El cliente lo ve en Facturación.

## 4. Renovar

```bash
python scripts/set_plan.py --list-due        # terminan en 30 días o ya terminaron
python scripts/set_plan.py --list-due 7
```

El listado trae el nombre y el id de la organización, sin correos de personas, la fecha de término y si el cliente pidió cancelar (`customer_canceled`). DocuMind no corta a nadie al terminar el período: tú decides si esperas el pago o das de baja.

Con el pago recibido, repite el paso 3 con la referencia nueva. Si el plan es el mismo y todavía no termina, el período nuevo se cuenta desde el término del actual, sin perder días. Si ya terminó, se cuenta desde hoy; usa `--until` para fijar otra fecha. En ENTERPRISE los límites pactados se mantienen si no los indicas de nuevo.

## 5. Dar de baja

- **La pide el cliente:** en Facturación, «Cancelar al terminar el período» (`POST /api/v1/billing/subscription/cancel`). Conserva el plan hasta el último día pagado y después quedan los límites de Free, sin que tengas que hacer nada.
- **La haces tú, de inmediato:** `python scripts/set_plan.py --organization-id <ORG_ID> --plan FREE --yes`.

La baja no borra documentos. Con más documentos que los que permite Free, la organización los sigue viendo, pero no puede subir otros. Para un reembolso, devuelve el dinero por transferencia y emite la nota de crédito en tu sistema de facturación: DocuMind no registra ni ejecuta ese movimiento.
