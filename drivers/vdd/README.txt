Virtual Display Driver (VDD) setup
==================================

This folder is used by vdd_manager.py to attach a second (extended) monitor
on the sender laptop. Place one of the supported helpers here:

  - Parsec VDD installer (parsec-vdd*.exe)  -> https://github.com/parsec-cloud/parsec-vdd/releases
  - Virtual Display Driver control exe (VirtualDisplayDriverControl.exe)
  - devcon.exe / nefconw.exe

If no helper is present, the app logs setup instructions and offers an
"Install / Setup Virtual Display" button that opens the Parsec VDD release
page (or runs an installer found here with UAC elevation).
