# Mean Well DRS Modbus Configurator

Windows GUI for reading and configuring Mean Well DRS-240/480 power supplies through an EBYTE Modbus TCP gateway.

## Defaults

- Gateway: `192.168.210.6`
- TCP port: `5023`
- DRS slave ID: `131` (`0x83`)
- Serial settings: `115200, 8N1`

The connection defaults can be changed in the application. The tool supports the DRS register map from the Mean Well DRS manual, including decoded voltage, current, temperature, ASCII identification data, status bitmasks, and generic FC03/FC04 reads.

Writing is available through FC06 and requires confirmation in the GUI. Check the DRS manual before writing any register.

## Build

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name MeanWell_DRS_Configurator drs_configurator.py
```

The executable is created in `dist/MeanWell_DRS_Configurator.exe`.
