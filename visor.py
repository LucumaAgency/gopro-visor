"""Visor en vivo para GoPro HERO10 Black por USB (API Open GoPro).

Uso:  python visor.py                    imagen y control por USB
      python visor.py --capturadora 0    imagen por capturadora HDMI, control por USB
"""
import argparse
import json
import queue
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import av
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QInputDialog, QLabel, QMainWindow,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

CARPETA = Path(__file__).resolve().parent
CONFIG = CARPETA / "config.json"
REGISTRO = CARPETA / "registro.txt"
PUERTO = 8554
GRUPO_VIDEO = 1000
CORTE = 1.0          # segundos sin imagen que ya cuentan como corte
REINTENTO = 4.0      # cada cuánto se vuelve a pedir el stream
GUIAS = [("Sin guía", None), ("9:16", 9 / 16), ("4:5", 4 / 5), ("1:1", 1.0)]
# Códigos de estado de Open GoPro
OCUPADA, GRABANDO, SEGUNDOS, ESPACIO_KB, BATERIA, GRUPO = "8", "10", "13", "54", "70", "96"


def direccion(serie):
    return f"172.2{serie[0]}.1{serie[1]}{serie[2]}.51:8080"


def anotar(texto):
    try:
        with REGISTRO.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + texto + "\n")
    except OSError:
        pass


class VideoTS:
    """Saca el video de un MPEG-TS sin analizar antes la señal, para que abra al instante."""

    CODECS = {0x1B: "h264", 0x24: "hevc"}

    def __init__(self):
        self.pid_pmt = self.pid_video = self.codec = None

    def cuadros(self, datos):
        carga = bytearray()
        for i in range(0, len(datos) - 187, 188):
            p = datos[i:i + 188]
            if p[0] != 0x47:
                continue
            inicio, pid, control = p[1] & 0x40, (p[1] & 0x1F) << 8 | p[2], p[3] >> 4 & 3
            if not control & 1:
                continue
            d = p[5 + p[4]:] if control & 2 else p[4:]
            if not d:
                continue
            if pid == 0 and inicio:
                self._pat(d[1 + d[0]:])
            elif pid == self.pid_pmt and inicio:
                self._pmt(d[1 + d[0]:])
            elif pid == self.pid_video:
                if inicio and d[:3] == b"\0\0\1" and len(d) > 8:
                    d = d[9 + d[8]:]
                carga += d
        if not carga:
            return
        for paquete in self.codec.parse(bytes(carga)):
            try:
                for cuadro in self.codec.decode(paquete):
                    yield cuadro.to_ndarray(format="bgr24")
            except av.error.FFmpegError:
                pass  # normal hasta que llega el primer cuadro completo

    def _pat(self, t):
        fin = min(len(t), 3 + ((t[1] & 0x0F) << 8 | t[2]) - 4) if len(t) > 2 else 0
        for i in range(8, fin - 3, 4):
            if t[i] or t[i + 1]:
                self.pid_pmt = (t[i + 2] & 0x1F) << 8 | t[i + 3]
                return

    def _pmt(self, t):
        if len(t) < 12:
            return
        fin = min(len(t), 3 + ((t[1] & 0x0F) << 8 | t[2]) - 4)
        i = 12 + ((t[10] & 0x0F) << 8 | t[11])
        while i + 4 < fin:
            pid = (t[i + 1] & 0x1F) << 8 | t[i + 2]
            if t[i] in self.CODECS:
                if pid != self.pid_video:
                    self.codec = av.CodecContext.create(self.CODECS[t[i]], "r")
                    self.codec.thread_count = 1  # más hilos agregan retraso
                    self.pid_video = pid
                return
            i += 5 + ((t[i + 3] & 0x0F) << 8 | t[i + 4])


class Imagen:
    """Lee cuadros en un hilo, guarda solo el último y mide los cortes."""

    def __init__(self, fuente):
        self.fuente = fuente
        self.cuadro = None
        self.numero = 0
        self.ultimo = 0.0
        self.ultimo_dato = 0.0
        self.error = ""
        self.activa = True
        self._candado = threading.Lock()
        self._medicion = None
        self.hilo = threading.Thread(target=self._leer, daemon=True)
        self.hilo.start()

    def _guardar(self, cuadro):
        ahora = time.monotonic()
        with self._candado:
            if self._medicion:
                self._medicion["cortes"].append(ahora - self._medicion["previo"])
                self._medicion["previo"] = ahora
            self.cuadro, self.ultimo = cuadro, ahora
            self.numero += 1

    def _leer(self):
        leer = self._leer_capturadora if isinstance(self.fuente, int) else self._leer_udp
        while self.activa:
            try:
                leer()
            except Exception as e:  # el hilo nunca debe morir en silencio
                self.error = f"No se puede recibir el video: {e}"
                anotar(self.error)
            if self.activa:
                time.sleep(1)

    def _leer_udp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
            try:
                s.bind(("0.0.0.0", PUERTO))
            except OSError:
                self.error = (f"El puerto {PUERTO} está ocupado. Cierra otros visores, VLC "
                              "o programas de GoPro.")
                return
            self.error = ""
            s.settimeout(0.5)
            video = VideoTS()
            while self.activa:
                try:
                    datos = s.recv(65535)
                except socket.timeout:
                    continue
                self.ultimo_dato = time.monotonic()
                for cuadro in video.cuadros(datos):
                    self._guardar(cuadro)

    def _leer_capturadora(self):
        import cv2
        cap = cv2.VideoCapture(self.fuente, cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
        try:
            while self.activa and cap.isOpened():
                ok, cuadro = cap.read()
                if not ok:
                    break
                self._guardar(cuadro)
        finally:
            cap.release()

    def llegan_datos(self):
        return bool(self.ultimo_dato) and time.monotonic() - self.ultimo_dato < CORTE

    def sin_imagen(self):
        return time.monotonic() - self.ultimo if self.ultimo else None

    def empezar_medicion(self):
        ahora = time.monotonic()
        with self._candado:
            self._medicion = {"inicio": ahora, "previo": ahora, "cortes": []}

    def terminar_medicion(self):
        with self._candado:
            m, self._medicion = self._medicion, None
        if not m:
            return None
        fin = time.monotonic()
        cortes = [c for c in m["cortes"] + [fin - m["previo"]] if c >= CORTE]
        return {"total": fin - m["inicio"], "cuadros": len(m["cortes"]),
                "perdido": sum(cortes), "cortes": len(cortes), "mayor": max(cortes, default=0)}

    def cerrar(self):
        self.activa = False
        self.hilo.join(3)


class Camara:
    """Un solo hilo habla con la cámara: órdenes, estado y mantener despierta."""

    def __init__(self, host, con_stream, avisar):
        self.base = f"http://{host}/gopro"
        self.con_stream = con_stream
        self.avisar = avisar
        self.estado = {}
        self.conectada = False
        self.ordenes = queue.Queue()
        self.activa = True
        self.hilo = threading.Thread(target=self._trabajar, daemon=True)
        self.hilo.start()

    def pedir(self, ruta, espera=4):
        # Sin proxy: la cámara es un equipo local.
        abridor = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with abridor.open(f"{self.base}/{ruta}", timeout=espera) as r:
            return json.loads(r.read() or b"{}")

    @property
    def grabando(self):
        return bool(self.estado.get(GRABANDO))

    def _leer_estado(self):
        self.estado = self.pedir("camera/state").get("status", {})

    def _conectar(self):
        self.pedir("version", 2)
        try:
            self.pedir("camera/control/wired_usb?p=1")
        except urllib.error.HTTPError:
            pass  # responde error si el control USB ya estaba activo
        self._leer_estado()
        self.conectada = True
        self.avisar("Cámara conectada")
        if self.con_stream:
            self._pedir_stream()

    def _pedir_stream(self):
        # Mientras graba no se manda "stop", para no interferir con la toma.
        if not self.grabando:
            try:
                self.pedir("camera/stream/stop")
            except urllib.error.HTTPError:
                pass
        self.pedir(f"camera/stream/start?port={PUERTO}")

    def _esperar(self, condicion, limite):
        fin = time.monotonic() + limite
        while time.monotonic() < fin:
            self._leer_estado()
            if condicion():
                return True
            time.sleep(0.25)
        return False

    def _grabar(self):
        self._leer_estado()
        if self.grabando:
            return
        if self.estado.get(GRUPO) != GRUPO_VIDEO:
            self.pedir(f"camera/presets/set_group?id={GRUPO_VIDEO}")
            self._esperar(lambda: not self.estado.get(OCUPADA), 5)
        self.pedir("camera/shutter/start")
        if not self._esperar(lambda: self.grabando, 6):
            self.avisar("La cámara no empezó a grabar. Revisa la SD y la batería.")

    def _detener(self):
        self.pedir("camera/shutter/stop")
        if not self._esperar(lambda: not self.grabando, 10):
            self.avisar("La cámara sigue grabando. Detenla con su botón.")

    def _trabajar(self):
        acciones = {"grabar": self._grabar, "detener": self._detener, "stream": self._pedir_stream}
        proximo_estado = proximo_vivo = 0.0
        fallos = 0
        while self.activa:
            try:
                orden = self.ordenes.get(timeout=0.2)
            except queue.Empty:
                orden = None
            try:
                if not self.conectada:
                    if orden in ("grabar", "detener"):
                        self.avisar("La cámara no está conectada")
                    if time.monotonic() >= proximo_estado:
                        proximo_estado = time.monotonic() + 2
                        self._conectar()
                    continue
                if orden:
                    acciones[orden]()
                ahora = time.monotonic()
                if ahora >= proximo_estado:
                    self._leer_estado()
                    proximo_estado = ahora + 1
                if ahora >= proximo_vivo:
                    proximo_vivo = ahora + 3
                    self.pedir("camera/keep_alive")
                fallos = 0
            except urllib.error.HTTPError as e:
                self.avisar(f"La cámara rechazó {e.url.split('/gopro/')[-1]} (error {e.code})")
            except (OSError, ValueError) as e:
                if orden in ("grabar", "detener") and self.conectada:
                    self.avisar(f"No se pudo confirmar «{orden}». Mira la pantalla de la cámara.")
                fallos += 1
                if self.conectada and fallos >= 3:
                    self.conectada = False
                    self.avisar(f"Se perdió la conexión: {e}")

    def cerrar(self):
        self.activa = False
        self.hilo.join(5)
        if self.conectada and self.con_stream and not self.grabando:
            try:
                self.pedir("camera/stream/stop", 2)
            except (OSError, ValueError):
                pass


class Pantalla(QWidget):
    def __init__(self):
        super().__init__()
        self.imagen = None
        self.mensaje = ""
        self.cuadricula = True
        self.guia = 0
        self.rec = None
        self.setMinimumSize(640, 360)

    def poner(self, cuadro):
        alto, ancho = cuadro.shape[:2]
        self.imagen = QImage(cuadro.data, ancho, alto, cuadro.strides[0], QImage.Format_BGR888).copy()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#000"))
        w, h = self.width(), self.height()
        if self.imagen:
            iw, ih = self.imagen.width(), self.imagen.height()
            e = min(w / iw, h / ih)
            r = QRectF((w - iw * e) / 2, (h - ih * e) / 2, iw * e, ih * e)
            p.drawImage(r, self.imagen)
            zona = r
            razon = GUIAS[self.guia][1]
            if razon:
                gw = min(r.width(), r.height() * razon)
                gh = gw / razon
                zona = QRectF(r.center().x() - gw / 2, r.center().y() - gh / 2, gw, gh)
                sombra = QColor(0, 0, 0, 150)
                p.fillRect(QRectF(r.left(), r.top(), zona.left() - r.left(), r.height()), sombra)
                p.fillRect(QRectF(zona.right(), r.top(), r.right() - zona.right(), r.height()), sombra)
                p.setPen(QPen(QColor(255, 255, 255, 220), 2))
                p.drawRect(zona)
            if self.cuadricula:
                p.setPen(QPen(QColor(255, 255, 255, 110), 1))
                for i in (1, 2):
                    x = zona.left() + zona.width() * i / 3
                    y = zona.top() + zona.height() * i / 3
                    p.drawLine(int(x), int(zona.top()), int(x), int(zona.bottom()))
                    p.drawLine(int(zona.left()), int(y), int(zona.right()), int(y))
        if self.rec is not None:
            p.setPen(QPen(QColor("#e5261f"), 6))
            p.drawRect(self.rect().adjusted(3, 3, -3, -3))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#e5261f"))
            p.drawRoundedRect(QRectF(20, 20, 150, 38), 6, 6)
            p.setPen(QColor("white"))
            p.setFont(QFont("Segoe UI", 13, QFont.Bold))
            p.drawText(QRectF(20, 20, 150, 38), Qt.AlignCenter,
                       f"REC {self.rec // 60:02d}:{self.rec % 60:02d}")
        if self.mensaje:
            p.setFont(QFont("Segoe UI", 14))
            caja = QRectF(w / 2 - 290, h / 2 - 50, 580, 100)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(caja, 8, 8)
            p.setPen(QColor("white"))
            p.drawText(caja.adjusted(16, 8, -16, -8), Qt.AlignCenter | Qt.TextWordWrap, self.mensaje)


class Ventana(QMainWindow):
    aviso = Signal(str)

    def __init__(self, host, capturadora=None):
        super().__init__()
        self.setWindowTitle("Visor GoPro")
        self.resize(1100, 700)
        self.usb = capturadora is None
        self.host = host
        self.pantalla = Pantalla()
        self.info = QLabel("Buscando la cámara…")
        self.ultimo_aviso = QLabel("")
        self.ultimo_aviso.setWordWrap(True)
        self.b_grabar = self._boton("Grabar (Espacio)", self.alternar_grabacion)
        self.b_guia = self._boton("Sin guía (V)", self.cambiar_guia)
        self.b_cuad = self._boton("Cuadrícula (C)", self.cambiar_cuadricula)
        self.b_comp = self._boton("Pantalla completa (F)", self.pantalla_completa)
        fila = QHBoxLayout()
        for b in (self.b_grabar, self.b_guia, self.b_cuad, self.b_comp):
            fila.addWidget(b)
        fila.addStretch()
        fila.addWidget(self.info)
        self.barra = QWidget()
        caja_barra = QVBoxLayout(self.barra)
        caja_barra.addLayout(fila)
        caja_barra.addWidget(self.ultimo_aviso)
        centro = QWidget()
        caja = QVBoxLayout(centro)
        caja.setContentsMargins(0, 0, 0, 0)
        caja.setSpacing(0)
        caja.addWidget(self.pantalla, 1)
        caja.addWidget(self.barra)
        self.setCentralWidget(centro)
        for tecla, accion in (("Space", self.alternar_grabacion), ("V", self.cambiar_guia),
                              ("C", self.cambiar_cuadricula), ("F", self.pantalla_completa),
                              ("Esc", self.salir_completa)):
            atajo = QShortcut(QKeySequence(tecla), self)
            atajo.setAutoRepeat(False)
            atajo.activated.connect(accion)

        self.numero = -1
        self.grababa = False
        self.proximo_reintento = time.monotonic() + REINTENTO
        self.aviso.connect(self._mostrar_aviso)
        self.imagen = Imagen("udp" if self.usb else capturadora)
        self.camara = Camara(host, self.usb, self.aviso.emit)
        self.reloj = QTimer(self)
        self.reloj.timeout.connect(self.refrescar)
        self.reloj.start(15)

    def _boton(self, texto, accion):
        b = QPushButton(texto)
        b.setFocusPolicy(Qt.NoFocus)  # evita que Espacio pulse dos veces
        b.clicked.connect(lambda: accion())
        return b

    def _mostrar_aviso(self, texto):
        self.ultimo_aviso.setText(texto)
        anotar(texto)

    def alternar_grabacion(self):
        self.camara.ordenes.put("detener" if self.camara.grabando else "grabar")

    def cambiar_guia(self):
        self.pantalla.guia = (self.pantalla.guia + 1) % len(GUIAS)
        self.b_guia.setText(f"{GUIAS[self.pantalla.guia][0]} (V)")

    def cambiar_cuadricula(self):
        self.pantalla.cuadricula = not self.pantalla.cuadricula

    def pantalla_completa(self):
        if self.isFullScreen():
            self.salir_completa()
        else:
            self.barra.hide()
            self.showFullScreen()

    def salir_completa(self):
        if self.isFullScreen():
            self.barra.show()
            self.showNormal()

    def refrescar(self):
        cam, img = self.camara, self.imagen
        if img.numero != self.numero and img.cuadro is not None:
            self.numero = img.numero
            self.pantalla.poner(img.cuadro)
        grabando = cam.grabando
        if grabando != self.grababa:
            self.grababa = grabando
            if grabando:
                img.empezar_medicion()
                self._mostrar_aviso("Grabando")
            else:
                self._resumen(img.terminar_medicion())
            self.b_grabar.setText("Detener (Espacio)" if grabando else "Grabar (Espacio)")
        self.pantalla.rec = int(cam.estado.get(SEGUNDOS) or 0) if grabando else None

        espera = img.sin_imagen()
        cortada = espera is None or espera > CORTE
        if self.usb and not cam.conectada:
            self.pantalla.mensaje = (f"Buscando la cámara en {self.host}\nRevisa el cable, que esté "
                                     "encendida y en GoPro Connect")
        elif cortada:
            self.pantalla.mensaje = ("Sin imagen, pero la cámara SIGUE GRABANDO" if grabando
                                     else img.error or self._motivo())
        else:
            self.pantalla.mensaje = ""
        ahora = time.monotonic()
        if not cortada or not cam.conectada or img.llegan_datos():
            self.proximo_reintento = ahora + REINTENTO
        elif self.usb and ahora >= self.proximo_reintento:
            self.proximo_reintento = ahora + REINTENTO
            cam.ordenes.put("stream")

        if cam.conectada:
            e = cam.estado
            gb = (e.get(ESPACIO_KB) or 0) / 1024 / 1024
            self.info.setText(f"Batería {e.get(BATERIA, '?')}%   SD libre {gb:.1f} GB")
        else:
            self.info.setText("Cámara no conectada")
        self.pantalla.update()

    def _motivo(self):
        if not self.usb:
            return "Esperando la imagen de la capturadora…"
        if self.imagen.llegan_datos():
            return "Llega video de la cámara, preparando la imagen…"
        return ("Esperando la imagen: no llega video a la PC\n"
                "Si sigue así, revisa el firewall o el antivirus")

    def _resumen(self, m):
        if not m:
            return
        if m["cuadros"] == 0:
            texto = f"RESULTADO: no hubo imagen durante la grabación ({m['total']:.0f} s)"
        elif m["cortes"]:
            texto = (f"RESULTADO: la imagen se cortó {m['cortes']} vez/veces; {m['perdido']:.1f} s sin "
                     f"imagen de {m['total']:.0f} s (corte mayor {m['mayor']:.1f} s)")
        else:
            texto = f"RESULTADO: la imagen siguió durante toda la grabación ({m['total']:.0f} s)"
        self._mostrar_aviso(texto)

    def closeEvent(self, evento):
        if self.camara.grabando:
            r = QMessageBox.question(self, "La cámara está grabando",
                                     "Si cierras el visor, la cámara seguirá grabando. ¿Cerrar?")
            if r != QMessageBox.Yes:
                evento.ignore()
                return
        self.reloj.stop()
        self.camara.cerrar()
        self.imagen.cerrar()
        evento.accept()


def pedir_serie(guardada):
    texto = guardada
    while True:
        texto, ok = QInputDialog.getText(
            None, "Visor GoPro", "Últimos 3 dígitos del número de serie\n"
            "(cámara: Preferencias > Acerca de > Info de la cámara):", text=texto)
        if not ok:
            return None
        texto = texto.strip()[-3:]
        if len(texto) == 3 and texto.isascii() and texto.isdigit():
            return texto


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--serie", help="últimos 3 dígitos del número de serie")
    a.add_argument("--host", help="dirección:puerto de la cámara (para pruebas)")
    a.add_argument("--capturadora", type=int, help="número de la capturadora HDMI, por ejemplo 0")
    a.add_argument("--cambiar-serie", action="store_true")
    op = a.parse_args()
    app = QApplication(sys.argv)
    host = op.host
    if not host:
        try:
            guardada = str(json.loads(CONFIG.read_text(encoding="utf-8")).get("serie", ""))
        except (OSError, ValueError, AttributeError):
            guardada = ""
        serie = op.serie or guardada
        valida = len(serie) == 3 and serie.isascii() and serie.isdigit()
        if op.cambiar_serie or not valida:
            serie = pedir_serie(serie)
            if not serie:
                return
        CONFIG.write_text(json.dumps({"serie": serie}), encoding="utf-8")
        host = direccion(serie)
    v = Ventana(host, op.capturadora)
    v.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
