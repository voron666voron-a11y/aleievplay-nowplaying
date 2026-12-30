@echo off
pip install -r requirements.txt pyinstaller
pyinstaller --onefile --noconsole --name AleievPlayNowPlaying --collect-all customtkinter --collect-all pystray app.pyw
echo Готово: dist\AleievPlayNowPlaying.exe
pause
