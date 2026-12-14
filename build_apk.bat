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
xcopy /s /e /y "www\*" "android\app\src\main\assets\public\" >nul
cd android
call gradlew.bat --stop
call gradlew.bat assembleDebug --no-daemon
if errorlevel 1 (
    cd ..
    echo APK BUILD FAILED ^(Gradle devolvio error^)
    exit /b 1
)
cd ..
if exist "android\app\build\outputs\apk\debug\app-debug.apk" (
    copy /y android\app\build\outputs\apk\debug\app-debug.apk Lefacturamos.apk
    copy /y android\app\build\outputs\apk\debug\app-debug.apk LEFACTURAMOS_Android_v4.apk
    echo APK COMPILED SUCCESSFULLY COMO Lefacturamos.apk
) else (
    echo APK BUILD FAILED
    exit /b 1
)
