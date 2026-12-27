# Visor GoPro HERO10

Visor para Windows que muestra en la PC la imagen de una GoPro HERO10 Black conectada por USB y permite grabar desde el teclado. Usa la API oficial [Open GoPro](https://gopro.github.io/OpenGoPro/).

> **Límite principal:** en la prueba con una HERO10 real, la imagen por USB se cortó al empezar a grabar. La cámara siguió grabando. El visor sirve para encuadrar antes de grabar y para controlar la cámara, no para ver la toma mientras se graba.

## Estado (27-dic-2026)

| Función | Cámara simulada | HERO10 real |
|---|---|---|
| Imagen en vivo sin grabar | Funciona | Funciona |
| Empezar a grabar desde el visor | Funciona | Funciona |
| Imagen mientras graba | Funciona | **Se corta** |
| Recuperar la imagen al detener | Funciona | Por confirmar |
| Imagen por capturadora HDMI | Sin probar | Sin probar |

La documentación de GoPro indica que grabar con el preview activo está soportado desde la HERO12. Durante la grabación, el visor vuelve a pedir la imagen cada 4 segundos.

Pendiente: repetir la prueba grabando a 1080p y 30 fps, para descartar que influya la resolución.

## Instalar

1. Instala Python desde [python.org](https://www.python.org/downloads/).
2. En este repositorio, elige **Code > Download ZIP** y extrae todo.
3. Abre `INSTALAR.bat` y espera el mensaje "Listo". Repite este paso al actualizar el visor.

## Usar

1. En la cámara, elige **Preferencias > Conexiones > Conexión USB > GoPro Connect**.
2. Conéctala con un cable USB-C de datos y enciéndela, con batería y SD.
3. Abre `ABRIR.bat` y escribe los 3 últimos dígitos del número de serie (**Preferencias > Acerca de > Info de la cámara**).
4. Si Windows pregunta por el firewall, permite el acceso a Python.
5. Comprueba que aparezcan **Batería** y **SD libre**: indican que el visor controla la cámara.

| Tecla | Acción |
|---|---|
| Espacio | Grabar o detener |
| V | Guía 9:16, 4:5, 1:1 o ninguna |
| C | Cuadrícula |
| F / Esc | Entrar o salir de pantalla completa |

Al detener, la línea **RESULTADO** dice si la imagen siguió durante la grabación. También queda en `registro.txt`.

### Opciones

```bat
ABRIR.bat --cambiar-serie
ABRIR.bat --capturadora 0
```

La segunda toma la imagen de una capturadora HDMI y mantiene el control por USB.

## Problemas frecuentes

| Síntoma | Qué revisar |
|---|---|
| La terminal queda vacía | Es normal. La ventana puede estar detrás de otra o tardar en abrir la primera vez |
| "Buscando la cámara" | Que esté encendida y en GoPro Connect, los 3 dígitos y el cable: algunos solo cargan |
| Hay imagen, pero dice "Cámara no conectada" | Los 3 dígitos. La cámara puede seguir transmitiendo de una sesión anterior aunque estén mal. Usa `--cambiar-serie` o borra `config.json` |
| "No llega video a la PC" | Firewall, antivirus o VPN: el video entra por UDP 8554 |
| "El puerto 8554 está ocupado" | Cierra VLC, GoPro Webcam u otro visor |
| "Sin imagen, pero la cámara SIGUE GRABANDO" | Es el límite de la HERO10 descrito arriba |

Para saber si Windows detecta la cámara, en PowerShell:

```powershell
Get-PnpDevice -PresentOnly | Where-Object InstanceId -match "VID_2672"
```

## Ver la imagen mientras graba

- **Media Mod compatible con HERO10 y monitor HDMI:** sin PC, útil en movimiento.
- **Media Mod y capturadora HDMI:** imagen en la PC con OBS o con `--capturadora`. Falta probarlo con este visor.
- **Transmisión RTMP desde la app Quik:** sin accesorios, con varios segundos de retraso y la calidad limitada a la de la transmisión.

## Cómo funciona

- **Dirección:** con los dígitos `XYZ`, la cámara responde en `http://172.2X.1YZ.51:8080`.
- **Imagen:** MPEG-TS por UDP al puerto 8554. `VideoTS` extrae el video y PyAV lo decodifica, sin análisis previo de la señal, para que abra rápido.
- **Control:** un solo hilo envía las órdenes, consulta el estado cada segundo y mantiene despierta la cámara cada 3 segundos.

| Orden | Ruta |
|---|---|
| Activar control USB | `/gopro/camera/control/wired_usb?p=1` |
| Estado | `/gopro/camera/state` |
| Mantener despierta | `/gopro/camera/keep_alive` |
| Iniciar o detener imagen | `/gopro/camera/stream/start?port=8554`, `/gopro/camera/stream/stop` |
| Modo video | `/gopro/camera/presets/set_group?id=1000` |
| Grabar o detener | `/gopro/camera/shutter/start`, `/gopro/camera/shutter/stop` |

`config.json` y `registro.txt` se crean en la PC y no se suben al repositorio.

## Pruebas

Usan una cámara simulada, sin GoPro:

```bash
pip install -r requirements.txt
QT_QPA_PLATFORM=offscreen python pruebas/probar.py
```

En PowerShell, define antes `$env:QT_QPA_PLATFORM = "offscreen"`.

---

Proyecto independiente, sin relación con GoPro, Inc.
