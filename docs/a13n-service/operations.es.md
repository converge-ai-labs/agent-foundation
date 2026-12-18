---
title: Opera un despliegue de Service
description: Escala los roles de control y worker, comprueba la disponibilidad, sigue las notas de actualización de cada versión, haz copias de seguridad y ajusta la entrega de la bandeja de salida.
---

En los subcomandos de `a13n-service` que usan el almacenamiento compartido y las claves de cifrado del despliegue, pasa `--config service.toml` **antes** del subcomando.

## Roles de proceso

| Rol                    | Responsabilidad                                                                                          |
| ---------------------- | -------------------------------------------------------------------------------------------------------- |
| `all` (predeterminado) | API, Console, revisiones periódicas en segundo plano, migración automática y ejecución de agentes        |
| `control`              | API, Console, flujos SSE y revisiones periódicas en segundo plano                                        |
| `worker`               | Toma y ejecuta intentos de agentes mediante Harness (solo expone las sondas HTTP `/healthz` y `/readyz`) |

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

Comprueba `/healthz` (`200 ok`) y `/readyz` (`200 ready`) en todas las réplicas. `"degraded": ["redis"]` indica que Redis no está disponible, pero que las lecturas persistentes de PostgreSQL siguen funcionando. En el supervisor de procesos, reserva `worker.drain_seconds` + `tool_executions.shutdown_grace_seconds` + `finalization_seconds` como plazo de gracia para la terminación.

## Copias de seguridad

Antes de actualizar, haz una copia de los tres componentes desde un mismo punto de recuperación coherente (consulta las [notas de actualización](upgrade-notes.md)):

1. **PostgreSQL:** cuentas, recursos, registros de ejecuciones y referencias a objetos.
2. **Almacenamiento de objetos:** puntos de control, transcripciones, recursos y paquetes de Agent Skills.
3. **Claves de cifrado (`encryption.key_file` o conjunto de claves):** necesarias para descifrar los secretos de proveedores y conexiones guardados.

## Migraciones de esquema

Los roles `all` y `control` migran al iniciar si `database.auto_migrate = true`, con un bloqueo consultivo de PostgreSQL. El rol `worker` no aplica migraciones. Si usas un Job de migración dedicado, configura `database.auto_migrate = false` en las réplicas que atienden solicitudes y ejecuta:

```sh
a13n-service --config service.toml migrate
a13n-service --config service.toml migrate --check
```

### Habilita las llamadas en tiempo real en despliegues con roles separados

1. Ejecuta `a13n-service --config service.toml migrate` con la imagen de destino y espera a que el Job de migración termine correctamente.
2. Actualiza todas las réplicas `worker` a la imagen de destino. Comprueba que estén listas y que los workers de la versión anterior hayan dejado de tomar ejecuciones antes de seguir.
3. Actualiza las réplicas `control`, inicia una llamada de prueba y comprueba que llegue a `ready` y termine con normalidad.

Este orden evita que las réplicas nuevas de control admitan ejecuciones en tiempo real incompatibles con los workers anteriores. Una llamada puede terminar cuando el worker comienza su apagado ordenado. El cliente puede volver a conectarse al hilo cuando la ejecución anterior quede cerrada. Consulta [Capacidad y estado de las llamadas en tiempo real](monitoring.md#realtime-capacity-and-health).

## Retención y capacidad de la bandeja de salida

Los webhooks, los correos y las tareas de limpieza asíncronas tienen una garantía de entrega al menos una vez mediante la bandeja de salida persistente. Ajusta la retención y el paralelismo de los workers por tipo de trabajo en `service.toml`:

```toml
[outbox.by_kind.webhook]
delivered_retention_seconds = 604800

[outbox.by_kind.checkpoint_cleanup]
delivered_retention_seconds = 3600
parallel = 2
```

Configura alertas para `a13n_outbox_backlog_alert == 1` y `a13n_outbox_dead == 1` en todas las réplicas `all` o `control`. Si vmagent o Alloy consultan las métricas, ejecuta exactamente una réplica con `writer = true` por recolector (consulta la [configuración inicial de un recolector](environment-collectors.md#bootstrap-an-optional-collector)).

## Referencia de la CLI de operación

| Comando (`a13n-service --config service.toml ...`)            | Para qué sirve                                                                                                                               |
| ------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `bootstrap --email EMAIL [--password-stdin]`                  | Crea la primera organización, el espacio de trabajo y la cuenta de administrador ([inicio rápido](get-started.md))                           |
| `user disable --email EMAIL` / `user enable --email EMAIL`    | Suspende o reactiva una cuenta ([gestión de cuentas desde la CLI](identity.md#operator-account-control))                                     |
| `user reset-password --email EMAIL [--password-stdin]`        | Restablece la contraseña de una cuenta activa con contraseña local ([gestión de cuentas desde la CLI](identity.md#operator-account-control)) |
| `migrate [--check]`                                           | Migra o verifica el esquema de la base de datos                                                                                              |
| `migrate-run-objects [--apply --backup-dir PATH] [--limit N]` | Convierte los objetos de ejecución antiguos con todas las réplicas detenidas                                                                 |
| `run [--role all\|control\|worker]`                           | Inicia un proceso de Service                                                                                                                 |

<span id="convert-legacy-run-objects"></span>
