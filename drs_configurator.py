import socket
import struct
import threading
import tkinter as tk
from tkinter import messagebox, ttk


class ModbusError(Exception):
    pass


def crc16(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


class DrsClient:
    """Modbus TCP client for an EBYTE gateway carrying Modbus RTU."""

    def __init__(self, host, port, unit, timeout=3):
        self.host = host
        self.port = int(port)
        self.unit = int(unit)
        self.timeout = timeout
        self.transaction = 0

    def exchange(self, function, address, quantity=1, value=None):
        self.transaction = (self.transaction + 1) & 0xFFFF
        if function == 6:
            pdu = struct.pack(">BBHH", self.unit, function, address, value)
        else:
            pdu = struct.pack(">BBHH", self.unit, function, address, quantity)
        request = struct.pack(">HHH", self.transaction, 0, len(pdu)) + pdu
        with socket.create_connection((self.host, self.port), self.timeout) as sock:
            sock.settimeout(self.timeout)
            sock.sendall(request)
            header = sock.recv(8)
            if len(header) != 8:
                raise ModbusError("Nepilnīga Modbus TCP atbilde")
            _, protocol, length, unit, fn = struct.unpack(">HHHBB", header)
            body = sock.recv(max(0, length - 2))
        if protocol != 0 or unit != self.unit:
            raise ModbusError("Nederīga vārtejas atbilde")
        if fn & 0x80:
            code = body[0] if body else 0
            raise ModbusError(f"DRS Modbus kļūda 0x{code:02X}")
        if fn != function:
            raise ModbusError("Negaidīts Modbus funkcijas kods")
        return body

    def read_input(self, address, quantity=1):
        body = self.exchange(4, address, quantity)
        if not body or body[0] != quantity * 2:
            raise ModbusError("Nederīgs reģistra datu garums")
        return struct.unpack(">" + "H" * quantity, body[1:])

    def read_holding(self, address, quantity=1):
        body = self.exchange(3, address, quantity)
        if not body or body[0] != quantity * 2:
            raise ModbusError("Nederīgs reģistra datu garums")
        return struct.unpack(">" + "H" * quantity, body[1:])

    def write_register(self, address, value):
        self.exchange(6, address, value=value)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Mean Well DRS Modbus konfigurators")
        self.geometry("980x820")
        self.minsize(780, 650)
        self.host = tk.StringVar(value="192.168.210.6")
        self.port = tk.StringVar(value="5023")
        self.unit = tk.StringVar(value="131")
        self.interval = tk.StringVar(value="5")
        self.advanced_function = tk.StringVar(value="04")
        self.advanced_address = tk.StringVar(value="0060")
        self.advanced_quantity = tk.StringVar(value="1")
        self.advanced_value = tk.StringVar(value="")
        self.advanced_result = tk.StringVar(value="-")
        self.auto = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="Nav savienojuma")
        self.values = {}
        self._timer = None
        self._build()

    def _build(self):
        pad = {"padx": 10, "pady": 6}
        conn = ttk.LabelFrame(self, text="Savienojums")
        conn.pack(fill="x", **pad)
        for col, (label, var, width) in enumerate((("Gateway IP", self.host, 18), ("TCP ports", self.port, 8), ("DRS ID", self.unit, 8))):
            ttk.Label(conn, text=label).grid(row=0, column=col * 2, sticky="w", padx=(8, 4), pady=8)
            ttk.Entry(conn, textvariable=var, width=width).grid(row=0, column=col * 2 + 1, padx=(0, 12), pady=8)
        ttk.Button(conn, text="Pārbaudīt / nolasīt", command=self.read_now).grid(row=0, column=6, padx=8)

        ident = ttk.LabelFrame(self, text="Identifikācija un mērījumi")
        ident.pack(fill="x", **pad)
        rows = [("Ražotājs", "manufacturer"), ("Izejas spriegums", "voltage"), ("Izejas strāva", "current"), ("Temperatūra", "temperature")]
        for row, (label, key) in enumerate(rows):
            ttk.Label(ident, text=label).grid(row=row, column=0, sticky="w", padx=10, pady=5)
            value = ttk.Label(ident, text="-", width=30)
            value.grid(row=row, column=1, sticky="w", padx=10, pady=5)
            self.values[key] = value

        settings = ttk.LabelFrame(self, text="DRS iestatījumi")
        settings.pack(fill="x", **pad)
        self.output_state = tk.StringVar(value="-")
        self.output_voltage = tk.StringVar(value="")
        ttk.Label(settings, text="Izejas statuss").grid(row=0, column=0, sticky="w", padx=10, pady=7)
        ttk.Label(settings, textvariable=self.output_state, width=16).grid(row=0, column=1, sticky="w")
        ttk.Button(settings, text="Ieslēgt", command=lambda: self.write(0x0000, 1, "ieslēgt izeju")).grid(row=0, column=2, padx=5)
        ttk.Button(settings, text="Izslēgt", command=lambda: self.write(0x0000, 0, "izslēgt izeju")).grid(row=0, column=3, padx=5)
        ttk.Label(settings, text="Izejas spriegums (V)").grid(row=1, column=0, sticky="w", padx=10, pady=7)
        ttk.Entry(settings, textvariable=self.output_voltage, width=12).grid(row=1, column=1, sticky="w")
        ttk.Button(settings, text="Iestatīt", command=self.set_voltage).grid(row=1, column=2, padx=5)
        ttk.Label(settings, text="Iestatījums tiek rakstīts DRS reģistrā 0x0020.").grid(row=1, column=3, columnspan=2, sticky="w", padx=8)

        advanced = ttk.LabelFrame(self, text="Pilna DRS reģistru konfigurācija")
        advanced.pack(fill="x", **pad)
        ttk.Label(advanced, text="Funkcija").grid(row=0, column=0, padx=8, pady=7, sticky="w")
        ttk.Combobox(advanced, textvariable=self.advanced_function, values=("03", "04"), width=5, state="readonly").grid(row=0, column=1, sticky="w")
        ttk.Label(advanced, text="Adrese (hex)").grid(row=0, column=2, padx=(18, 5), sticky="w")
        ttk.Entry(advanced, textvariable=self.advanced_address, width=9).grid(row=0, column=3, sticky="w")
        ttk.Label(advanced, text="Daudzums").grid(row=0, column=4, padx=(18, 5), sticky="w")
        ttk.Entry(advanced, textvariable=self.advanced_quantity, width=7).grid(row=0, column=5, sticky="w")
        ttk.Button(advanced, text="Lasīt", command=self.read_advanced).grid(row=0, column=6, padx=8)
        ttk.Label(advanced, text="Vērtība (hex)").grid(row=1, column=0, padx=8, pady=7, sticky="w")
        ttk.Entry(advanced, textvariable=self.advanced_value, width=18).grid(row=1, column=1, columnspan=2, sticky="w")
        ttk.Button(advanced, text="Rakstīt ar FC06", command=self.write_advanced).grid(row=1, column=3, columnspan=2, padx=8, sticky="w")
        ttk.Label(advanced, textvariable=self.advanced_result, width=55).grid(row=1, column=5, columnspan=3, padx=8, sticky="w")
        ttk.Label(advanced, text="Adreses ievadi hex formā, piem. 00D3 vai 00B0. Rakstīšana maina DRS iestatījumus.", wraplength=670).grid(row=2, column=0, columnspan=8, padx=8, pady=(0, 6), sticky="w")
        ttk.Button(advanced, text="Nolasīt DRS reģistru sarakstu", command=self.read_register_catalog).grid(row=3, column=0, columnspan=3, padx=8, pady=6, sticky="w")

        catalog = ttk.LabelFrame(self, text="DRS dokumentācijā definētie reģistri")
        catalog.pack(fill="both", expand=True, **pad)
        columns = ("function", "address", "name", "unit", "value")
        self.catalog = ttk.Treeview(catalog, columns=columns, show="headings", height=13)
        headings = {"function": "FC", "address": "Adrese", "name": "Parametrs", "unit": "Vienība", "value": "Vērtība"}
        widths = {"function": 55, "address": 80, "name": 250, "unit": 100, "value": 180}
        for col in columns:
            self.catalog.heading(col, text=headings[col])
            self.catalog.column(col, width=widths[col], anchor="w")
        scroll = ttk.Scrollbar(catalog, orient="vertical", command=self.catalog.yview)
        self.catalog.configure(yscrollcommand=scroll.set)
        self.catalog.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        live = ttk.LabelFrame(self, text="Automātiska nolasīšana")
        live.pack(fill="x", **pad)
        ttk.Checkbutton(live, text="Atjaunot automātiski", variable=self.auto, command=self.toggle_auto).pack(side="left", padx=10, pady=8)
        ttk.Label(live, text="Intervāls (s)").pack(side="left", padx=(20, 5))
        ttk.Entry(live, textvariable=self.interval, width=7).pack(side="left")
        ttk.Label(self, textvariable=self.status, foreground="#444").pack(fill="x", padx=20, pady=(8, 2))
        ttk.Label(self, text="Piezīme: DRS 0x0000 un 0x0020 ir rakstīšanas komandas. Pirms rakstīšanas programma prasa apstiprinājumu.", wraplength=680).pack(fill="x", padx=20, pady=4)

    def client(self):
        return DrsClient(self.host.get().strip(), int(self.port.get()), int(self.unit.get()))

    def set_status(self, text):
        self.status.set(text)

    def read_now(self):
        def worker():
            try:
                c = self.client()
                manufacturer = c.read_holding(0x80, 6)
                vals = c.read_input(0x60, 3)
                model = "".join(chr(x >> 8) + chr(x & 255) for x in manufacturer).strip()
                voltage, current, temperature = vals
                self.after(0, lambda: self.show_values(model, voltage, current, temperature))
                self.after(0, lambda: self.set_status("Savienojums darbojas"))
            except Exception as exc:
                self.after(0, lambda: self.set_status(f"Kļūda: {exc}"))
        threading.Thread(target=worker, daemon=True).start()

    def show_values(self, model, voltage, current, temperature):
        self.values["manufacturer"].configure(text=model or "MEAN WELL")
        self.values["voltage"].configure(text=f"{voltage / 100:.2f} V")
        self.values["current"].configure(text=f"{current / 100:.2f} A")
        self.values["temperature"].configure(text=f"{temperature / 10:.1f} °C")
        self.output_voltage.set(f"{voltage / 100:.2f}")
        self.output_state.set("Ieslēgts" if self.read_operation() else "Izslēgts")

    def read_operation(self):
        try:
            return bool(self.client().read_holding(0x00, 1)[0])
        except Exception:
            return False

    def write(self, address, value, label):
        if not messagebox.askyesno("Apstiprināt", f"Vai tiešām {label}?"):
            return
        try:
            self.client().write_register(address, value)
            self.set_status(f"Veiksmīgi: {label}")
            self.read_now()
        except Exception as exc:
            self.set_status(f"Kļūda: {exc}")

    def set_voltage(self):
        try:
            value = float(self.output_voltage.get().replace(",", "."))
            raw = round(value * 100)
            if not 0 <= raw <= 6500:
                raise ValueError
        except ValueError:
            self.set_status("Ievadi spriegumu voltos, piemēram, 14.40")
            return
        self.write(0x20, raw, f"iestatīt izejas spriegumu uz {value:.2f} V")

    def parse_advanced(self):
        address = int(self.advanced_address.get().strip().replace("0x", ""), 16)
        quantity = int(self.advanced_quantity.get().strip())
        if not 0 <= address <= 0xFFFF or not 1 <= quantity <= 50:
            raise ValueError
        return address, quantity

    def read_advanced(self):
        try:
            address, quantity = self.parse_advanced()
            function = int(self.advanced_function.get(), 16)
            client = self.client()
            values = client.read_input(address, quantity) if function == 4 else client.read_holding(address, quantity)
            self.advanced_result.set(" ".join(f"{value:04X}" for value in values))
            self.set_status(f"Nolasīti {quantity} reģistri no 0x{address:04X}")
        except (ValueError, ModbusError, OSError) as exc:
            self.advanced_result.set("Kļūda")
            self.set_status(f"Kļūda: {exc}")

    def write_advanced(self):
        try:
            address = int(self.advanced_address.get().strip().replace("0x", ""), 16)
            value = int(self.advanced_value.get().strip().replace("0x", ""), 16)
            if not 0 <= address <= 0xFFFF or not 0 <= value <= 0xFFFF:
                raise ValueError
        except ValueError:
            self.set_status("Adreses un vērtības jāievada hex formā, piemēram, 00B0 un 0384")
            return
        self.write(address, value, f"ierakstīt 0x{value:04X} reģistrā 0x{address:04X}")
        self.advanced_result.set(f"Ierakstīts 0x{value:04X}")

    def register_catalog(self):
        return [
            ("03", 0x0000, "OPERATION - remote ON/OFF", "0=OFF, 1=ON"),
            ("03", 0x0020, "VOUT_SET - izejas sprieguma iestatījums", "0.01 V"),
            ("03", 0x0040, "FAULT_STATUS - kļūdas statuss", "bitmask"),
            ("04", 0x0050, "READ_VIN - ieejas spriegums", "0.1 V"),
            ("04", 0x0060, "READ_VOUT - izejas spriegums", "0.01 V"),
            ("04", 0x0061, "READ_IOUT - izejas strāva", "0.01 A"),
            ("04", 0x0062, "READ_TEMPERATURE_1 - iekšējā temperatūra", "0.1 C"),
            ("03", 0x0080, "MFR_ID / ražotāja teksts", "ASCII"),
            ("03", 0x0086, "MFR_MODEL / modeļa teksts", "ASCII"),
            ("03", 0x008C, "MFR_REVISION / firmware", "binary"),
            ("03", 0x008F, "MFR_LOCATION / ražošanas vieta", "ASCII"),
            ("03", 0x0091, "MFR_DATE / ražošanas datums", "ASCII"),
            ("03", 0x0094, "MFR_SERIAL / sērijas numurs", "ASCII"),
            ("03", 0x00B0, "CURVE_CC - konstantās strāvas iestatījums", "0.01 A"),
            ("03", 0x00B1, "CURVE_CV - konstantā sprieguma iestatījums", "0.01 V"),
            ("03", 0x00B2, "CURVE_FV - float spriegums", "0.01 V"),
            ("03", 0x00B3, "CURVE_TC - taper strāva", "0.01 A"),
            ("03", 0x00B4, "CURVE_CONFIG - uzlādes konfigurācija", "bitmask"),
            ("03", 0x00B5, "CURVE_CC_TIMEOUT - CC timeout", "min"),
            ("03", 0x00B6, "CURVE_CV_TIMEOUT - CV timeout", "min"),
            ("03", 0x00B7, "CURVE_FV_TIMEOUT - float timeout", "min"),
            ("04", 0x00B8, "CHG_STATUS - uzlādes statuss", "bitmask"),
            ("04", 0x00C0, "SCALING_FACTOR - mēroga faktori", "raw"),
            ("04", 0x00C3, "SYSTEM_STATUS - sistēmas statuss", "bitmask"),
            ("03", 0x00C4, "SYSTEM_CONFIG - sistēmas konfigurācija", "bitmask"),
            ("03", 0x00D0, "BAT_UVP_SET - baterijas UVP", "0.01 V"),
            ("04", 0x00D3, "READ_VBAT - baterijas spriegums", "0.01 V"),
            ("04", 0x00D4, "READ_IBAT - baterijas strāva", "0.01 A"),
            ("04", 0x00D5, "READ_BAT_TEMPERATURE - baterijas temperatūra", "0.1 C"),
            ("03", 0x00E0, "AC_FAIL_LL_SET - AC fail low", "V"),
            ("03", 0x00E1, "AC_FAIL_HL_SET - AC fail high", "V"),
            ("03", 0x00E2, "AC_OK_LL_SET - AC OK low", "V"),
            ("03", 0x00E3, "AC_OK_HL_SET - AC OK high", "V"),
            ("03", 0x00E4, "TIME_BUFFERING - buffering laiks", "sec"),
            ("03", 0x00E8, "UPS_DELAY_TIME - UPS aizkave", "sec"),
            ("03", 0x00E9, "UPS_SHUTDOWN_TIME - UPS izslēgšanas laiks", "sec"),
        ]

    def read_register_catalog(self):
        for item in self.catalog.get_children():
            self.catalog.delete(item)
        self.set_status("Nolasa DRS reģistru sarakstu...")
        def worker():
            client = self.client()
            for function, address, name, unit in self.register_catalog():
                try:
                    count = 6 if address in (0x80, 0x86, 0x8C, 0x8F, 0x91, 0x94) else 1
                    values = client.read_input(address, count) if function == "04" else client.read_holding(address, count)
                    value = self.decode_register(address, values, unit, name)
                except Exception as exc:
                    value = f"-- {exc}"
                self.after(0, lambda f=function, a=address, n=name, u=unit, v=value: self.catalog.insert("", "end", values=(f, f"0x{a:04X}", n, u, v)))
            self.after(0, lambda: self.set_status("DRS reģistru saraksts nolasīts"))
        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def decode_register(address, values, unit, name):
        if unit == "ASCII":
            raw = b"".join(v.to_bytes(2, "big") for v in values)
            return raw.decode("ascii", "replace").rstrip("\x00 ") or "(tukšs)"
        value = values[0]
        if address == 0x0050:
            return f"{value / 10:.1f} V (0x{value:04X})"
        if address in (0x0060, 0x00D3):
            return f"{value / 100:.2f} V (0x{value:04X})"
        if address in (0x0061, 0x00D4, 0x00B0, 0x00B3):
            return f"{value / 100:.2f} A (0x{value:04X})"
        if address in (0x0062, 0x00D5):
            signed = value - 65536 if value & 0x8000 else value
            return f"{signed / 10:.1f} C (0x{value:04X})"
        if address in (0x0020, 0x00B1, 0x00B2):
            return f"{value / 100:.2f} V (0x{value:04X})"
        if address in (0x00E0, 0x00E1, 0x00E2, 0x00E3):
            return f"{value} V (0x{value:04X})"
        if address in (0x00B5, 0x00B6, 0x00B7, 0x00E4, 0x00E8, 0x00E9):
            return f"{value} (0x{value:04X})"
        if address == 0x0000:
            return "ON" if value else "OFF"
        if address in (0x0040, 0x00B4, 0x00B8, 0x00C3, 0x00C4):
            return f"0x{value:04X} (bits: {value:08b})"
        if address == 0x008C:
            return f"0x{value:04X}"
        if address == 0x00D0:
            return f"{value / 100:.2f} V (0x{value:04X})"
        return " ".join(f"0x{v:04X}" for v in values)

    def toggle_auto(self):
        if self.auto.get():
            self.schedule()
        elif self._timer:
            self.after_cancel(self._timer)
            self._timer = None

    def schedule(self):
        if self.auto.get():
            self.read_now()
            try:
                seconds = max(2, int(self.interval.get()))
            except ValueError:
                seconds = 5
            self._timer = self.after(seconds * 1000, self.schedule)


if __name__ == "__main__":
    App().mainloop()
