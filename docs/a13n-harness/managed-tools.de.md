---
title: Verwaltete Tools
description: Gib Pydantic-AI-Tools in Harness stabile IDs, begrenzte Ausgaben und konfigurierbare Berechtigungen.
---

Verwende `HarnessTool`, wenn ein Tool einen stabilen Berechtigungsschlüssel und ein eigenes Ausgabebudget braucht. Konfiguriere den Zugriff mit `ToolPermissionsCapability`. Die Capability gilt auch für reguläre native Tools und lokale MCP-Tools.

## `HarnessTool` definieren und freigeben

Gib jedem Tool eine stabile `tool_id`. Verwende diese ID in Berechtigungsregeln, damit die Richtlinie auch gilt, wenn sich der sichtbare Name des Tools bei einer Gruppierung ändert.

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

Übergib `capabilities` an `HarnessBuilder.build()`. Das native Parameterschema des Tools steuert weiterhin die Validierung. Harness prüft, ob die verwalteten Argumente in höchstens 64 KiB JSON ohne nicht endliche Werte passen, und übergibt dann die typisierten Werte. Nach einem Timeout für ein verwaltetes Tool ist der Ausgang unbekannt. Prüfe das Ziel oder die Quittung des Providers, bevor du den Aufruf wiederholst.

## Tool-Berechtigungen auswählen

Binde `ToolPermissionsCapability` am Builder an, um stabile Tool-IDs abzugleichen (`HarnessToolMetadata.tool_id`, `tool/<toolset-id>/<name>` oder `mcp/<source-id>/<name>`):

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

| Modus     | Verhalten                                                                              |
| --------- | -------------------------------------------------------------------------------------- |
| `inherit` | Deklarierten Standard des Tools und native Einstellung `requires_approval` beibehalten |
| `allow`   | Ohne Freigabeaufforderung oder Risikoprüfung ausführen                                 |
| `deny`    | Vor dem Auslösen ablehnen (`ToolFailed` mit JSON-`error.code`)                         |
| `ask`     | Run mit zurückgestellter Freigabeanfrage pausieren (`deferred.approvals`)              |
| `review`  | Risiko (`low`..`extra_high`) über ein Prüf-Model oder ein eigenes `review()` bewerten  |

## Freigaben behandeln und Ausgabe begrenzen

- **Freigaben:** Tools können auch `ctx.deps.tool_approval` prüfen oder `ApprovalRequired` auslösen. Frage vor dem Schreiben von Daten, vor Anfragen mit Seiteneffekten und vor kostenpflichtiger Arbeit nach einer Freigabe. Eine Freigabe kann die Funktion erneut ausführen. Setze einen pausierten Freigabe-Batch mit `DeferredToolResume(first.deferred, first.deferred.build_results(approvals={call_id: True}))` fort (siehe [Menschliche Interaktion](human-in-the-loop.md)).
- **Ausgabegrenzen (`ToolOutputPolicy`):** Wähle `overflow="spill"` (Standard; schreibt die vollständige geschwärzte Ausgabe nach `.a13n/tmp/tool-results/`, sofern ein Environment-Mount beschreibbar ist), `"truncate"` oder `"fail"`.

### Unbeaufsichtigte Runs

Übergib `RunBindings(unattended=True)` oder `RunBindings.embedded(unattended=True)`, um ohne menschliche Eingaben zu arbeiten. Der Run verbirgt Tools für externe Eingaben und Tools mit effektiver Berechtigung `ask` oder `deny` vor dem Model, Tool Search und CodeAct. Inline-Sub-Agents erben diesen Modus. Andere Tools, einschließlich konfigurierter MCP-Tools und nativer Provider-Tools, bleiben unter den üblichen Richtlinien verfügbar. Eine Freigabe über Tool-Metadaten ist dafür nicht nötig.

Argumentabhängige Prüfungen laufen weiterhin. Wenn eine Shell-Prüfung oder eine andere Prüfung eine Freigabe braucht, schlägt der Aufruf fehl. Dasselbe gilt für unerwartete Anfragen nach externen Eingaben. In diesem Modus erteilt der Run keine Freigabe und pausiert nicht für eine Antwort.
