-- =============================================================================
-- ERP — Team grupo21 · SIMA 2026
-- Script de creación de la base de datos en MariaDB.
--
-- Uso:  mysql -u root -p < erp_script_grupo_21.sql
--
-- Este script refleja exactamente el esquema que genera la aplicación Flask
-- mediante SQLAlchemy. Se incluye para poder crear la base sin ejecutar la app.
-- =============================================================================

DROP DATABASE IF EXISTS erp_grupo21_flask;
CREATE DATABASE erp_grupo21_flask
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
USE erp_grupo21_flask;

-- =============================================================================
-- 1. PRODUCTO
-- =============================================================================
CREATE TABLE producto (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  -- Código visible al usuario: es cómo se identifica un producto en el ERP.
  codigo         VARCHAR(30)   NOT NULL UNIQUE,
  nombre         VARCHAR(150)  NOT NULL,
  descripcion    TEXT,
  unidad         VARCHAR(10)   NOT NULL DEFAULT 'UNIDAD',

  -- DECIMAL y no FLOAT: con plata, los errores de redondeo no se perdonan.
  precio         DECIMAL(12,2) NOT NULL,
  stock          DECIMAL(12,2) NOT NULL DEFAULT 0,
  stock_minimo   DECIMAL(12,2) NOT NULL DEFAULT 0,

  -- Costo de reposición (promedio ponderado, se actualiza al confirmar una
  -- compra). Acepta NULL: no hay costo hasta la primera compra.
  costo          DECIMAL(12,2) NULL,

  -- Días que tarda el proveedor en entregar (L en la fórmula de reposición).
  -- DEFAULT 7: los productos existentes quedan válidos sin reescribir nada.
  demora_reposicion_dias INT   NOT NULL DEFAULT 7,

  -- Baja lógica: un producto con ventas no puede desaparecer sin romper el
  -- historial, así que se desactiva en lugar de borrarse.
  activo         BOOLEAN       NOT NULL DEFAULT TRUE,

  creado_en      DATETIME      NOT NULL,
  actualizado_en DATETIME      NOT NULL,

  -- Última línea de defensa: aunque falle la validación de la aplicación,
  -- la base se niega a guardar valores imposibles.
  CONSTRAINT chk_producto_precio       CHECK (precio > 0),
  CONSTRAINT chk_producto_costo        CHECK (costo IS NULL OR costo > 0),
  CONSTRAINT chk_producto_stock        CHECK (stock >= 0),
  CONSTRAINT chk_producto_stock_minimo CHECK (stock_minimo >= 0),
  CONSTRAINT chk_producto_demora       CHECK (demora_reposicion_dias > 0),

  INDEX idx_producto_nombre (nombre),
  INDEX idx_producto_activo (activo)
) ENGINE=InnoDB;

-- =============================================================================
-- 2. CLIENTE
-- =============================================================================
CREATE TABLE cliente (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  razon_social   VARCHAR(150) NOT NULL,
  -- CUIT o DNI. Opcional, pero si se carga no puede repetirse: dos fichas del
  -- mismo cliente ensucian el historial.
  documento      VARCHAR(20)  UNIQUE,
  email          VARCHAR(150),
  telefono       VARCHAR(30),
  direccion      VARCHAR(200),
  activo         BOOLEAN      NOT NULL DEFAULT TRUE,
  creado_en      DATETIME     NOT NULL,
  actualizado_en DATETIME     NOT NULL,

  INDEX idx_cliente_razon (razon_social),
  INDEX idx_cliente_activo (activo)
) ENGINE=InnoDB;

-- =============================================================================
-- 3. VENTA (cabecera)
-- Ciclo de vida: BORRADOR -> CONFIRMADA -> (ANULADA)
--   BORRADOR   se arma libremente y NO toca el stock.
--   CONFIRMADA descuenta stock y queda inmutable.
--   ANULADA    devuelve el stock; no borra nada.
-- =============================================================================
CREATE TABLE venta (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  cliente_id    INT           NOT NULL,
  estado        VARCHAR(12)   NOT NULL DEFAULT 'BORRADOR',
  fecha         DATETIME      NOT NULL,
  total         DECIMAL(12,2) NOT NULL DEFAULT 0,
  observaciones VARCHAR(255),
  confirmada_en DATETIME,
  anulada_en    DATETIME,
  creado_en     DATETIME      NOT NULL,

  CONSTRAINT fk_venta_cliente
    FOREIGN KEY (cliente_id) REFERENCES cliente(id)
    ON DELETE RESTRICT,

  CONSTRAINT chk_venta_estado
    CHECK (estado IN ('BORRADOR','CONFIRMADA','ANULADA')),

  INDEX idx_venta_estado_fecha (estado, fecha)
) ENGINE=InnoDB;

-- =============================================================================
-- 4. LINEA_VENTA (renglones)
-- =============================================================================
CREATE TABLE linea_venta (
  id              INT AUTO_INCREMENT PRIMARY KEY,
  venta_id        INT           NOT NULL,
  producto_id     INT           NOT NULL,
  cantidad        DECIMAL(12,2) NOT NULL,
  -- COPIA del precio al momento de la venta, no una referencia: si mañana
  -- cambia el precio del producto, esta venta no se altera.
  precio_unitario DECIMAL(12,2) NOT NULL,
  subtotal        DECIMAL(12,2) NOT NULL,

  -- Un renglón sin su venta no significa nada: se borra con ella.
  CONSTRAINT fk_linea_venta
    FOREIGN KEY (venta_id) REFERENCES venta(id)
    ON DELETE CASCADE,
  -- Un producto ya vendido no se puede borrar.
  CONSTRAINT fk_linea_producto
    FOREIGN KEY (producto_id) REFERENCES producto(id)
    ON DELETE RESTRICT,

  CONSTRAINT chk_linea_cantidad CHECK (cantidad > 0),

  -- Un mismo producto no se repite dos veces en la misma venta.
  CONSTRAINT uq_linea_venta_producto UNIQUE (venta_id, producto_id),
  INDEX idx_linea_producto (producto_id)
) ENGINE=InnoDB;

-- =============================================================================
-- 5. PROVEEDOR
-- Espejo de cliente. El CUIT es opcional pero único: varios proveedores sin
-- CUIT conviven (NULL no choca con NULL), pero uno cargado no puede repetirse.
-- =============================================================================
CREATE TABLE proveedor (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  razon_social   VARCHAR(150) NOT NULL,
  cuit           VARCHAR(20)  UNIQUE,
  email          VARCHAR(150),
  telefono       VARCHAR(30),
  direccion      VARCHAR(200),
  activo         BOOLEAN      NOT NULL DEFAULT TRUE,
  creado_en      DATETIME     NOT NULL,
  actualizado_en DATETIME     NOT NULL,

  INDEX idx_proveedor_razon (razon_social),
  INDEX idx_proveedor_activo (activo)
) ENGINE=InnoDB;

-- =============================================================================
-- 6. COMPRA (cabecera) — espejo de venta
-- Ciclo de vida: BORRADOR -> CONFIRMADA -> (ANULADA)
--   BORRADOR   se arma libremente y NO toca el stock.
--   CONFIRMADA suma stock, actualiza producto.costo y queda inmutable.
--   ANULADA    resta el stock (si ya se vendió, se rechaza); NO recalcula el costo.
-- =============================================================================
CREATE TABLE compra (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  proveedor_id  INT           NOT NULL,
  estado        VARCHAR(12)   NOT NULL DEFAULT 'BORRADOR',
  fecha         DATETIME      NOT NULL,
  total         DECIMAL(12,2) NOT NULL DEFAULT 0,
  observaciones VARCHAR(255),
  confirmada_en DATETIME,
  anulada_en    DATETIME,
  creado_en     DATETIME      NOT NULL,

  CONSTRAINT fk_compra_proveedor
    FOREIGN KEY (proveedor_id) REFERENCES proveedor(id)
    ON DELETE RESTRICT,

  CONSTRAINT chk_compra_estado
    CHECK (estado IN ('BORRADOR','CONFIRMADA','ANULADA')),

  INDEX idx_compra_estado_fecha (estado, fecha)
) ENGINE=InnoDB;

-- =============================================================================
-- 7. LINEA_COMPRA (renglones)
-- =============================================================================
CREATE TABLE linea_compra (
  id             INT AUTO_INCREMENT PRIMARY KEY,
  compra_id      INT           NOT NULL,
  producto_id    INT           NOT NULL,
  cantidad       DECIMAL(12,2) NOT NULL,
  -- COPIA congelada del costo pactado en esta compra, no una referencia.
  costo_unitario DECIMAL(12,2) NOT NULL,
  subtotal       DECIMAL(12,2) NOT NULL,

  -- Un renglón sin su compra no significa nada: se borra con ella.
  CONSTRAINT fk_linea_compra
    FOREIGN KEY (compra_id) REFERENCES compra(id)
    ON DELETE CASCADE,
  -- Un producto ya comprado no se puede borrar.
  CONSTRAINT fk_linea_compra_producto
    FOREIGN KEY (producto_id) REFERENCES producto(id)
    ON DELETE RESTRICT,

  CONSTRAINT chk_linea_compra_cantidad CHECK (cantidad > 0),
  CONSTRAINT chk_linea_compra_costo    CHECK (costo_unitario > 0),

  -- Un mismo producto no se repite dos veces en la misma compra.
  CONSTRAINT uq_linea_compra_producto UNIQUE (compra_id, producto_id),
  INDEX idx_linea_compra_producto (producto_id)
) ENGINE=InnoDB;

-- =============================================================================
-- 8. MOVIMIENTO_STOCK — el "libro mayor" de las existencias
-- producto.stock responde "¿cuánto hay?"; esta tabla responde "¿cómo se llegó
-- a ese número?". Es lo que hace auditable al sistema.
-- =============================================================================
CREATE TABLE movimiento_stock (
  id               INT AUTO_INCREMENT PRIMARY KEY,
  producto_id      INT           NOT NULL,
  tipo             VARCHAR(10)   NOT NULL,  -- INGRESO / EGRESO / AJUSTE
  -- VENTA / COMPRA / ANULACION / AJUSTE_MANUAL (VARCHAR(15): no inventar más largos).
  -- ANULACION vale para ventas y compras; se distingue por venta_id / compra_id.
  origen           VARCHAR(15)   NOT NULL,
  -- Siempre positiva: el signo lo determina `tipo`.
  cantidad         DECIMAL(12,2) NOT NULL,
  -- Foto del stock después de aplicar este movimiento.
  stock_resultante DECIMAL(12,2) NOT NULL,
  venta_id         INT,
  compra_id        INT,
  motivo           VARCHAR(255),
  fecha            DATETIME      NOT NULL,

  CONSTRAINT fk_movimiento_producto
    FOREIGN KEY (producto_id) REFERENCES producto(id)
    ON DELETE RESTRICT,
  CONSTRAINT fk_movimiento_venta
    FOREIGN KEY (venta_id) REFERENCES venta(id)
    ON DELETE SET NULL,
  CONSTRAINT fk_movimiento_compra
    FOREIGN KEY (compra_id) REFERENCES compra(id)
    ON DELETE SET NULL,

  CONSTRAINT chk_movimiento_cantidad CHECK (cantidad > 0),
  CONSTRAINT chk_movimiento_tipo CHECK (tipo IN ('INGRESO','EGRESO','AJUSTE')),

  INDEX idx_movimiento_producto_fecha (producto_id, fecha)
) ENGINE=InnoDB;

-- =============================================================================
-- 9. DATOS DE PRUEBA
-- =============================================================================

INSERT INTO producto
  (codigo, nombre, descripcion, unidad, precio, stock, stock_minimo, activo, creado_en, actualizado_en)
VALUES
  ('PRD-001', 'Chapa galvanizada 1x2m',  'Espesor 0.9mm',       'UNIDAD', 18500.00, 120, 20, TRUE, NOW(), NOW()),
  ('PRD-002', 'Perfil C 100x50',         'Barra de 6 metros',   'METRO',   9750.50, 300, 50, TRUE, NOW(), NOW()),
  ('PRD-003', 'Tornillo autoperforante', 'Caja x 500 unidades', 'CAJA',    4200.00,  45, 10, TRUE, NOW(), NOW()),
  ('PRD-004', 'Electrodo 2.5mm',         'Caja x 5kg',          'KG',     15300.00,   8, 15, TRUE, NOW(), NOW()),
  ('PRD-005', 'Pintura antióxido 4L',    'Color gris',          'LITRO',  22900.00,  60, 12, TRUE, NOW(), NOW());

INSERT INTO cliente
  (razon_social, documento, email, telefono, direccion, activo, creado_en, actualizado_en)
VALUES
  ('Metalúrgica del Litoral S.A.', '30-71234567-8', 'compras@metlitoral.com.ar', '342-4567890', 'Ruta 168 km 4, Santa Fe', TRUE, NOW(), NOW()),
  ('Distribuidora Santa Fe SRL',   '30-70987654-3', 'ventas@distsf.com.ar',      '342-4112233', 'Av. Freyre 2200, Santa Fe', TRUE, NOW(), NOW()),
  ('Juan Pérez',                   '20-34567890-1', 'jperez@mail.com',           '342-5556677', NULL, TRUE, NOW(), NOW());

INSERT INTO proveedor
  (razon_social, cuit, email, telefono, direccion, activo, creado_en, actualizado_en)
VALUES
  ('Aceros del Paraná S.A.',          '30-68123456-7', 'pedidos@acerosparana.com.ar',  '343-4223344', 'Parque Industrial, Paraná', TRUE, NOW(), NOW()),
  ('Insumos Industriales Rosario SRL', '30-70555123-4', 'compras@insumosrosario.com.ar', '341-4778899', 'Av. Circunvalación 1500, Rosario', TRUE, NOW(), NOW());

-- =============================================================================
-- 10. USUARIOS, ROLES Y SEGURIDAD
-- =============================================================================

-- -----------------------------------------------------------------------------
-- rol — los permisos se asignan al rol, no a cada persona.
-- Cambiar lo que puede hacer un puesto no obliga a modificar usuario por usuario.
-- -----------------------------------------------------------------------------
CREATE TABLE rol (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  nombre      VARCHAR(50)  NOT NULL UNIQUE,
  descripcion VARCHAR(200)
) ENGINE=InnoDB;

-- -----------------------------------------------------------------------------
-- usuario
-- -----------------------------------------------------------------------------
CREATE TABLE usuario (
  id       INT AUTO_INCREMENT PRIMARY KEY,
  nombre   VARCHAR(100) NOT NULL,
  -- El email es el usuario de ingreso: por eso es único y obligatorio.
  email    VARCHAR(150) NOT NULL UNIQUE,

  -- NUNCA se guarda la contraseña en texto plano, solo su hash.
  -- 255 caracteres porque el hash incluye método, parámetros, salt y digest:
  --   scrypt:32768:8:1$Hv5qqrgxQbfp7ezp$9b7a5c8eae4...
  -- Dimensionar este campo con el largo de una contraseña es un error clásico:
  -- el hash se trunca y nadie puede volver a entrar.
  contrasena_hash VARCHAR(255) NOT NULL,

  rol_id   INT     NOT NULL,
  activo   BOOLEAN NOT NULL DEFAULT TRUE,

  fecha_alta    DATETIME NOT NULL,
  ultimo_acceso DATETIME NULL,

  -- Defensa contra fuerza bruta: 5 fallos seguidos bloquean la cuenta 15 min.
  intentos_fallidos INT      NOT NULL DEFAULT 0,
  bloqueado_hasta   DATETIME NULL,

  -- Las contraseñas que asigna un administrador son provisorias: el dueño de
  -- la cuenta está obligado a cambiarlas en su primer ingreso.
  debe_cambiar_contrasena BOOLEAN NOT NULL DEFAULT FALSE,

  CONSTRAINT fk_usuario_rol
    FOREIGN KEY (rol_id) REFERENCES rol(id)
    ON DELETE RESTRICT,

  INDEX idx_usuario_activo (activo),
  INDEX idx_usuario_rol (rol_id)
) ENGINE=InnoDB;

-- -----------------------------------------------------------------------------
-- intento_acceso — auditoría: todo intento de ingreso queda asentado.
-- Se guarda el email tecleado y no el usuario: los intentos contra cuentas
-- inexistentes son los que delatan un ataque automatizado.
-- -----------------------------------------------------------------------------
CREATE TABLE intento_acceso (
  id           INT AUTO_INCREMENT PRIMARY KEY,
  email        VARCHAR(150) NOT NULL,
  exitoso      BOOLEAN      NOT NULL,
  -- CONTRASENA / INEXISTENTE / INACTIVO / BLOQUEADO
  motivo       VARCHAR(30),
  direccion_ip VARCHAR(45),
  fecha        DATETIME     NOT NULL,

  INDEX idx_intento_email_fecha (email, fecha),
  INDEX idx_intento_exitoso (exitoso)
) ENGINE=InnoDB;

-- -----------------------------------------------------------------------------
-- solicitud_restablecimiento — pedidos de recuperación de contraseña.
-- Sin servidor de correo, el circuito es el de un ERP interno: la persona pide
-- el restablecimiento, un administrador le asigna una provisoria y se la
-- entrega fuera del sistema. Esa provisoria nace marcada para cambio
-- obligatorio, así el administrador no conoce la contraseña definitiva.
-- -----------------------------------------------------------------------------
CREATE TABLE solicitud_restablecimiento (
  id              INT AUTO_INCREMENT PRIMARY KEY,
  email           VARCHAR(150) NOT NULL,
  usuario_id      INT          NULL,
  fecha           DATETIME     NOT NULL,
  atendida        BOOLEAN      NOT NULL DEFAULT FALSE,
  atendida_en     DATETIME     NULL,
  atendida_por_id INT          NULL,

  CONSTRAINT fk_solicitud_usuario
    FOREIGN KEY (usuario_id) REFERENCES usuario(id)
    ON DELETE SET NULL,
  CONSTRAINT fk_solicitud_atendida_por
    FOREIGN KEY (atendida_por_id) REFERENCES usuario(id)
    ON DELETE SET NULL,

  INDEX idx_solicitud_atendida (atendida, fecha)
) ENGINE=InnoDB;

-- -----------------------------------------------------------------------------
-- Roles iniciales
-- -----------------------------------------------------------------------------
INSERT INTO rol (nombre, descripcion) VALUES
  ('ADMINISTRADOR', 'Acceso total, incluida la administración de usuarios'),
  ('VENDEDOR',      'Registra ventas y gestiona clientes'),
  ('COMPRADOR',     'Gestiona productos y repone stock');

-- -----------------------------------------------------------------------------
-- IMPORTANTE: los usuarios NO se cargan desde SQL.
--
-- Para insertarlos acá habría que escribir el hash de la contraseña a mano, y
-- ese hash lo calcula la aplicación con scrypt (un algoritmo con salt aleatorio
-- que no se puede reproducir con una función de MariaDB).
--
-- Los usuarios se crean con:   python semillas.py
-- -----------------------------------------------------------------------------

-- =============================================================================
-- 11. SUGERENCIA_REPOSICION — la IA sugiere, la persona confirma
--
-- Propuesta de compra calculada por el sistema (modelo estadístico en Python;
-- el modelo de lenguaje, si hay, solo redacta la explicación). NUNCA toca stock:
-- aceptar crea una compra en BORRADOR que se revisa y confirma en Compras.
-- Guarda una FOTO de las entradas del cálculo para poder auditar cada número.
-- aceptada: NULL = pendiente · TRUE = aceptada (compra_id) · FALSE = rechazada.
-- =============================================================================
CREATE TABLE sugerencia_reposicion (
  id                  INT AUTO_INCREMENT PRIMARY KEY,
  producto_id         INT           NOT NULL,
  fecha_calculo       DATETIME      NOT NULL,

  -- Foto de las entradas
  dias_analizados     INT           NOT NULL,
  demanda_diaria      DECIMAL(12,2) NOT NULL,   -- media diaria
  desvio_diario       DECIMAL(12,2) NOT NULL,   -- desvío muestral (n-1)
  demora_dias         INT           NOT NULL,   -- L
  horizonte_dias      INT           NOT NULL,   -- T
  nivel_servicio      DECIMAL(12,2) NOT NULL,
  z                   DECIMAL(12,2) NOT NULL,
  stock_al_calcular   DECIMAL(12,2) NOT NULL,

  -- Resultados
  stock_seguridad     DECIMAL(12,2) NOT NULL,
  punto_reposicion    DECIMAL(12,2) NOT NULL,
  cantidad_sugerida   DECIMAL(12,2) NOT NULL,
  dias_hasta_quiebre  DECIMAL(12,2) NOT NULL,

  metodo              VARCHAR(120)  NOT NULL,
  explicacion         TEXT          NOT NULL,
  origen_explicacion  VARCHAR(10)   NOT NULL,   -- LLM | PLANTILLA

  -- Decisión humana
  aceptada            BOOLEAN       NULL,
  resuelta_en         DATETIME      NULL,
  resuelta_por_id     INT           NULL,
  compra_id           INT           NULL,

  CONSTRAINT fk_sugerencia_producto FOREIGN KEY (producto_id)
    REFERENCES producto (id),
  CONSTRAINT fk_sugerencia_usuario FOREIGN KEY (resuelta_por_id)
    REFERENCES usuario (id) ON DELETE SET NULL,
  CONSTRAINT fk_sugerencia_compra FOREIGN KEY (compra_id)
    REFERENCES compra (id) ON DELETE SET NULL,
  CONSTRAINT chk_sugerencia_origen   CHECK (origen_explicacion IN ('LLM','PLANTILLA')),
  CONSTRAINT chk_sugerencia_cantidad CHECK (cantidad_sugerida >= 0),

  INDEX idx_sugerencia_producto_fecha (producto_id, fecha_calculo)
) ENGINE=InnoDB;


-- =============================================================================
-- 12. CONSULTAS DE VERIFICACIÓN DE SEGURIDAD
-- =============================================================================

-- Ninguna contraseña debe verse en texto plano: todas empiezan con "scrypt:"
-- y tienen un salt distinto.
-- SELECT email, LEFT(contrasena_hash, 45) AS hash, LENGTH(contrasena_hash) AS largo
--   FROM usuario;

-- Últimos intentos de ingreso, con su motivo de rechazo y la IP de origen.
-- SELECT fecha, email, exitoso, motivo, direccion_ip
--   FROM intento_acceso ORDER BY id DESC LIMIT 20;

-- Cuentas bloqueadas en este momento por intentos fallidos.
-- SELECT email, intentos_fallidos, bloqueado_hasta
--   FROM usuario WHERE bloqueado_hasta > NOW();

-- Emails que acumulan fallos: posible ataque de fuerza bruta.
-- SELECT email, COUNT(*) AS fallos, MAX(fecha) AS ultimo
--   FROM intento_acceso WHERE exitoso = FALSE
--  GROUP BY email HAVING fallos >= 5 ORDER BY fallos DESC;

-- =============================================================================
-- 13. CONSULTAS DE VERIFICACIÓN
-- =============================================================================

-- Catálogo cargado
SELECT codigo, nombre, precio, stock, stock_minimo FROM producto ORDER BY codigo;

-- Productos que necesitan reposición (PRD-004 debería aparecer: 8 <= 15)
SELECT codigo, nombre, stock, stock_minimo, (stock_minimo - stock) AS faltante
  FROM producto
 WHERE activo = TRUE AND stock <= stock_minimo;

-- Clientes activos
SELECT razon_social, documento, email FROM cliente WHERE activo = TRUE;

-- Proveedores activos
SELECT razon_social, cuit, email FROM proveedor WHERE activo = TRUE;

-- Costo vigente de cada producto (NULL = todavía no se compró)
SELECT codigo, nombre, costo, precio FROM producto ORDER BY codigo;

-- Sugerencias de reposición: la más reciente de cada producto, la más urgente primero.
SELECT p.codigo, s.stock_al_calcular AS stock, s.punto_reposicion AS rop,
       s.cantidad_sugerida AS comprar, s.dias_hasta_quiebre AS dias,
       s.origen_explicacion AS origen,
       CASE WHEN s.aceptada IS NULL THEN 'PENDIENTE'
            WHEN s.aceptada THEN 'ACEPTADA' ELSE 'RECHAZADA' END AS estado
  FROM sugerencia_reposicion s
  JOIN producto p ON p.id = s.producto_id
 WHERE s.id IN (SELECT MAX(id) FROM sugerencia_reposicion GROUP BY producto_id)
 ORDER BY s.dias_hasta_quiebre;
