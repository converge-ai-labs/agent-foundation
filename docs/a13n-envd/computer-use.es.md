---
title: Computer Use (control de escritorio)
description: Controla escritorios gráficos de Linux, macOS y Windows con Envd. Captura pantallas, envía acciones de puntero y teclado y consulta los árboles de accesibilidad nativos.
---

Habilita `computer_use` en `a13n-envd` para que un agente capaz de interpretar imágenes pueda ver las pantallas, enviar acciones de puntero y teclado, inspeccionar los árboles de accesibilidad nativos y leer o escribir texto en el portapapeles.

## Requisitos por plataforma

| Plataforma | Requisitos del escritorio                                                             | Acciones de entrada y notas                                                                                               |
| ---------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| macOS      | Sesión gráfica iniciada con permisos de **Grabación de pantalla** y **Accesibilidad** | Puntero, combinaciones de teclas, `computer_type_text` y desplazamiento                                                   |
| Linux      | X11 autenticado (`DISPLAY` y `XAUTHORITY`, RandR 1.5, XKB y XTEST; sin Wayland)       | Puntero, combinaciones de teclas y desplazamiento por pasos. Para introducir texto, escríbelo en el portapapeles y pégalo |
| Windows    | Sesión de usuario iniciada en un escritorio interactivo y desbloqueado                | Puntero, combinaciones de teclas mediante códigos de exploración, `computer_type_text` y desplazamiento por pasos         |

Computer Use requiere que el sandbox del sistema operativo de Envd esté deshabilitado (`sandbox.mode = "disabled"`) y que el modo de tráfico saliente sea `inherit`.

## Conectar y vincular el escritorio

1. Desde una terminal en la sesión gráfica de destino, vincula Envd con `--computer-use true`:

```console
a13n-envd connect https://your-harness-ui.example.com --computer-use true
```

2. Aprueba el código de verificación en WebUI (**Configuración → Entornos**) y concede los permisos de escritorio que solicite el sistema operativo. El tiempo de espera de Envd se configura con `A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS` (120 s de forma predeterminada).
3. Vincula el dispositivo a tu proyecto o hilo con **Control total** o con un `permission_ceiling` explícito. Para permitir solo la observación, por ejemplo, usa `environment.computer.describe`, `.observe` y `.zoom`.

### Restaurar los permisos de macOS tras una actualización

Al sustituir el binario de `a13n-envd`, macOS puede invalidar los permisos de TCC aunque los interruptores sigan apareciendo activados:

1. Detén Envd y abre **Configuración del Sistema → Privacidad y seguridad → Accesibilidad**. Abre también **Grabación de pantalla** en la misma sección.
2. Elimina el binario de `a13n-envd` (o la aplicación que lo inicia) de ambas listas y vuelve a añadirlo. Activa los dos interruptores y reinicia Envd.

## Herramientas de pantalla, entrada y portapapeles

| Herramienta                                                           | Para qué sirve                                                                                                                       |
| --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `computer_describe` / `computer_observe`                              | Enumerar las pantallas y tomar una captura (`observation_id`, dimensión máxima de 256 a 2048 px)                                     |
| `computer_zoom`                                                       | Recortar un detalle de alta resolución a partir de `observation_id`. Los clics siguen usando las coordenadas de la pantalla completa |
| `computer_click`, `computer_move`, `computer_drag`, `computer_scroll` | Realizar acciones de puntero con las coordenadas del `observation_id` más reciente                                                   |
| `computer_type_text`, `computer_press_keys`                           | Introducir texto Unicode (macOS y Windows) o pulsar combinaciones como `["meta", "v"]`                                               |
| `computer_read_clipboard`, `computer_write_clipboard`                 | Leer o escribir hasta 16 KiB de texto UTF-8 en el portapapeles (`environment.computer.*_clipboard`)                                  |

## Accesibilidad nativa

Envd da acceso a árboles semánticos de la interfaz de usuario con límites de tamaño y a acciones de accesibilidad en macOS (AX), Windows (UIA) y Linux X11 (AT-SPI mediante `org.a11y.Bus`):

- **Herramientas de lectura:** `computer_accessibility_describe`, `_roots`, `_inspect`, `_find`, `_read`, `_range`, `_range_read`. Concede `environment.computer.a11y_*`.
- **Herramientas que modifican el estado:** `computer_ax`, `computer_uia`, `computer_atspi`. Autoriza cada acción nativa correspondiente de forma explícita en `permission_ceiling`, por ejemplo, `environment.computer.ax_perform_action` o `uia_invoke`.

## Ejemplo del cliente EIP de Python

```python
from a13n_envd_client.eip.v1 import ComputerRegion

async with session.observe_computer(max_dimension=1280) as reader:
    screenshot = b"".join([chunk async for chunk in reader])
    obs = reader.opened.observation

async with session.zoom_computer(
    observation_id=obs.observation_id,
    region=ComputerRegion(left=0, top=0, right=obs.width // 2, bottom=obs.height // 2),
) as reader:
    detail = b"".join([chunk async for chunk in reader])
```
