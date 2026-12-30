# Diseño de la web

La web parte de lo que ya está en el escritorio de quien la usa: una factura chilena, un lápiz azul y un destacador.

## Qué significa cada color

| En el papel | En la pantalla | Variable |
|---|---|---|
| Lo impreso | Lo que leyó DocuMind: montos, RUT, folios, fechas, nombres de archivo. Fuente Archivo (`.printed`, `.tabular`, campos de texto). | `--ink-*`, `--font-printed` |
| Lápiz azul | Lo que hace una persona: botones, enlaces, selección y el visto a mano (`PenTick`). Un dato que nadie revisó no lleva visto. | `--pen` |
| Destacador amarillo | «Mira esto»: datos sin confirmar, avisos, cuentas de pendientes. Nunca como adorno. | `--highlight`, `--highlight-soft` |
| Recuadro rojo | El nombre (`Brand`) y el recuadro del folio. Los errores usan `--danger`, que es otro rojo, con texto que los explica. | `--box` |
| Copias de colores | Bandas de la portada y tipo de documento (`PaperIcon`). El tipo siempre va escrito al lado. | `--copy-*` |

Verde (`--ok`) solo confirma que algo terminó bien.

## Formas

- La hoja blanca está sobre una mesa gris verdosa. El menú son pestañas de archivador: la actual se une a la hoja.
- El papel tiene esquinas rectas; lo que se aprieta las tiene redondeadas (`--radius-sm`).
- Una sección es parte de la hoja (`.panel`: una línea arriba y su título), no una tarjeta. `.card` es un bloque gris dentro de una sección; nunca uno dentro de otro.
- Las listas de trabajo son filas con una línea de separación. En el celular cada fila se apila; nada obliga a mover la pantalla hacia el lado.
- Movimiento: solo el trazo del lápiz cuando alguien marca algo. Respeta `prefers-reduced-motion`.

## Letras

- **Alegreya Sans** es la voz de la interfaz: títulos, etiquetas, botones y textos.
- **Archivo** es lo impreso.
- Las dos son SIL Open Font License 1.1, con su licencia en `frontend/app/fonts/`, y se sirven desde el mismo sitio (la política de contenido no cambia).

## Pocas letras

Lo que trae el documento se muestra entero. Lo que dice la interfaz, lo menos posible.

- Un título alcanza. Una bajada solo si sin ella la persona no sabe qué hacer, y en una línea.
- Lo que se puede ver no se explica: el amarillo, el visto y la página al lado ya lo dicen.
- Un estado normal no se escribe («Listo» en cada fila); se escribe lo que está en curso o falló.
- Las opciones aparecen cuando hacen falta: el proyecto se pide al elegir el archivo, los filtros van en «Filtrar» y las acciones de una fila en `RowMenu`.
- Una ayuda larga va plegada (`<details>`). Un aviso de seguridad, privacidad o límite legal no se saca: se acorta sin cambiar su alcance, y queda junto a lo que advierte.

## Cómo se escribe

Español de Chile, de tú, con las palabras de la oficina: digitar, folio, planilla, timbre, causa.

- Di qué pasa y qué hacer. «Ningún documento calza con esa búsqueda. Quita algún filtro.»
- El botón dice lo que hace, y el aviso repite el verbo: «Crear proyecto», «Proyecto creado».
- Sin jerga: ni «ingesta», ni «entidades», ni «esquema JSON» fuera de las pantallas para quien conecta otros sistemas. Un código técnico puede ir al final, entre paréntesis.
- Los números concuerdan: usa `count()` en vez de «documento(s)».
- Las fechas se ven DD-MM-AAAA.
- Sin antetítulos, sin mayúsculas para etiquetas, sin flechas ni puntos medios de adorno.
- No se promete lo que la app no hace, ni se inventan clientes, cifras o testimonios. Los ejemplos dicen que son ejemplos y usan RUT de dígitos repetidos.

## Piso de calidad

- Contraste AA, foco visible y todo se puede usar con teclado.
- 375 px de ancho sin desplazamiento horizontal (`tests/e2e/responsive.spec.ts`).
- Estados vacío, cargando y error escritos para esa pantalla.
- Un control siempre conserva su nombre accesible, aunque su etiqueta no se vea (`.sr-only`).
