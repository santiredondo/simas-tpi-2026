"""Validación de los datos que llegan de los formularios.

Un formulario HTML manda todo como texto. Acá se convierte a los tipos reales y
se verifica que tenga sentido, ANTES de tocar la base. Devuelve los errores por
campo para poder mostrarlos al lado de cada input.
"""

from decimal import Decimal, InvalidOperation

from erp.modelos import UNIDADES

CODIGO_MAX = 30
NOMBRE_MAX = 150
DESCRIPCION_MAX = 1000


def _a_decimal(valor: str | None, campo: str, errores: dict[str, str]) -> Decimal | None:
    """Convierte un texto a Decimal, o anota el error y devuelve None."""
    if valor is None or valor.strip() == "":
        errores[campo] = "Este campo es obligatorio"
        return None

    try:
        return Decimal(valor.replace(",", "."))
    except InvalidOperation:
        errores[campo] = "Tiene que ser un número"
        return None


def validar_producto(formulario) -> tuple[dict, dict[str, str]]:
    """Valida el formulario de producto.

    Devuelve (datos_limpios, errores). Si `errores` está vacío, los datos se
    pueden guardar tal cual.
    """
    errores: dict[str, str] = {}

    codigo = (formulario.get("codigo") or "").strip().upper()
    nombre = (formulario.get("nombre") or "").strip()
    descripcion = (formulario.get("descripcion") or "").strip()
    unidad = (formulario.get("unidad") or "").strip().upper()

    # --- Código ---
    if not codigo:
        errores["codigo"] = "El código es obligatorio"
    elif len(codigo) > CODIGO_MAX:
        errores["codigo"] = f"No puede superar los {CODIGO_MAX} caracteres"
    elif " " in codigo:
        errores["codigo"] = "El código no puede tener espacios"

    # --- Nombre ---
    if len(nombre) < 2:
        errores["nombre"] = "El nombre debe tener al menos 2 caracteres"
    elif len(nombre) > NOMBRE_MAX:
        errores["nombre"] = f"No puede superar los {NOMBRE_MAX} caracteres"

    # --- Descripción ---
    if len(descripcion) > DESCRIPCION_MAX:
        errores["descripcion"] = f"No puede superar los {DESCRIPCION_MAX} caracteres"

    # --- Unidad ---
    if unidad not in UNIDADES:
        errores["unidad"] = "Elegí una unidad de medida válida"

    # --- Números ---
    precio = _a_decimal(formulario.get("precio"), "precio", errores)
    if precio is not None and precio <= 0:
        errores["precio"] = "El precio debe ser mayor a 0"

    stock = _a_decimal(formulario.get("stock"), "stock", errores)
    if stock is not None and stock < 0:
        errores["stock"] = "El stock no puede ser negativo"

    stock_minimo = _a_decimal(formulario.get("stock_minimo"), "stock_minimo", errores)
    if stock_minimo is not None and stock_minimo < 0:
        errores["stock_minimo"] = "El stock mínimo no puede ser negativo"

    # Demora del proveedor en días (la usa la sugerencia de reposición). Si el
    # campo ni viene en el formulario se asume el valor por defecto de la base (7).
    demora = 7
    if "demora_reposicion_dias" in formulario:
        texto_demora = (formulario.get("demora_reposicion_dias") or "").strip()
        if not texto_demora.isdigit() or int(texto_demora) < 1 or int(texto_demora) > 365:
            errores["demora_reposicion_dias"] = "Ingresá una cantidad entera de días entre 1 y 365"
        else:
            demora = int(texto_demora)

    datos = {
        "codigo": codigo,
        "nombre": nombre,
        "descripcion": descripcion or None,
        "unidad": unidad,
        "precio": precio,
        "stock": stock,
        "stock_minimo": stock_minimo,
        "demora_reposicion_dias": demora,
    }

    return datos, errores


RAZON_SOCIAL_MAX = 150
DOCUMENTO_MAX = 20
EMAIL_MAX = 150


def validar_cliente(formulario) -> tuple[dict, dict[str, str]]:
    """Valida el formulario de cliente.

    Devuelve (datos_limpios, errores), igual que `validar_producto`.
    """
    errores: dict[str, str] = {}

    razon_social = (formulario.get("razon_social") or "").strip()
    documento = (formulario.get("documento") or "").strip()
    email = (formulario.get("email") or "").strip()
    telefono = (formulario.get("telefono") or "").strip()
    direccion = (formulario.get("direccion") or "").strip()

    # --- Razón social: lo único realmente obligatorio ---
    if len(razon_social) < 2:
        errores["razon_social"] = "Debe tener al menos 2 caracteres"
    elif len(razon_social) > RAZON_SOCIAL_MAX:
        errores["razon_social"] = f"No puede superar los {RAZON_SOCIAL_MAX} caracteres"

    # --- Documento: opcional, pero si viene tiene que ser plausible ---
    if documento:
        if len(documento) > DOCUMENTO_MAX:
            errores["documento"] = f"No puede superar los {DOCUMENTO_MAX} caracteres"
        elif not all(caracter.isdigit() or caracter == "-" for caracter in documento):
            errores["documento"] = "Solo números y guiones (ej: 30-71234567-8)"

    # --- Email: validación mínima, sin pretender cubrir el RFC entero ---
    if email:
        if len(email) > EMAIL_MAX:
            errores["email"] = f"No puede superar los {EMAIL_MAX} caracteres"
        elif "@" not in email or "." not in email.split("@")[-1]:
            errores["email"] = "No parece una dirección de correo válida"

    datos = {
        "razon_social": razon_social,
        "documento": documento or None,
        "email": email or None,
        "telefono": telefono or None,
        "direccion": direccion or None,
    }

    return datos, errores


def validar_proveedor(formulario) -> tuple[dict, dict[str, str]]:
    """Valida el formulario de proveedor (espejo de `validar_cliente`).

    El CUIT es opcional, pero si viene tiene que ser plausible. Que no se
    repita lo controla la vista, porque requiere consultar la base.
    """
    errores: dict[str, str] = {}

    razon_social = (formulario.get("razon_social") or "").strip()
    cuit = (formulario.get("cuit") or "").strip()
    email = (formulario.get("email") or "").strip()
    telefono = (formulario.get("telefono") or "").strip()
    direccion = (formulario.get("direccion") or "").strip()

    if len(razon_social) < 2:
        errores["razon_social"] = "Debe tener al menos 2 caracteres"
    elif len(razon_social) > RAZON_SOCIAL_MAX:
        errores["razon_social"] = f"No puede superar los {RAZON_SOCIAL_MAX} caracteres"

    if cuit:
        if len(cuit) > DOCUMENTO_MAX:
            errores["cuit"] = f"No puede superar los {DOCUMENTO_MAX} caracteres"
        elif not all(caracter.isdigit() or caracter == "-" for caracter in cuit):
            errores["cuit"] = "Solo números y guiones (ej: 30-71234567-8)"

    if email:
        if len(email) > EMAIL_MAX:
            errores["email"] = f"No puede superar los {EMAIL_MAX} caracteres"
        elif "@" not in email or "." not in email.split("@")[-1]:
            errores["email"] = "No parece una dirección de correo válida"

    datos = {
        "razon_social": razon_social,
        # Vacío se guarda como NULL, no como "": dos "" chocarían con el UNIQUE.
        "cuit": cuit or None,
        "email": email or None,
        "telefono": telefono or None,
        "direccion": direccion or None,
    }

    return datos, errores


NOMBRE_USUARIO_MAX = 100


def validar_usuario(formulario, es_alta: bool = True) -> tuple[dict, dict[str, str]]:
    """Valida el formulario de usuario.

    En el alta la contraseña es obligatoria. Al editar es opcional: si se deja
    vacía, se conserva la que ya tenía (no se la puede "leer" para precargarla,
    porque solo existe su hash).
    """
    from erp.seguridad import LARGO_MINIMO_CONTRASENA

    errores: dict[str, str] = {}

    nombre = (formulario.get("nombre") or "").strip()
    email = (formulario.get("email") or "").strip().lower()
    contrasena = formulario.get("contrasena") or ""
    repetir = formulario.get("repetir_contrasena") or ""
    rol_id = (formulario.get("rol_id") or "").strip()

    # --- Nombre ---
    if len(nombre) < 2:
        errores["nombre"] = "El nombre debe tener al menos 2 caracteres"
    elif len(nombre) > NOMBRE_USUARIO_MAX:
        errores["nombre"] = f"No puede superar los {NOMBRE_USUARIO_MAX} caracteres"

    # --- Email: es el usuario de ingreso, así que acá sí es obligatorio ---
    if not email:
        errores["email"] = "El email es obligatorio"
    elif "@" not in email or "." not in email.split("@")[-1]:
        errores["email"] = "No parece una dirección de correo válida"
    elif len(email) > EMAIL_MAX:
        errores["email"] = f"No puede superar los {EMAIL_MAX} caracteres"

    # --- Rol ---
    if not rol_id.isdigit():
        errores["rol_id"] = "Elegí un rol"

    # --- Contraseña ---
    if es_alta or contrasena or repetir:
        if len(contrasena) < LARGO_MINIMO_CONTRASENA:
            errores["contrasena"] = (
                f"Debe tener al menos {LARGO_MINIMO_CONTRASENA} caracteres"
            )
        elif contrasena != repetir:
            errores["repetir_contrasena"] = "Las contraseñas no coinciden"

    datos = {
        "nombre": nombre,
        "email": email,
        "rol_id": int(rol_id) if rol_id.isdigit() else None,
        # Se devuelve en texto plano solo para hashearla de inmediato en la
        # vista; nunca se guarda ni se registra así.
        "contrasena": contrasena,
    }

    return datos, errores
