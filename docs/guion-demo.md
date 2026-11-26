# Guion de la demo — defensa del ERP grupo21

Recorrido de 10 pasos (unos 12–15 minutos). Preparación: base de demo `erp_demo`
(historial hasta hoy, sin datos con aspecto de prueba), tres ventanas (o una
ventana privada por rol) para no estar saliendo y entrando.

Para armar la base de demo (una sola vez): crear `erp_demo` con
`database/erp_script_grupo_21.sql` cambiando solo el nombre de la base, copiar
`.env` a `.env.demo` con `DATABASE_URL` apuntando a `erp_demo` (el archivo no se
commitea), y correr con `ENV_FILE=.env.demo`: `python semillas.py` y
`python simular_historial.py --demo`. Para levantar la app contra esa base:

```powershell
$env:ENV_FILE=".env.demo"; .venv\Scripts\python.exe run.py
```

(`$env:PORT=5001` antes del comando cambia el puerto si el 5000 está ocupado.)

| Rol | Usuario | Contraseña |
| --- | --- | --- |
| Administrador | `santiago@grupo21.test` | `grupo21.santiago` |
| Vendedor | `lautaro@grupo21.test` | `grupo21.lautaro` |
| Comprador | `david@grupo21.test` | `grupo21.david` |

---

## 1. Login como Vendedor y qué ve cada rol
**Hacer:** entrar como Lautaro. Mostrar el menú: Productos, Clientes, Ventas y el desplegable Reportes. Probar escribir `/compras/` en la URL.
**Decir:** «Cada integrante tiene su rol. El vendedor no ve Compras, pero además, aunque escriba la URL a mano, el servidor lo rechaza.»
**Regla que muestra:** los permisos se validan **en el servidor**, no escondiendo botones (`rol_requerido` en cada blueprint).

## 2. Productos y métricas
**Hacer:** abrir Productos. Señalar las tres métricas de arriba (activos, a reponer, valor del inventario) y la columna Costo.
**Decir:** «El stock y el costo son datos reales del sistema; "a reponer" es stock menor o igual al mínimo.»
**Regla:** `Producto.stock` es el valor actual y `MovimientoStock` es el libro que lo respalda.

## 3. Registrar una venta (Vendedor)
**Hacer:** Ventas → Nueva → elegir cliente → agregar un producto → intentar una cantidad mayor al stock (error) → corregir → **Confirmar**.
**Decir:** «Mientras es borrador no toca el stock; al confirmar descuenta y registra el movimiento, todo en una transacción.»
**Regla:** borrador → confirmada; el precio se **copia** al renglón; lo confirmado no se edita.

## 4. Anular la venta
**Hacer:** abrir la venta confirmada → Anular → mostrar que el stock volvió y que quedó un movimiento de anulación (no se borró nada).
**Decir:** «Anular no borra: devuelve el stock y deja rastro.»
**Regla:** auditabilidad; soft delete / anulación en vez de borrado.

## 5. Login como Comprador y compra
**Hacer:** salir, entrar como David. Compras → Nueva compra → proveedor → producto con costo → Confirmar. Volver a Productos: subió el stock y cambió el **costo**.
**Decir:** «La compra es el espejo de la venta. Al confirmar suma stock y recalcula el costo por promedio ponderado.»
**Regla:** costo por **promedio ponderado**; anular una compra se rechaza si esa mercadería ya se vendió.

## 6. Sugerencia de reposición (Comprador)
**Hacer:** Reposición → **Recalcular**. Mostrar el listado ordenado por días hasta el quiebre y leer una explicación.
**Decir:** «Los números salen de un modelo estadístico en Python: punto de reposición con stock de seguridad, reproducible. Si hay clave de API, un modelo de lenguaje solo redacta el texto; sin clave usa una plantilla y funciona igual.»
**Regla:** **la IA sugiere, la persona confirma**; el LLM nunca calcula ni agrega cifras (si las inventa, se descarta).

## 7. Aceptar la sugerencia
**Hacer:** Aceptar en la sugerencia más urgente → elegir proveedor → se abre una compra en **BORRADOR** con la cantidad sugerida. Mostrar que el stock **no cambió**. Confirmar la compra a mano (o dejarla en borrador).
**Decir:** «Aceptar no compra: prepara el borrador. El que confirma es una persona.» Probar volver a aceptar: no deja.
**Regla:** nada de la IA toca el stock; una sugerencia resuelta no se resuelve de nuevo.

## 8. Reportes (Administrador)
**Hacer:** entrar como Santiago. Menú Reportes → «Ventas por mes» (tabla + gráfico) y «Valor del stock» (total y productos sin costo aparte).
**Decir:** «Solo cuentan ventas confirmadas y el mes se asigna en hora argentina. El valor del stock no mezcla productos sin costo: los separa.»
**Regla:** fechas en **UTC en la base, hora argentina al mostrar** (`a_hora_local`); Decimal para la plata.

## 9. Administración de usuarios y seguridad
**Hacer:** Administración → Usuarios (solo Administrador): crear/bloquear. Mencionar login con bloqueo por intentos fallidos, CSRF y caducidad de sesión.
**Decir:** «La autenticación es propia: hash scrypt, sesión firmada, bloqueo, CSRF.»
**Regla:** seguridad por diseño; el rol sale de nuestra base.

## 10. Cierre: pruebas y qué falta
**Hacer:** mostrar en terminal las suites (ventas 21, seguridad 13, caducidad 5, compras 28, reposición 29, reportes 18).
**Decir:** «Cada módulo se probó contra la base real, incluyendo lo que **debe fallar**. Pendiente: publicación en internet con login de Google.»
**Regla:** cada cambio se verifica ejecutándolo.

---

### Si algo falla en vivo
- Sin sugerencias: «Recalcular» en Reposición (en la base de demo arranca sin sugerencias a propósito, para mostrar el paso 6).
- Sin API key la explicación dice «Texto automático»: es el comportamiento esperado, no un error.
- El nombre de modelo de IA (`MODELO_IA`) no fue probado contra la API real: no prometer el texto del LLM salvo que se haya probado con clave antes.
