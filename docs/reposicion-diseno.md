# Sugerencia de reposición — diseño

Módulo de IA del ERP. **La IA sugiere, la persona confirma**: nada de este módulo
toca el stock ni confirma una operación. Recalcular solo inserta filas en
`sugerencia_reposicion`; aceptar crea una compra en **BORRADOR** que alguien revisa
y confirma en Compras.

Código: `erp/reposicion.py` (cálculo puro) · `erp/explicacion.py` (texto) ·
`erp/servicio_reposicion.py` (base de datos y decisión humana) ·
`erp/vistas/reposicion.py` (pantallas). Pruebas: `prueba_reposicion.py`
(29 comprobaciones). Datos de ejemplo: `simular_historial.py`. Migración de una
base existente: `migrar_reposicion.py`.

## 1. Enfoque híbrido: quién hace qué

| Parte | Quién | Por qué |
|---|---|---|
| **Los números** (demanda, stock de seguridad, punto de reposición, cantidad, días hasta el quiebre) | Código Python determinista | Se pueden auditar y reproducir: misma serie + mismo stock + mismos parámetros = mismo resultado. Un número que sale de un modelo de lenguaje no se puede defender en una auditoría. |
| **La explicación** en castellano (2–3 oraciones) | Un modelo de lenguaje **opcional**, o una plantilla fija | Redactar es lo que un LLM hace bien. Pero solo redacta: no calcula, no corrige y no agrega cifras. |

Garantías concretas (no promesas):

1. Al modelo se le envían **solo** las cifras ya calculadas (un JSON), nada más del sistema.
2. Se le indica por instrucción que no introduzca ningún número nuevo.
3. El texto devuelto se **revisa**: si menciona una cifra que no estaba entre las enviadas, se descarta y se usa la plantilla.
4. Cualquier falla (sin clave, timeout, error de la API, texto vacío o demasiado largo) cae a la plantilla. El error va al log del servidor; **nunca se muestra en pantalla**.
5. Sin `ANTHROPIC_API_KEY` el sistema funciona igual, con la plantilla. Cada sugerencia guarda `origen_explicacion` (`LLM` o `PLANTILLA`) y la pantalla lo indica.

Configuración (`.env`, sin valores reales en `.env.example`): `ANTHROPIC_API_KEY`,
`MODELO_IA` (por defecto `claude-haiku-5-5`) y `TIMEOUT_IA_SEGUNDOS` (15). SDK:
`anthropic==2.8.0`, con `max_retries=0`: con un timeout corto, reintentar solo
alargaría la espera. Las pruebas **nunca** llaman a la API real: inyectan un cliente
falso (`CLIENTE_IA`) y verifican que no se cree el cliente real.

## 2. Modelo de cálculo

Punto de reposición con stock de seguridad, suponiendo demanda diaria con
distribución normal.

```
d̄   = media de la demanda diaria                  (últimos N = 60 días)
σ   = desvío muestral (divide por n−1) de la demanda diaria
L   = demora del proveedor en días                (producto.demora_reposicion_dias, 7 por defecto)
T   = horizonte de compra en días                 (30)
z   = 1.65                                        (nivel de servicio del 95 %)

SS  = z · σ · √L                                  stock de seguridad
ROP = d̄ · L + SS                                  punto de reposición
Q   = ⌈ d̄ · (L + T) + SS − stock ⌉, mínimo 0      cantidad a comprar
días hasta el quiebre = stock / d̄
```

Se sugiere comprar **solo si `stock ≤ ROP`**. Todo se calcula en `Decimal` (nunca
`float`); los valores intermedios no se redondean, así cada cifra publicada es el
redondeo de la fórmula exacta.

### De dónde sale la serie de demanda

- Movimientos `EGRESO` con origen `VENTA`, unidos a su venta y **solo de ventas `CONFIRMADA`**: una venta anulada deja su egreso en el libro pero esa demanda nunca se concretó.
- Ventana `[hoy − 60, hoy − 1]`: **hoy no cuenta**, está a medias y subestimaría la demanda.
- Los días sin ventas valen **0**: son demanda cero, no datos faltantes.
- La serie arranca en la **primera venta de la ventana**, no en el borde: si un producto empezó a venderse hace 20 días, los 40 anteriores no son «demanda cero», son tiempo en que no se vendía.
- Los días se agrupan por **fecha local argentina** (las fechas en la base están en UTC).

### «Datos insuficientes»

No se sugiere nada (y se informa el motivo) si hay **menos de 14 días de historia**
o **ninguna venta** en el período. Con pocos datos, σ no significa nada y la
sugerencia sería ruido con aspecto de precisión.

## 3. Por qué cada parámetro

| Parámetro | Valor | Razón |
|---|---|---|
| N (ventana) | 60 días | Suficiente para estimar media y desvío sin arrastrar demasiado el pasado. Ver sensibilidad. |
| Mínimo de historia | 14 días | Dos ciclos semanales completos: lo mínimo para ver el patrón de la semana. |
| z | 1.65 | Corresponde a un nivel de servicio del 95 %: de cada 20 ciclos de reposición, se espera quedar sin stock en uno. |
| L | 7 días por producto | Es dato del proveedor, no del modelo: se carga en el formulario del producto (CHECK > 0 en la base). |
| T (horizonte) | 30 días | Cuánto tiempo debe alcanzar la compra *después* de que llegue. Compra mensual. |
| σ muestral (n−1) | — | Estamos estimando el desvío de la demanda con una muestra de 60 días, no conociendo toda la población. |

Todos viven en `erp/config.py`, cada uno con su comentario del porqué.

## 4. Análisis de sensibilidad (ejemplo numérico)

Producto con stock 10, 20 días de ventas alternadas de 2 y 4 unidades:
d̄ = 3, σ = 1.03, L = 7, T = 30, z = 1.65. Resultado base: **SS = 4.48, ROP = 25.48, Q = 106**.
Se cambia **un** parámetro por vez.

| Cambio | SS | ROP | Q | Lectura |
|---|---:|---:|---:|---|
| Base (z 1.65, L 7, T 30) | 4.48 | 25.48 | 106 | — |
| z = 1.28 (90 %) | 3.47 | 24.47 | 105 | El nivel de servicio mueve poco: SS es una parte chica de Q. |
| z = 2.33 (99 %) | 6.32 | 27.32 | 108 | Pasar de 95 % a 99 % cuesta ~2 unidades de seguridad. |
| L = 3 | 2.93 | 11.93 | 92 | Un proveedor rápido baja el ROP a menos de la mitad. |
| L = 14 | 6.33 | 48.33 | 129 | **La demora es el parámetro más sensible**: duplicarla casi duplica el ROP. |
| L = 21 | 7.76 | 70.76 | 151 | Con 21 días el ROP (70.76) es ~7 veces el stock actual. |
| T = 15 | 4.48 | 25.48 | 61 | T no afecta el *cuándo* (ROP), solo el *cuánto* (Q). |
| T = 60 | 4.48 | 25.48 | 196 | Q crece casi linealmente con T. |

**Volatilidad.** Misma media (3/día) pero ventas alternadas de 0 y 6: σ sube de 1.03
a 6.1, **SS pasa de 4.48 a 13.44** y el ROP de 25.48 a 34.44. A igual promedio, un
producto errático necesita casi el triple de colchón.

**Ventana de análisis.** Un producto vendió 2/día durante 40 días y pasó a 5/día los
últimos 20:

| Ventana | d̄ efectivo | SS | ROP | Q |
|---|---:|---:|---:|---:|
| N = 60 | 3.0 | 6.23 | 27.23 | 108 |
| N = 30 | 4.0 | 6.28 | 34.28 | 145 |
| N = 20 | 5.0 | 0.00 | 35.00 | 175 |

Una ventana corta reacciona más rápido al cambio de nivel pero es frágil: con N = 20
la serie es constante, σ = 0 y el stock de seguridad desaparece, aunque el cambio
reciente es justamente un motivo para tener *más* cautela. Una ventana larga suaviza
y subestima el nivel actual. Se eligió 60 como compromiso y se deja en `config.py`
para ajustarla con datos reales.

## 5. Limitaciones (conocidas y aceptadas)

- **Demanda estacionaria.** Se asume que el nivel de demanda no tiene tendencia ni estacionalidad. Un producto que crece, cae o es de temporada va a ser subestimado o sobrestimado; la ventana de 60 días solo lo corrige parcialmente.
- **Demora fija.** L es un número por producto: no se modela que el proveedor a veces tarda 5 días y a veces 12. La variabilidad de L, si importara, agregaría stock de seguridad que este modelo no calcula.
- **Demanda normal.** Para productos de venta muy intermitente (muchos ceros y picos) la normal es una mala aproximación y z = 1.65 no garantiza el 95 % real.
- **Ventas = demanda.** Si hubo quiebre de stock, las ventas perdidas no aparecen y la demanda real se subestima.
- **Un solo proveedor y sin mínimos de compra.** No se consideran lotes mínimos, descuentos por volumen ni capacidad de almacenamiento.
- **No hay pronóstico.** Es un modelo de reposición por umbral, no un modelo predictivo: describe el pasado reciente.

## 6. Flujo de pantalla

1. **Recalcular** (`POST /reposicion/recalcular`): genera sugerencias nuevas para los productos activos que lo necesitan. No borra las anteriores (queda el historial) y no toca stock ni movimientos.
2. **Listado** (`GET /reposicion/`): la sugerencia más reciente de cada producto, ordenada por días hasta el quiebre (la más urgente primero), con stock, ROP, cantidad sugerida, explicación y estado.
3. **Aceptar**: pide el proveedor y crea una compra en **BORRADOR** con la cantidad sugerida y el costo del producto precargado. Marca `aceptada = TRUE`, `compra_id`, `resuelta_en` y `resuelta_por_id`. No confirma la compra.
4. **Rechazar**: marca `aceptada = FALSE`.

Reglas: una sugerencia resuelta no se puede resolver otra vez (la fila se bloquea
con `SELECT … FOR UPDATE` para que dos clics no creen dos compras); solo la sugerencia
más reciente de un producto se puede aceptar; acceso solo para COMPRADOR y
ADMINISTRADOR, validado en el servidor igual que Compras.

## 7. Datos de ejemplo

`simular_historial.py` genera 90 días de ventas con semilla fija (determinista),
medias distintas por producto, usando los servicios reales de ventas y compras, en
orden cronológico y con las fechas retrotraídas dentro de la misma transacción. Todo
queda marcado como simulado (`Cliente simulado (datos de prueba)`, proveedor
equivalente, observaciones `[SIMULADO]`) y el script se niega a correr dos veces.
`--en-seco` muestra el plan sin escribir nada.
