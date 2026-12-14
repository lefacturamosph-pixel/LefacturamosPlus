---
name: lefacturamos-security-audit
description: >-
  Auditoría de seguridad para LefacturamosApp: detección de secretos/API keys,
  autenticación JWT, inyección SQL, path traversal, CORS, XSS en el portal web,
  credenciales de correo/Google Drive y fuga de datos sensibles de clientes en
  Git o compilaciones. Usar antes de desplegar o al revisar seguridad.
---

# Auditoría de Seguridad — LefacturamosApp

Checklist adaptado de `affaan-m/ECC` (`security-review`) para proteger datos financieros y personales de copropiedades (cartera, recibos, pagos, correos, DBFs, PDFs) y las credenciales del sistema.

## Superficies Críticas en Este Proyecto

1. **Secretos y Credenciales**:
   - API keys de IA (Gemini / OpenAI / otros), contraseñas SMTP (`gestor_correos/`), tokens OAuth (`credentials.json`, `token*.json`), `.env`, `.jwt_secret_key`.
   - Verificar que no existan secretos hardcodeados en `.py`, `.js`, `.html`, `.bat`, `.yml` ni en el historial/índice de Git (`git ls-files`).
   - Verificar que `.gitignore` cubra `.env`, `credentials.json`, `token*.json`, `.jwt_secret_key`, bases de datos locales (`*.db`, `*.DBF`) y datos de clientes.

2. **Autenticación y Autorización (`lefacturamos_backend.py`, `lefacturamos_db.py`)**:
   - Contraseñas almacenadas con hash fuerte y sal (bcrypt/scrypt/PBKDF2), nunca texto plano ni MD5/SHA1 simple.
   - Clave JWT cargada desde variable de entorno segura (sin fallback débil hardcodeado en producción) y con expiración definida.
   - Aislamiento por copropiedad/edificio (IDOR): verificar que un usuario/administrador autenticado de un edificio no pueda consultar, editar o descargar datos/PDFs de otro edificio cambiando el `edificio_id` o `unidad`.
   - Endpoints administrativos y de sincronización protegidos con autenticación y verificación de rol.

3. **Inyección SQL y de Comandos**:
   - En `lefacturamos_db.py` y consultas `sqlite3`: todas las variables deben ir por parámetros (`?`), jamás por f-strings o concatenación `+`.
   - En `subprocess.run` / `os.system`: evitar `shell=True` con entradas externas o nombres de archivo no saneados.

4. **Path Traversal y Subida/Descarga de Archivos**:
   - En descargas de PDFs, históricos, Excel o archivos DBF desde endpoints HTTP: validar con `Path.resolve()` que la ruta resultante permanezca estrictamente dentro del directorio permitido (rechazar `..`, rutas absolutas y separadores arbitrarios).
   - Limitar tamaño y extensión de archivos subidos.

5. **Seguridad Web / Portal (`www/`, `portal_lefacturamos_com/`, `kitchen_designer_ai/`)**:
   - **CORS**: evitar `allow_origins=["*"]` combinado con `allow_credentials=True` en producción.
   - **XSS**: revisar usos de `innerHTML`, `insertAdjacentHTML` o `document.write` con datos dinámicos provenientes de JSON/DBF/usuarios (nombres de propietarios, conceptos, notas).
   - **Datos expuestos estáticamente**: confirmar que `www/` o `portal_lefacturamos_com/data/` no expongan datos privados sin control de acceso si el portal es público.

6. **Manejo de Errores y Logs**:
   - No devolver `traceback` ni detalles internos de rutas/SQL al cliente HTTP en errores 500.
   - No imprimir contraseñas, tokens o claves en consola ni logs.

## Clasificación de Riesgo

- **CRÍTICO**: Secreto activo expuesto en código/Git, bypass de autenticación, IDOR entre edificios, inyección SQL/comandos, path traversal explotable.
- **ALTO**: Contraseñas sin hash fuerte, CORS inseguro con credenciales, XSS almacenado/reflejado, datos privados en carpetas públicas o versionadas en Git.
- **MEDIO**: Falta de rate-limiting en login, mensajes de error verbosos, dependencias con vulnerabilidades conocidas, archivos sensibles sin ignorar en `.gitignore`.
- **BAJO**: Endurecimiento defensivo (headers de seguridad HTTP, validación más estricta de tipos).
