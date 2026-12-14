---
name: lefacturamos-python-review
description: >-
  Revisión de calidad, estabilidad y buenas prácticas en los programas Python de
  LefacturamosApp (FastAPI, Flet, Tkinter, DBF/Excel, PDF, Google Drive, correo
  y PyInstaller). Usar al modificar módulos .py o al auditar bugs y deuda técnica.
---

# Revisión de Código Python — LefacturamosApp

Checklist adaptado de `affaan-m/ECC` (`python-reviewer`) para los programas de este repositorio: backend FastAPI (`lefacturamos_backend.py`, `lefacturamos_db.py`, `historico_service.py`), automatización (`automator_facturacion.py`, `app_auto_facturacion.py`), apps de escritorio (`app_flet.py`, `creador_dbplus/`, `conciliador_cartera/`, `gestor_correos/`, `extractor_historico_gui.py`) y `kitchen_designer_ai/`.

## Procedimiento de Revisión

1. **Identificar alcance**: revisar `git status -s` y `git diff -- "*.py"` (o todos los `.py` del módulo solicitado).
2. **Chequeo de sintaxis y compilación**:
   ```powershell
   python -m py_compile <archivo.py>
   ```
3. **Análisis estático (si está instalado `ruff` o mediante script AST de Python)**:
   - Si existe `ruff`: `ruff check <ruta>`
   - Si no existe: inspeccionar con el módulo estándar `ast` para detectar `except:` desnudos, `except Exception: pass`, argumentos mutables por defecto, imports duplicados o sin usar, funciones gigantes (>120 líneas) y código inalcanzable.

## Prioridades de Revisión

### CRÍTICO — Correctitud, Datos Contables y Seguridad
- **Manejo de dinero y DBF/Excel**: verificar precisión numérica (evitar errores silenciosos de redondeo en saldos, intereses, cartera o pagos), cierres de archivos DBF/Excel y codificación (`latin-1` / `cp1252` / `utf-8`).
- **Excepciones silenciadas**: evitar `except:` o `except Exception: pass` en lecturas DBF, sincronización con Drive, envío de correos o escritura SQLite sin registrar el error.
- **Recursos sin cerrar**: archivos, conexiones `sqlite3`, sesiones `requests`/SMTP deben usar `with` o `try/finally`.
- **SQL e inyección de comandos**: cero f-strings en consultas SQLite y cero `shell=True` con rutas o datos de usuario.

### ALTO — Concurrencia, Rendimiento y Estabilidad GUI/API
- **FastAPI (`lefacturamos_backend.py`)**: no bloquear el event loop `async` con operaciones pesadas síncronas (Drive, lectura masiva de DBF/PDF) sin `def` síncrono o `run_in_threadpool`; validar entradas con Pydantic; proteger estado compartido en memoria con `threading.Lock`.
- **Apps GUI (Tkinter / Flet)**: no congelar la interfaz ejecutando IO de red/archivos pesados en el hilo principal; validar que rutas seleccionadas existan y manejen nombres con tildes/espacios.
- **Argumentos mutables por defecto**: nunca usar `def fn(items=[])` o `def fn(cfg={})`.
- **Rutas hardcodeadas**: evitar rutas absolutas fijas de una sola máquina (`C:\Users\CARLOS\...`) que rompen al compilar `.exe` o mover a otro PC; usar `Path(__file__).resolve().parent` o `sys._MEIPASS` para PyInstaller.

### MEDIO — Mantenibilidad
- **Funciones monolíticas**: señalar funciones >100 líneas o módulos >2.000 líneas candidatos a modularización.
- **Logging vs `print()`**: preferir `logging` en servicios y backend para trazabilidad en producción (Render / servidor local).
- **Código duplicado o scripts obsoletos**: detectar copias desincronizadas (por ejemplo, `www/app.js` vs `portal_lefacturamos_com/www/app.js`, o scripts temporales en raíz).

## Formato de Hallazgos

```text
[CRÍTICO|ALTO|MEDIO|BAJO] Título corto del problema
Archivo: ruta/al/archivo.py:línea
Impacto: Qué falla o qué riesgo genera en LefacturamosApp
Solución: Cambio concreto recomendado
```
