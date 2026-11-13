# Registro de compras — diseño

Las compras son el **espejo de las ventas**: en lugar de descontar stock, lo
reponen. Casi todo el diseño se copió de ventas a propósito (mismo ciclo, mismo
bloqueo de fila, mismo libro de movimientos); este documento se concentra en lo
que es **distinto**: el costo, la anulación y los permisos.

Código: `erp/modelos.py`, `erp/servicios.py`, `erp/vistas/compras.py`,
`erp/vistas/proveedores.py`. Pruebas: `prueba_compras.py` (28 comprobaciones).
Migración de una base existente: `migrar_compras.py`.

---

## 1. Modelo de datos

| Tabla | Qué es | Diferencia con su espejo |
| --- | --- | --- |
| `proveedor` | Quién nos vende | `cuit` en lugar de `documento`; mismo `activo` (baja lógica) |
| `compra` | Cabecera: proveedor, estado, fechas, total | `proveedor_id` en lugar de `cliente_id` |
| `linea_compra` | Renglones | `costo_unitario` en lugar de `precio_unitario` |
| `producto` | *(existente)* | **Columna nueva** `costo DECIMAL(12,2) NULL` |
| `movimiento_stock` | *(existente)* | **Columna nueva** `compra_id INT NULL` |

Reglas que se heredan de ventas (HANDOFF, sección 4): nada se borra
(`ON DELETE RESTRICT` hacia proveedor y producto), decimal y nunca float, lo
confirmado no se edita, y validación en tres capas (HTML, Python, base).

Restricciones específicas de compras:

- `linea_compra`: `CHECK (cantidad > 0)`, `CHECK (costo_unitario > 0)` y
  `UNIQUE (compra_id, producto_id)`.
- `producto.costo`: `CHECK (costo IS NULL OR costo > 0)`. **Acepta NULL**: un
  producto no tiene costo hasta su primera compra. Guardar 0 sería mentir y
  falsearía el promedio.
- `proveedor.cuit`: opcional pero `UNIQUE`. Varios proveedores sin CUIT conviven
  (NULL no choca con NULL), igual que el documento del cliente (trampa 6.4).
- `movimiento_stock.compra_id`: FK con `ON DELETE SET NULL`, igual que `venta_id`.

### El libro de movimientos

| Operación | tipo | origen | Clave cargada |
| --- | --- | --- | --- |
| Confirmar compra | INGRESO | `COMPRA` | `compra_id` |
| Anular compra | EGRESO | `ANULACION` | `compra_id` |
| Confirmar venta | EGRESO | `VENTA` | `venta_id` |
| Anular venta | INGRESO | `ANULACION` | `venta_id` |

`origen` es `VARCHAR(15)`: no se inventaron valores más largos. Una anulación de
compra y una de venta comparten el valor `ANULACION`; se distinguen por cuál de
las dos claves (`compra_id` o `venta_id`) está cargada, y por el `tipo`.

---

## 2. Ciclo de vida

```
BORRADOR ──confirmar──▶ CONFIRMADA ──anular──▶ ANULADA
```

| Estado | Stock | Costo | Se puede editar |
| --- | --- | --- | --- |
| BORRADOR | no se toca | no se toca | sí |
| CONFIRMADA | **sube** | **se actualiza** | no |
| ANULADA | **baja** | **no se recalcula** | no |

- **Borrador:** no toca stock ni costo. No hay tope por stock (comprar es
  reponerlo), pero se rechaza producto repetido, cantidad ≤ 0, costo ≤ 0 y
  productos dados de baja.
- **Confirmar:** una sola transacción. Por cada renglón: se bloquea la fila del
  producto (`with_for_update`), se actualiza el costo, se suma el stock y se
  inserta el movimiento con `stock_resultante`. Si algo falla, se deshace todo.
  Se rechaza confirmar dos veces o sin renglones.
- **Anular:** ver sección 4.

Las filas se bloquean **en orden de id de producto**: si dos compras con los
mismos productos se confirman a la vez y las tomaran en distinto orden, se
quedarían esperándose mutuamente (deadlock).

---

## 3. El costo: promedio ponderado

Al confirmar cada renglón, con `stock_previo` y `costo` tal como estaban
**antes** de la compra:

```
si costo es NULL  o  stock_previo = 0:
    costo = costo_unitario
si no:
    costo = (stock_previo × costo + cantidad × costo_unitario)
            ─────────────────────────────────────────────────
                      stock_previo + cantidad
```

Redondeado a 2 decimales con `ROUND_HALF_UP`, siempre en `Decimal`
(`servicios.calcular_costo_ponderado`).

**Ejemplo (es la prueba 12):** stock 10 a $100,00, se compran 30 a $200,00:
`(10×100 + 30×200) / 40 = 7000 / 40 = $175,00`.

**Por qué `ROUND_HALF_UP` y no el redondeo por defecto de Python:** `round()`
usa redondeo bancario (mitad al par): `1.005` daría `1.00`. Un contador espera
`1.01`. La prueba 14 lo verifica.

**Por qué stock 0 reinicia el costo:** si no queda mercadería, el costo viejo no
representa nada físico; promediar con peso cero daría el mismo resultado, pero
dejarlo explícito evita una división por cantidad cero y dice la intención.

### Por qué promedio ponderado y no "último costo"

HANDOFF 7.1 dejaba la decisión abierta. Se eligió el promedio ponderado porque:

1. **El stock es una mezcla.** Con 10 unidades a $100 y 30 a $200, decir que
   cuestan $200 sobrestima el inventario; decir que cuestan $100 lo subestima.
   El promedio refleja lo que realmente hay en el depósito.
2. **El último costo es volátil.** Una compra chica y cara (o una oferta puntual)
   movería el margen de todo el stock, incluido el que se pagó distinto.
3. **Es el criterio que sostiene la valorización del inventario** pendiente en
   HANDOFF 7.3 (stock × costo).
4. **Es auditable:** el costo sale de una fórmula sobre datos que quedan
   guardados (`linea_compra` congela `costo_unitario` y el libro guarda cada
   `stock_resultante`).

El costo del producto se muestra en el listado de productos (columna "Costo") y
se propone como valor inicial al agregar un renglón de compra; la persona lo
corrige si el proveedor cotizó otro precio.

---

## 4. Anular una compra

La anulación **resta** el stock que la compra había ingresado y registra un
EGRESO/ANULACION por renglón.

**Se rechaza si el stock no alcanza**, porque esa mercadería ya se vendió. Se
verifica TODO antes de modificar algo, y el rechazo es entero (no se anula "lo
que se pueda": quedaría una compra a medias, sin forma de explicarla). Mensaje:

> No se puede anular la compra #7: de PRD-004 hay 3.00 y la compra ingresó 10.00.

### Por qué el costo NO se recalcula al anular (decisión deliberada)

1. **El promedio no se puede "des-promediar" sin la historia.** Tras la compra se
   mezclaron otras compras y ventas; para volver atrás habría que reconstruir el
   costo de cada momento con datos que ya no están separados.
2. **El resultado dependería del orden.** Anular A y luego B daría un costo
   distinto que anular B y luego A. Un número que depende del orden de las
   correcciones no se puede explicar.
3. **Las ventas ya ocurridas usaron ese costo.** Reescribirlo hacia atrás
   contradice la regla "lo confirmado no se edita" (HANDOFF 4.3).
4. **Se autocorrige.** La próxima compra vuelve a ponderar sobre el stock real.

La consecuencia es conocida y aceptada: tras anular, el costo puede quedar
ligeramente desfasado hasta la siguiente compra. La prueba 21 fija este
comportamiento para que nadie lo cambie sin darse cuenta.

---

## 5. Permisos

Compras y proveedores son para **COMPRADOR** y **ADMINISTRADOR**. Un VENDEDOR no
entra ni escribiendo la URL.

El control vive en el servidor, con el mismo mecanismo que `usuarios`: cada
blueprint registra un `before_request` decorado con
`seguridad.rol_requerido("COMPRADOR", "ADMINISTRADOR")`. Se aplica a **todas** las
rutas del blueprint, incluidas las que se agreguen mañana (alcanza con olvidar un
decorador en una ruta para dejar una puerta abierta). Antes corre el
`before_request` global de `__init__.py`, que exige sesión y valida el CSRF.

Ante un rol no permitido: mensaje "No tenés permisos para esa sección." y
redirección a productos. Los links "Proveedores" y "Compras" del menú se muestran
solo a esos roles, pero eso es comodidad: **ocultar un link no es seguridad**
(HANDOFF 4.7). Las pruebas 25 a 28 verifican que el VENDEDOR es rechazado en GET
y en POST y que el COMPRADOR sí entra.

---

## 6. Migración de una base existente

`db.create_all()` crea tablas nuevas pero no agrega columnas (trampa 6.3), y
`producto` y `movimiento_stock` ya tienen datos. `migrar_compras.py` hace los
`ALTER TABLE` y crea las tablas nuevas, y es **idempotente**: antes de cada cambio
consulta la base, así que correrlo dos veces no falla. Todo lo que agrega acepta
NULL, de modo que las filas existentes siguen válidas.

`database/erp_script_grupo_21.sql` quedó actualizado y refleja el esquema real
(se creó una base descartable a partir de él para comprobar que corre).

---

## 7. Fechas en hora local

Las fechas se guardan en UTC sin zona (HANDOFF 6.1) y todas las pantallas las
muestran con el filtro `hora_local`, que las convierte a hora argentina (UTC-3).
