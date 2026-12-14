---
name: lefacturamos-prebuild-verify
description: >-
  Verificación integral previa a compilar ejecutables (.exe con PyInstaller),
  APK de Android (Capacitor/Gradle) o desplegar el portal/backend de
  LefacturamosApp. Usar antes de generar builds, publicar cambios o cerrar un
  bloque de trabajo.
---

# Verificación Previa a Compilación y Despliegue — LefacturamosApp

Checklist en 6 fases adaptado de `affaan-m/ECC` (`verification-loop`) para el entorno Windows PowerShell + Python + PyInstaller + Capacitor/Web de `LefacturamosApp`.

## Cuándo Usar

- Antes de compilar un `.exe` (`Creador_Edificio_DBPlus.spec`, `Extractor_Historico_Lefacturamos.spec`, `Lefacturamos_Conciliacion_Cartera.spec`, `KitchenAI_Studio.spec`, `PrevisualAI_Studio.spec`).
- Antes de compilar el APK (`build_apk.bat` / `android/`).
- Antes de subir cambios a GitHub (`subir_a_github.bat`) o desplegar el backend en Render (`render.yaml`, `Dockerfile`, `Procfile`).

## Las 6 Fases de Verificación

### Fase 1: Sintaxis e Imports (Python y JS)
1. Compilar bytecode de todos los `.py` activos (excluyendo `build/`, `dist/`, `Lib/`, `android/`):
   ```powershell
   Get-ChildItem -Recurse -Filter *.py | Where-Object { $_.FullName -notmatch '\\(build|dist|Lib|android|__pycache__|backup_email_exes)\\' } | ForEach-Object { python -m py_compile $_.FullName }
   ```
2. Verificar sintaxis JavaScript (si `node` está disponible) en `www/app.js`, `portal_lefacturamos_com/www/app.js` y `kitchen_designer_ai/*.js`:
   ```powershell
   node --check www/app.js
   ```
3. Si hay error de sintaxis, **DETENER** y corregir antes de continuar.

### Fase 2: Consistencia de Dependencias y Specs de Compilación
- Revisar `requirements.txt` frente a los imports reales del backend (`lefacturamos_backend.py`, `lefacturamos_drive_service.py`, `lefacturamos_pdf_generator.py`, `historico_service.py`, `dbplus_service.py`) para asegurar que el despliegue en Render/Docker no falle por `ModuleNotFoundError`.
- Revisar cada `.spec` de PyInstaller: verificar que `datas`, `hiddenimports` y la ruta del script de entrada existan y que no empaquete accidentalmente `.env`, `credentials.json` ni `lefacturamos.db`.
- Si se toca el portal web (`www/`), verificar sincronización con `portal_lefacturamos_com/www/` y `capacitor.config.json`.

### Fase 3: Pruebas Automatizadas y Smoke Tests
- Ejecutar la suite existente si aplica (en modo seguro, sin sobrescribir datos de producción):
  - Revisar `test_lefacturamos.py` antes de correrlo para confirmar si requiere servidor activo o base local.
- Para cada módulo modificado, validar al menos un import limpio (`python -c "import ..."` sin efectos secundarios) o prueba unitaria aislada.

### Fase 4: Chequeo de Seguridad Rápido
- Ejecutar la checklist de `lefacturamos-security-audit` sobre archivos modificados:
  - Sin API keys, contraseñas SMTP, tokens JWT ni rutas privadas hardcodeadas.
  - Sin archivos sensibles (`credentials.json`, `.env`, `.jwt_secret_key`, `*.DBF` de clientes) rastreados por Git ni incluidos en `dist/` o `www/`.

### Fase 5: Revisión de Diff y Artefactos Temporales
```powershell
git status -s
git diff --stat
```
- Confirmar que no queden logs de crash (`hs_err_pid*.log`), archivos temporales (`scratch_*.txt`), ni binarios `.exe`/`.apk` sin intención de versionar.

### Fase 6: Reporte de Verificación

Emitir siempre un resumen `PASS / WARN / FAIL`:

```text
REPORTE PRE-COMPILACIÓN — LEFACTURAMOSAPP
=========================================
Sintaxis Python/JS : [PASS/FAIL]
Dependencias/Specs : [PASS/WARN/FAIL]
Pruebas/Smoke      : [PASS/WARN/FAIL/NO EJECUTADO]
Seguridad básica   : [PASS/WARN/FAIL]
Higiene Git/Diff   : [PASS/WARN/FAIL]

Veredicto          : [LISTO / NO LISTO] para compilar o subir
Bloqueantes        :
1. ...
```
