"""Prueba el visor contra una GoPro simulada (HTTP + MPEG-TS por UDP).
Necesita además: pip install numpy.  Uso: QT_QPA_PLATFORM=offscreen python pruebas/probar.py [carpeta_capturas]"""
import json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import av, numpy as np
import visor
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt

capturas = Path(sys.argv[1]) if len(sys.argv) > 1 else None
visor.anotar = lambda t: print("   aviso:", t)
S = dict(stream=False, rec=0.0, grupo=1001, corta=False, caida=False, rutas=[])

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if S["caida"]: self.connection.close(); return
        r = self.path.replace("/gopro/", ""); S["rutas"].append(r); cod, d = 200, {}
        if r == "version": d = {"version": "2.0"}
        elif "wired_usb" in r: cod = 500          # ya estaba activo
        elif "stream/start" in r:
            if S["rec"] and S["corta"]: cod = 409
            else: S["stream"] = True
        elif "stream/stop" in r: S["stream"] = False
        elif "set_group" in r: S["grupo"] = 1000
        elif "shutter/start" in r:
            S["rec"] = time.time()
            if S["corta"]: S["stream"] = False
        elif "shutter/stop" in r: S["rec"] = 0.0
        elif r == "camera/state":
            d = {"status": {"8": 0, "10": int(bool(S["rec"])), "13": int(time.time() - S["rec"]) if S["rec"] else 0,
                            "54": 60 * 1024 * 1024, "70": 83, "96": S["grupo"]}, "settings": {}}
        b = json.dumps(d).encode()
        self.send_response(cod); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

def emitir():
    out = av.open(f"udp://127.0.0.1:{visor.PUERTO}?pkt_size=1316", "w", format="mpegts",
                  options={"max_interleave_delta": "1", "flush_packets": "1"})
    s = out.add_stream("libx264", rate=30); s.width, s.height, s.pix_fmt = 1280, 720, "yuv420p"
    s.options = {"preset": "ultrafast", "tune": "zerolatency", "g": "15"}
    out.add_stream("aac", rate=48000)  # pista de audio declarada, sin datos
    y, x = np.mgrid[0:720, 0:1280]; base = np.dstack([x // 6, y // 4, 90 + 0 * x]).astype(np.uint8); n = 0
    while True:
        time.sleep(1 / 30); n += 1
        if not S["stream"] or S["caida"]: continue
        c = base.copy(); k = n * 8 % 1200; c[330:390, k:k + 60] = 255
        f = av.VideoFrame.from_ndarray(c, format="rgb24"); f.pts = n
        for p in s.encode(f): out.mux(p)

srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
threading.Thread(target=emitir, daemon=True).start()
app = QApplication([])
fallas = 0
def ver(nombre, cond, limite=10):
    global fallas
    fin = time.time() + limite
    while not cond() and time.time() < fin: QTest.qWait(50)
    ok = bool(cond()); fallas += not ok; print("OK   " if ok else "FALLA", nombre, flush=True)
def foto(n):
    if capturas: v.grab().save(str(capturas / n))

assert visor.direccion("123") == "172.21.123.51:8080"
v = visor.Ventana(f"127.0.0.1:{srv.server_port}"); v.show()
viva = lambda: v.imagen.sin_imagen() is not None and v.imagen.sin_imagen() < .5
ver("conecta y muestra imagen", viva, 15)
QTest.keyClick(v, Qt.Key_V); QTest.keyClick(v, Qt.Key_Space)
ver("graba con Espacio y cambia a modo video", lambda: v.pantalla.rec is not None and S["grupo"] == 1000)
QTest.qWait(3000); foto("grabando.png")
v.b_grabar.click()
ver("detiene con el botón", lambda: not S["rec"] and v.pantalla.rec is None)
ver("informa que la imagen siguió", lambda: "siguió" in v.ultimo_aviso.text())
S["corta"] = True; S["rutas"].clear(); QTest.keyClick(v, Qt.Key_Space)
ver("avisa que sigue grabando sin imagen", lambda: "SIGUE GRABANDO" in v.pantalla.mensaje); foto("cortada.png")
QTest.qWait(5000)
ver("no manda stream/stop mientras graba", lambda: "camera/stream/stop" not in S["rutas"])
QTest.keyClick(v, Qt.Key_Space)
ver("informa el corte", lambda: "RESULTADO" in v.ultimo_aviso.text() and "siguió" not in v.ultimo_aviso.text())
ver("recupera la imagen sola al detener", viva, 15)
S["caida"] = True
ver("detecta cámara desconectada", lambda: not v.camara.conectada, 15)
S["caida"] = False; S["stream"] = False
ver("reconecta y recupera imagen", lambda: v.camara.conectada and viva(), 20)
t = visor.VideoTS()
for basura in (b"", b"x" * 188, b"\x47" + b"\xff" * 187, b"\x47\x40\0\x10" + b"\xff" * 184, b"\x47\x40\0\x30\xb7" + b"\0" * 183):
    list(t.cuadros(basura))
otra = visor.Imagen("udp")
ver("avisa si el puerto está ocupado", lambda: "ocupado" in otra.error)
otra.cerrar()
v.close()
ver("cierra y apaga el stream", lambda: not S["stream"])
print("FALLAS:", fallas); sys.stdout.flush()
import os; os._exit(fallas)
