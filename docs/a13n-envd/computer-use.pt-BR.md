---
title: Computer Use no desktop
description: Controle interfaces gráficas no Linux, macOS e Windows pelo Envd com capturas de tela, ações de ponteiro e teclado e árvores de acessibilidade nativas.
---

Habilite `computer_use` no `a13n-envd` para que um agente capaz de interpretar imagens possa observar telas, enviar comandos de ponteiro e teclado, inspecionar árvores de acessibilidade nativas e ler ou gravar texto na área de transferência.

## Requisitos por plataforma

| Plataforma | Requisito do desktop                                                                                | Entrada e observações                                                                                             |
| ---------- | --------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| macOS      | Sessão gráfica iniciada, com permissões de **Gravação de Tela** e **Acessibilidade**                | Ponteiro, combinações de teclas, `computer_type_text` e rolagem                                                   |
| Linux      | Sessão X11 autenticada (`DISPLAY` e `XAUTHORITY`, RandR 1.5, XKB e XTEST; Wayland não é compatível) | Ponteiro, combinações de teclas e rolagem em etapas. Para inserir texto, grave-o na área de transferência e cole. |
| Windows    | Desktop interativo de um usuário conectado, com a sessão desbloqueada                               | Ponteiro, combinações de teclas por scan code, `computer_type_text` e rolagem em etapas                           |

Para usar Computer Use, desabilite o sandbox do sistema operacional do Envd (`sandbox.mode = "disabled"`) e use `inherit` como modo de tráfego de saída.

## Conectar e vincular o desktop

1. Em um terminal dentro da sessão gráfica de destino, pareie o Envd com `--computer-use true`:

```console
a13n-envd connect https://your-harness-ui.example.com --computer-use true
```

2. Aprove o código de verificação na WebUI (**Configurações → Ambientes**) e conceda as permissões de desktop exigidas pelo sistema operacional. O Envd aguarda até o limite definido em `A13N_ENVD_COMPUTER_USE_PERMISSION_TIMEOUT_MS` (120 s por padrão).
3. Vincule o dispositivo ao seu projeto ou à sua thread com **Controle total**. Para apenas observar, defina explicitamente `permission_ceiling` com permissões como `environment.computer.describe`, `.observe` e `.zoom`.

### Restaurar permissões no macOS após uma atualização

Ao substituir o binário `a13n-envd`, as permissões TCC do macOS podem perder a validade mesmo que continuem aparecendo como ativadas:

1. Pare o Envd e abra **Ajustes do Sistema → Privacidade e Segurança → Acessibilidade** e **Gravação de Tela**.
2. Remova e adicione novamente o binário `a13n-envd` (ou o aplicativo que o inicia), ative as duas permissões e reinicie o Envd.

## Ferramentas de tela, entrada e área de transferência

| Ferramenta                                                            | O que faz                                                                                                             |
| --------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `computer_describe` / `computer_observe`                              | Lista as telas e faz uma captura (`observation_id`; dimensão máxima de 256 a 2048 px)                                 |
| `computer_zoom`                                                       | Recorta um detalhe em alta resolução a partir de `observation_id`. Continue clicando nas coordenadas da tela inteira. |
| `computer_click`, `computer_move`, `computer_drag`, `computer_scroll` | Executa ações de ponteiro com coordenadas do `observation_id` mais recente                                            |
| `computer_type_text`, `computer_press_keys`                           | Insere texto Unicode (macOS e Windows) ou pressiona combinações de teclas como `["meta", "v"]`                        |
| `computer_read_clipboard`, `computer_write_clipboard`                 | Lê ou grava até 16 KiB de texto UTF-8 na área de transferência (`environment.computer.*_clipboard`)                   |

## Acessibilidade nativa

O Envd disponibiliza árvores semânticas da interface e ações, com limites, no macOS (AX), no Windows (UIA) e no Linux com X11 (AT-SPI via `org.a11y.Bus`):

- **Ferramentas de leitura:** `computer_accessibility_describe`, `_roots`, `_inspect`, `_find`, `_read`, `_range`, `_range_read`. Conceda `environment.computer.a11y_*`.
- **Ferramentas de alteração:** `computer_ax`, `computer_uia`, `computer_atspi`. Permita explicitamente cada ação nativa em `permission_ceiling`, por exemplo, `environment.computer.ax_perform_action` ou `uia_invoke`.

## Exemplo com o cliente EIP em Python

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
