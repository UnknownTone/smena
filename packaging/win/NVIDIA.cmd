@echo off
chcp 65001 >nul
rem SMENA: рисовать на видеокарте NVIDIA, а не на встроенной (то же, что «Параметры - Графика - Высокая производительность»).
rem Запустить один раз из папки с SMENA.exe. Отменить: Параметры Windows - Дисплей - Графика.
reg add "HKCU\Software\Microsoft\DirectX\UserGpuPreferences" /v "%~dp0SMENA.exe" /t REG_SZ /d "GpuPreference=2;" /f
echo.
echo SMENA.exe будет рисовать на NVIDIA. Проверка: вкладка ВЫВОД, строка GL_RENDERER.
pause
