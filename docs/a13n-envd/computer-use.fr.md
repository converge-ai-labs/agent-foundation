---
title: 'Computer Use : contrôle du bureau'
description: Pilotez des bureaux graphiques Linux, macOS et Windows via Envd grâce aux captures d’écran, aux actions au pointeur et au clavier et aux arbres d’accessibilité natifs.
---

Activez `computer_use` dans `a13n-envd` pour qu’un agent capable d’analyser des images puisse observer les écrans, utiliser le pointeur et le clavier, inspecter les arbres d’accessibilité natifs et lire ou écrire du texte dans le presse-papiers.

## Prérequis par plateforme

| Plateforme | Prérequis pour le bureau                                                                               | Entrées et particularités                                                                                                        |
| ---------- | ------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| macOS      | Session graphique ouverte, avec les autorisations **Enregistrement de l’écran** et **Accessibilité**   | Pointeur, combinaisons de touches, `computer_type_text`, défilement                                                              |
| Linux      | X11 authentifié (`DISPLAY` et `XAUTHORITY`, RandR 1.5, XKB, XTEST ; pas de prise en charge de Wayland) | Pointeur, combinaisons de touches, défilement par crans. Pour saisir du texte, écrivez-le dans le presse-papiers puis collez-le. |
| Windows    | Session utilisateur ouverte, avec un bureau interactif déverrouillé                                    | Pointeur, combinaisons de touches par codes de balayage, `computer_type_text`, défilement par crans                              |

Computer Use nécessite une sandbox Envd désactivée (`sandbox.mode = "disabled"`) et le mode `inherit` pour le trafic sortant.

## Connecter et associer le bureau

1. Depuis un terminal de la session graphique cible, associez Envd avec l’option `--computer-use true` :

```console
a13n-envd connect https://your-harness-ui.example.com --computer-use true
```

2. Validez le code de vérification dans WebUI (**Paramètres → Environnements**) et accordez les autorisations de bureau requises par le système (Envd attend jusqu’à `A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS`, soit 120 secondes par défaut).
3. Rattachez l’appareil à votre projet ou à votre fil avec le **contrôle total**. Pour autoriser uniquement l’observation, définissez un `permission_ceiling` explicite, par exemple `environment.computer.describe`, `.observe` et `.zoom`.

### Rétablir les autorisations macOS après une mise à jour

Le remplacement du binaire `a13n-envd` peut invalider les autorisations TCC de macOS même si les options apparaissent encore activées :

1. Arrêtez Envd, puis ouvrez **Réglages Système → Confidentialité et sécurité** et accédez à **Accessibilité** et à **Enregistrement de l’écran**.
2. Retirez puis ajoutez de nouveau le binaire `a13n-envd` (ou l’application qui le lance), activez les deux options, puis redémarrez Envd.

## Outils pour l’écran, les entrées et le presse-papiers

| Outil                                                                 | Usage                                                                                                                              |
| --------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `computer_describe` / `computer_observe`                              | Lister les écrans et réaliser une capture (`observation_id`, dimension maximale de 256 à 2 048 px)                                 |
| `computer_zoom`                                                       | Recadrer une zone en haute résolution à partir d’un `observation_id`. Pour les clics, conservez les coordonnées de l’écran entier. |
| `computer_click`, `computer_move`, `computer_drag`, `computer_scroll` | Agir avec le pointeur en utilisant les coordonnées associées au dernier `observation_id`                                           |
| `computer_type_text`, `computer_press_keys`                           | Saisir du texte Unicode (macOS et Windows) ou envoyer une combinaison de touches telle que `["meta", "v"]`                         |
| `computer_read_clipboard`, `computer_write_clipboard`                 | Lire ou écrire jusqu’à 16 Kio de texte UTF-8 dans le presse-papiers (`environment.computer.*_clipboard`)                           |

## Accessibilité native

Envd expose des arbres sémantiques de taille limitée et des actions sur l’interface native sous macOS (AX), Windows (UIA) et Linux avec X11 (AT-SPI via `org.a11y.Bus`) :

- **Outils de lecture :** `computer_accessibility_describe`, `_roots`, `_inspect`, `_find`, `_read`, `_range`, `_range_read` (accordez `environment.computer.a11y_*`).
- **Outils de modification :** `computer_ax`, `computer_uia`, `computer_atspi`. Autorisez explicitement chaque action native utilisée dans `permission_ceiling` (par exemple `environment.computer.ax_perform_action` ou `uia_invoke`).

## Exemple avec le client EIP Python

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
