---
title: Herramientas gestionadas
description: Asigna ID estables, salida acotada y permisos configurables a las herramientas de Pydantic AI en Harness.
---

Usa `HarnessTool` cuando una herramienta necesite un selector de permisos estable y su propio presupuesto de salida. Configura el acceso con `ToolPermissionsCapability`, que se aplica también a las herramientas nativas ordinarias y las herramientas MCP locales.

## Crear y autorizar un `HarnessTool`

Asigna a cada herramienta un `tool_id` estable. Usa ese ID en las reglas de permisos para que la política siga aplicándose si el nombre visible cambia al agrupar las herramientas.

```python
from a13n_harness.tools import (
    HarnessTool,
    HarnessToolMetadata,
    ToolOutputPolicy,
    ToolPermissions,
    ToolPermissionsCapability,
)
from pydantic_ai.capabilities import Capability


def read_record(record_id: int) -> dict[str, int]:
    return {"record_id": record_id}


tool = HarnessTool(
    read_record,
    harness_metadata=HarnessToolMetadata(
        tool_id="records.read",
        output_policy=ToolOutputPolicy(max_inline_bytes=4096, max_output_bytes=16384),
    ),
)
permissions = ToolPermissionsCapability(ToolPermissions(rules={"records.read": "allow"}))
capabilities = (Capability(tools=[tool], id="records"), permissions)
```

Pasa `capabilities` a `HarnessBuilder.build()`. El esquema nativo de parámetros de la herramienta sigue controlando la validación. Harness comprueba que los argumentos gestionados quepan en 64 KiB de JSON con valores finitos y luego envía los valores tipados. Un tiempo de espera gestionado que vence deja incierto el resultado. Comprueba el destino o la confirmación del proveedor antes de volver a llamar.

## Seleccionar permisos de herramientas

Añade `ToolPermissionsCapability` en el constructor para seleccionar ID estables de herramientas (`HarnessToolMetadata.tool_id`, `tool/<toolset-id>/<name>` o `mcp/<source-id>/<name>`):

```python
from a13n_harness.capabilities import ToolReviewConfig, ToolReviewRule, ToolRiskLevel
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability

permissions = ToolPermissionsCapability(
    ToolPermissions(
        default="inherit",
        rules={
            "environment.shell_exec": "review",
            "filesystem.remove": "ask",
            "tool/reporting/*": "review",
            "mcp/untrusted-source/*": "deny",
        },
    ),
    review=ToolReviewConfig(
        model="review-model",
        instruction="Treat private customer data exports as high risk.",
        shell_instruction="Treat irreversible shell operations as extra-high risk.",
        risk_threshold=ToolRiskLevel.EXTRA_HIGH,
        on_flagged="deny",
        rules={
            "tool/reporting/*": ToolReviewRule(
                risk_threshold=ToolRiskLevel.HIGH, on_flagged="approval_required"
            ),
        },
    ),
)
```

| Modo      | Resultado                                                                                       |
| --------- | ----------------------------------------------------------------------------------------------- |
| `inherit` | Conserva el valor declarado por la herramienta y su ajuste nativo `requires_approval`           |
| `allow`   | Ejecuta sin pedir permiso ni revisar el riesgo                                                  |
| `deny`    | Rechaza antes del envío (`ToolFailed` con `error.code` en JSON)                                 |
| `ask`     | Suspende la ejecución con una solicitud de aprobación aplazada (`deferred.approvals`)           |
| `review`  | Evalúa el riesgo (`low`..`extra_high`) mediante un modelo revisor o un `review()` personalizado |

## Gestionar aprobaciones y acotar la salida

- **Aprobaciones:** Las herramientas también pueden consultar `ctx.deps.tool_approval` o generar `ApprovalRequired`. Pide aprobación antes de escribir datos, enviar una solicitud con efectos o iniciar trabajo de pago. La aprobación puede volver a ejecutar la función. Reanuda un lote de aprobación suspendido con `DeferredToolResume(first.deferred, first.deferred.build_results(approvals={call_id: True}))` (consulta [Intervención humana](human-in-the-loop.md)).
- **Límites de salida (`ToolOutputPolicy`):** Elige `overflow="spill"` (predeterminado: guarda la salida completa después de ocultar datos sensibles en `.a13n/tmp/tool-results/` si un montaje del entorno permite escritura), `"truncate"` o `"fail"`.

### Ejecuciones desatendidas

Pasa `RunBindings(unattended=True)` o `RunBindings.embedded(unattended=True)` para ejecutar sin entrada humana. La ejecución oculta las herramientas de entrada externa y las que tengan permiso efectivo `ask` o `deny` antes de exponerlas al modelo, Tool Search o CodeAct. Las ejecuciones hijas en línea heredan el modo. Las demás herramientas, incluidas las de MCP configuradas y las nativas del proveedor, siguen disponibles con las políticas habituales. No hace falta habilitarlo en los metadatos de cada herramienta.

Las comprobaciones dependientes de los argumentos siguen aplicándose. Si una revisión de shell u otra comprobación pide aprobación, falla la llamada. También fallan las solicitudes inesperadas de entrada externa. La ejecución no concede aprobaciones ni se suspende a la espera de respuestas.
