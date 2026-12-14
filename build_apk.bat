@echo off
if exist "%USERPROFILE%\.jdks\jbr-21.0.11\bin\java.exe" (
    set "JAVA_HOME=%USERPROFILE%\.jdks\jbr-21.0.11"
) else (
    set "JAVA_HOME=C:\Program Files\Android\Android Studio\jbr"
)
set "PATH=%JAVA_HOME%\bin;%PATH%"
cd /d "%~dp0"
echo Sincronizando archivos web a Android...
if not exist "android\app\src\main\assets\public" mkdir "android\app\src\main\assets\public"
if not exist "android\app\src\lfstandard\assets\public" mkdir "android\app\src\lfstandard\assets\public"
if not exist "android\app\src\lfplus\assets\public" mkdir "android\app\src\lfplus\assets\public"
xcopy /s /e /y "www\*" "android\app\src\main\assets\public\" >nul

echo Generando manifiestos de edicion (Lefacturamos vs LefacturamosPlus)...
python -c "from pathlib import Path; h = Path('www/index.html').read_text(encoding='utf-8'); Path('android/app/src/lfstandard/assets/public/index.html').write_text(h.replace('<head>', '<head>\n  <meta name=\"lefacturamos-edition\" content=\"standard\" />', 1), encoding='utf-8'); Path('android/app/src/lfplus/assets/public/index.html').write_text(h.replace('<head>', '<head>\n  <meta name=\"lefacturamos-edition\" content=\"plus\" />', 1), encoding='utf-8')"
if errorlevel 1 (
    echo ERROR generando index.html por edicion
    exit /b 1
)

cd android
call gradlew.bat --stop
call gradlew.bat :app:assembleLfstandardDebug :app:assembleLfplusDebug --no-daemon
if errorlevel 1 (
    cd ..
    echo APK BUILD FAILED ^(Gradle devolvio error^)
    exit /b 1
)
cd ..
if exist "android\app\build\outputs\apk\lfstandard\debug\app-lfstandard-debug.apk" (
    copy /y "android\app\build\outputs\apk\lfstandard\debug\app-lfstandard-debug.apk" "LEFACTURAMOS.apk" >nul
) else (
    echo APK STANDARD BUILD FAILED
    exit /b 1
)
if exist "android\app\build\outputs\apk\lfplus\debug\app-lfplus-debug.apk" (
    copy /y "android\app\build\outputs\apk\lfplus\debug\app-lfplus-debug.apk" "LEFACTURAMOSPlus.apk" >nul
) else (
    echo APK PLUS BUILD FAILED
    exit /b 1
)
if exist "LEFACTURAMOS_Android_v4.apk" del /f /q "LEFACTURAMOS_Android_v4.apk"
echo APKS COMPILED SUCCESSFULLY: LEFACTURAMOS.apk y LEFACTURAMOSPlus.apk
