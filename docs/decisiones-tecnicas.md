# Decisiones técnicas — ERP grupo21

Registro de las decisiones tomadas y su porqué. Si alguna se revisa, se edita acá con la fecha.

---

## Stack

| Capa | Elección |
| --- | --- |
| Lenguaje | **Python 3.11** |
| Framework web | **Flask 3.1** |
| ORM | **SQLAlchemy** (vía Flask-SQLAlchemy) |
| Base de datos | **MariaDB 13** |
| Plantillas y estilos | Jinja2 + CSS propio, sin frameworks |
| Autenticación | **Propia**: email + contraseña con hash scrypt y salt por usuario, sesión firmada, bloqueo por intentos fallidos y protección CSRF |
| IA | **Híbrido**: modelo estadístico en Python para los números + modelo de lenguaje opcional (SDK `anthropic`, modelo en `MODELO_IA`) solo para redactar la explicación |
| Ejecución | **Local** (`python run.py`) |

**Por qué:** la cátedra pidió Python y MariaDB. Flask es mínimo y deja ver cada pieza (rutas, sesión, CSRF), lo que sirve para explicarlo en la defensa. SQLAlchemy da `Numeric` para dinero y `CHECK`/claves foráneas declarativos. La autenticación es propia porque el rol de cada persona tiene que salir de nuestra base (ver `docs/usuarios-y-autenticacion.md`).

> Historial: el primer intento fue Next.js + Prisma + PostgreSQL en Supabase, desplegado en Vercel. Se abandonó antes de implementar nada cuando la cátedra pidió Python. Sus restos no forman parte del proyecto (HANDOFF 6.6).

---

## Infraestructura

**Ejecución local, una base MariaDB por integrante.**

Cada integrante levanta el sistema en su máquina con `python run.py` y crea su base con `database/erp_script_grupo_21.sql` (o `semillas.py`). Las bases ya existentes se actualizan con scripts de migración idempotentes (`migrar_compras.py`, `migrar_reposicion.py`), porque el proyecto no usa Alembic (HANDOFF 6.3).

La publicación en internet con autenticación por Google es una decisión de diseño ya tomada pero pendiente (`docs/usuarios-y-autenticacion.md`, sección 10): Google diría *quién es* la persona, y el rol seguiría saliendo de nuestra base.

---

## Función de IA

**Sugerencia de reposición (implementada).** El sistema analiza el histórico de ventas de cada producto, estima el ritmo de consumo y propone qué comprar y cuánto, anticipando el quiebre de stock en lugar de reaccionar cuando ya se cruzó el mínimo.

Encaja con una materia de manufactura, se alimenta de datos que el ERP genera solo, y es demostrable con datos de prueba (`simular_historial.py`).

**Regla que no se negocia:** la IA **sugiere, el usuario confirma**. Nunca toca stock ni registra operaciones por su cuenta. Por eso `SugerenciaReposicion` es una tabla aparte con un campo `aceptada` que empieza en `null`, y aceptar solo crea una compra en BORRADOR.

**Cómo se reparte el trabajo** (decisión 9): los números los calcula Python; el modelo de lenguaje, si hay clave, solo redacta la explicación. Diseño completo en `docs/reposicion-diseno.md`.

---

## Decisiones del modelo de datos

### 1. Stock duplicado a propósito

`Producto.stock` guarda el valor actual y `MovimientoStock` guarda el historial completo de cambios.

Parece redundante y lo es, pero a propósito: el campo responde "¿cuánto hay?" en una sola lectura, y la tabla responde "¿cómo llegamos a ese número?", que es lo que hace auditable a un ERP. **Invariante: nunca se modifica `producto.stock` sin insertar el movimiento correspondiente, y siempre dentro de la misma transacción.**

### 2. Estados de operación en vez de edición libre

Ventas y compras viven un ciclo `BORRADOR → CONFIRMADA → (ANULADA)`.

- En **borrador** se edita libremente y no impacta el stock.
- Al **confirmar**, se descuenta/suma stock y la operación queda inmutable.
- **Anular** no borra: genera movimientos inversos que devuelven el stock.

Nunca se edita una operación confirmada. Si los números se pueden reescribir hacia atrás, el historial no sirve para nada.

### 3. Precios congelados en la línea

`LineaVenta.precio_unitario` es una **copia** del precio del producto al momento de agregar el renglón, no una referencia. Si mañana sube el precio, las ventas de ayer siguen valiendo lo que valieron. Lo mismo con `LineaCompra.costo_unitario`.

### 4. Bajas lógicas, nunca físicas

Productos, clientes, proveedores y usuarios tienen `activo: boolean`. Borrarlos de verdad rompería las operaciones históricas que los referencian. Las claves foráneas usan `ON DELETE RESTRICT` para que la base impida el borrado accidental.

Excepción: las líneas usan `ON DELETE CASCADE`, porque una línea sin su operación no significa nada.

### 5. Decimal, nunca float, para plata y cantidades

Todos los montos son `Numeric(12, 2)`. Los `float` arrastran errores de redondeo y en un sistema que suma dinero eso es inaceptable.

### 6. Autenticación propia: la contraseña no se guarda, el rol sale de nuestra base

`Usuario` guarda `contrasena_hash` (scrypt con salt por usuario) y una clave foránea a `Rol`. No existe forma de recuperar una contraseña, ni siquiera para un administrador: se restablece con una provisoria que el dueño debe cambiar en su primer ingreso. Así no hay dos fuentes de verdad sobre quién es cada persona ni qué puede hacer, y el control de permisos vive en el servidor (`before_request` + `rol_requerido`).

### 7. Costo del producto: promedio ponderado (decidido en el módulo de compras)

Al confirmar una compra, `Producto.costo` se actualiza por **promedio ponderado**:

```
costo = (stock_previo × costo + cantidad × costo_unitario) / (stock_previo + cantidad)
```

con 2 decimales y `ROUND_HALF_UP`. Si el costo es `NULL` (producto nunca comprado) o el stock previo es 0, el costo es el de la compra.

**Por qué no el último costo:** el stock es una mezcla de compras a precios distintos; el último costo sobrestima o subestima el inventario según el caso, y una compra chica o puntual movería el margen de todo lo que ya estaba en el depósito. El promedio refleja lo que realmente hay y es la base para valorizar el inventario.

**Anular una compra NO recalcula el costo.** Es deliberado: el promedio no se puede "des-promediar" sin reconstruir la historia, el resultado dependería del orden en que se anulen las compras, y las ventas ya hechas usaron ese costo (reescribirlo contradice "lo confirmado no se edita"). El costo se autocorrige con la próxima compra. Detalle en `docs/compras-diseno.md`.

**Anular también se rechaza si el stock ya se vendió**, de forma total (nunca a medias).

### 8. Fechas en UTC en la base, hora argentina al mostrarlas (2026-11-13)

Todas las fechas se **guardan en UTC y sin zona horaria** (`ahora()` en `modelos.py`): MariaDB no almacena la zona en `DATETIME`, y guardar con `tzinfo` rompía las comparaciones (HANDOFF 6.1). Al **mostrarlas** se convierten a hora argentina (UTC-3) con una única función, `a_hora_local()` de `modelos.py`, que usan el filtro de plantilla `hora_local` y los mensajes flash de Python.

**Por qué:** mostrar el UTC crudo adelanta 3 horas respecto de Argentina; guardar hora local ataría los datos a la zona del servidor y complicaría una futura publicación. Convertir solo al mostrar mantiene la base neutra y la pantalla correcta. Argentina no tiene horario de verano, por eso el respaldo sin `tzdata` es un offset fijo de -3.

**Regla:** ningún `strftime` sobre una fecha de la base fuera de `a_hora_local`.

### 9. Enfoque híbrido para la IA: números deterministas, texto opcional por LLM (2026-11-13)

Los números de una sugerencia (demanda media, desvío, stock de seguridad, punto de reposición, cantidad, días hasta el quiebre) los calcula **código Python determinista** (`erp/reposicion.py`). El modelo de lenguaje **solo redacta** la explicación en 2–3 oraciones a partir de esas cifras ya calculadas.

**Por qué no dejar que el LLM calcule:**
- Un número que sale de un modelo de lenguaje no es reproducible ni auditable: la misma entrada puede dar dos resultados, y no hay forma de explicar *por qué* ese número en una defensa o una auditoría. Con la fórmula, cada cifra se rehace a mano (la suite de pruebas lo hace).
- Los modelos pueden equivocarse en aritmética con total seguridad aparente, y acá el error se traduce en plata (comprar de más o quedarse sin stock).
- El sistema no puede depender de un servicio externo para funcionar: sin clave, sin internet o con la API caída, la explicación sale de una plantilla y todo lo demás sigue igual.

**Garantías de que el modelo no cambia las cifras:** solo recibe el diccionario de cifras ya calculadas; se le prohíbe introducir números nuevos; y el texto devuelto se verifica, descartándolo si menciona un número que no se envió. Cualquier falla cae a la plantilla; el error va al log, nunca a la pantalla. Cada sugerencia guarda `origen_explicacion` (`LLM` o `PLANTILLA`).

**Costo asumido:** el modelo estadístico es simple (demanda normal, estacionaria, demora fija) y tiene limitaciones conocidas, documentadas en `docs/reposicion-diseno.md`. Es preferible un modelo simple que se puede explicar a uno sofisticado que no.

**Modelo por defecto:** `claude-haiku-5-5` (variable `MODELO_IA`): es redacción corta, no hace falta un modelo grande. El nombre se tomó de la documentación del SDK y no se probó contra la API real.

---

## Pendientes

- [ ] Legajos de los integrantes y usuarios de GitHub de Lautaro y David
- [ ] ¿La venta descuenta stock al confirmar o al entregar? (por ahora: **al confirmar**)
- [ ] ¿Un solo depósito o varios? (por ahora: **uno solo**)
- [x] Criterio de costeo: **promedio ponderado** (decidido al implementar compras, ver decisión 7)
