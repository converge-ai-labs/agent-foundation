---
title: Exécuter des commandes et observer les processus
sidebarTitle: Commandes et processus
description: Exécutez des commandes shell ponctuelles ou lancez des processus en arrière-plan, avec lecture paginée non destructive des sorties, envoi sur stdin et contrôle par signaux.
---

Choisissez `environment.operations.shell` pour obtenir un résultat de premier plan à sortie bornée. Choisissez `environment.operations.processes` pour observer ou piloter une commande sur plusieurs appels. Cette page utilise les API typées des fournisseurs ; les outils Harness tels que `shell_exec` et `shell_wait` ont leurs propres signatures.

Avant de lancer une commande Direct Local, autorisez l’exécutable ou configurez un profil shell. Le démarrage rapide limité aux fichiers laisse les commandes désactivées. Elles s’exécutent sous le compte utilisateur de l’hôte avec le répertoire monté comme racine de travail. Utilisez Local Envd ou Docker si vous avez besoin d’un sandbox au niveau du système d’exploitation.

## Lancer un exécutable configuré

Avec `a13n-harness` installé dans votre environnement Python :

1. Enregistrez le programme suivant dans `command_example.py`.
2. Lancez `python command_example.py`.
3. Vérifiez que `hello from command` apparaît et que la commande réussit. Le programme vérifie le code de sortie et le contenu de stdout capturé.

Le programme autorise l’exécutable Python résolu, monte un répertoire temporaire sur `/` et ouvre un périmètre d’exécution. Il fonctionne en local sans Agent, réseau, conteneur ni compte de modèle :

```python
import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.retention import EnvironmentOutputPolicy


async def main() -> None:
    (direct_local,) = select_builtin_environment_providers(("direct_local",))
    with TemporaryDirectory(prefix="a13n-command-") as temporary:
        executable = str(Path(sys.executable).resolve())
        connector = direct_local.execution_connector(
            {
                "root": {"path": str(Path(temporary).resolve())},
                "allowed_executables": [executable],
            },
            environment_id="command-example",
        )
        async with await connector.open() as environment:
            shell = environment.operations.shell
            if shell is None:
                raise RuntimeError("Shell operations are unavailable")
            result = await shell.exec(
                CommandRequest(
                    command=ArgvCommand(
                        executable=executable,
                        arguments=("-c", "print('hello from command')"),
                    ),
                    cwd="/",
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=4096,
                        max_output_bytes=4096,
                        overflow="fail",
                    ),
                )
            )
            assert result.status.exit_code == 0
            assert result.output.stdout.inline == b"hello from command\n"
            print(result.output.stdout.inline.decode(), end="")


asyncio.run(main())
```

Reprenez ces trois décisions dans votre application : autorisez l’exécutable, choisissez son répertoire de travail et fixez une politique de sortie bornée. `ArgvCommand` transmet directement le tuple des arguments sans analyse par un shell. Pour des tubes ou une autre syntaxe shell, configurez un profil et transmettez son identifiant à `ShellCommand(profile_id=..., script=..., login=...)`.

## Champs d’une requête de commande

| Champ             | Valeur par défaut ou signification                                                                               |
| ----------------- | ---------------------------------------------------------------------------------------------------------------- |
| `command`         | `ArgvCommand` ou `ShellCommand` obligatoire                                                                      |
| `cwd`             | Chemin de travail logique facultatif dans cet environnement                                                      |
| `environment`     | `CommandEnvironment(set={}, unset=())` ; le fournisseur vérifie les changements selon sa politique               |
| `network`         | `configured` ; `deny` demande de bloquer le réseau. Un fournisseur incapable de l’appliquer rejette la commande. |
| `limits`          | `CommandLimits()` ; durée réelle, octets sur stdin, nombre de processus, mémoire et temps CPU facultatifs        |
| `initial_stdin`   | Octets facultatifs fournis au lancement                                                                          |
| `keep_stdin_open` | False ; activez pour écrire sur stdin après le lancement                                                         |
| `output_policy`   | Limites finies obligatoires sur l’aperçu et le total, et règle de dépassement                                    |

Définissez `keep_stdin_open=True` avant le lancement si vous comptez écrire ensuite sur stdin. Demandez uniquement les limites prises en charge par le fournisseur : les autres font échouer la requête avant son envoi. E2B impose par exemple des délais de requête et une durée de vie au sandbox, mais refuse une limite de durée réelle par commande. Les limites numériques doivent être positives et finies le cas échéant.

Respectez les limites communes. Les noms de variables d’environnement doivent être non vides, uniques entre les opérations de définition et de suppression, et ne contenir ni NUL ni `=`. Leurs valeurs ne peuvent pas contenir NUL. Une requête accepte jusqu’à 1 024 entrées d’environnement. Les valeurs de la commande doivent être non vides et sans NUL, avec au maximum 1 025 valeurs et 1 Mio d’octets encodés. La politique du fournisseur peut imposer des limites inférieures.

## Démarrer, inspecter, attendre et libérer

Pour une commande longue, ouvrez une exécution et récupérez son interface facultative `processes` :

1. Appelez `start(request)` une seule fois et conservez la référence renvoyée.
2. Lisez la sortie et consultez l’état via cette référence. Utilisez un `wait` borné si vous devez observer la fin du processus.
3. Pour arrêter la commande, envoyez explicitement un signal pris en charge ou utilisez `kill`.
4. Libérez l’observation à la fin. `release` détache l’observation de la sortie et laisse le processus tourner en arrière-plan.

Sélectionnez uniquement des actions annoncées par l’exécution :

| Méthode                                              | Comportement                                                                                                              |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `start(request)`                                     | Renvoie `ProcessStartResult` avec une référence de processus liée et un accusé d’opération                                |
| `list(limit=...)`                                    | Découverte bornée, si disponible, sans rattacher la sortie                                                                |
| `rebind(identity, output_policy=...)`                | Rattache explicitement un processus natif conservé et admissible, si disponible                                           |
| `inspect(handle)`                                    | Lit l’état courant et les métadonnées disponibles                                                                         |
| `wait(handle, condition=..., timeout_seconds=...)`   | Attend `initial_terminal` ou `tree_cleaned` pendant au plus `timeout_seconds` ; le processus continue si l’attente expire |
| `read_output(handle, ..., policy=...)`               | Observe stdout et stderr dans des limites données avec des curseurs ou positions explicites                               |
| `write_stdin(handle, data, close_after_write=False)` | Écrit des octets et indique le nombre accepté et l’état de l’entrée                                                       |
| `close_stdin(handle)`                                | Ferme l’entrée sans lire la sortie                                                                                        |
| `signal(handle, "interrupt" or "terminate")`         | Envoie un signal coopératif pris en charge                                                                                |
| `kill(handle)`                                       | Arrête de force via une action distincte                                                                                  |
| `release(handle)`                                    | Détache l’observation de la sortie et laisse le processus tourner                                                         |

Distinguez trois étapes : la fin de la commande, la fin de la sortie et le nettoyage de l’arbre de processus. `initial_terminal` observe l’état terminal de la commande ; l’arbre peut encore devoir être nettoyé. Examinez la phase, le motif d’arrêt, le code de sortie ou le signal, les horodatages et le résultat du nettoyage si disponibles. Pour un état `missing` ou `unknown`, inspectez l’environnement cible avant de décider de relancer la commande.

Réutilisez telle quelle la référence renvoyée par le fournisseur. `ProcessIdentity` identifie le fournisseur, l’environnement, la génération et le processus natif. L’accès reste déterminé par l’exécution courante. Utilisez `list` et `rebind` uniquement s’ils sont annoncés et ne transmettez pas aux API du fournisseur les références de processus propres à une exécution Harness.

## Lire les sorties conservées

Définissez `EnvironmentOutputPolicy` avant le lancement. Il exige des limites `max_inline_bytes` et `max_output_bytes` positives, avec l’aperçu inférieur ou égal au total, ainsi que `overflow="fail"`, `"truncate"` ou `"retain"`. Utilisez cette politique pour les opérations d’environnement. `ToolOutputPolicy` emploie d’autres valeurs pour le dépassement, dont `spill`.

Lisez la sortie des processus par pages de taille bornée :

1. Appelez `read_output()` en fournissant des curseurs ou des positions de départ indépendants pour stdout et stderr et une politique. Définissez `wait_seconds` pour attendre la sortie ; la valeur par défaut est zéro.
2. Placez chaque bloc renvoyé à son `start_offset` et conservez le curseur suivant du flux. Les lectures ne consomment pas les octets ; vous pouvez relire le même intervalle sans risque.
3. Dans `read_output()`, vérifiez `available_start` et `available_end`, le mode de capture, la couverture, l’origine, les compteurs d’octets écartés ou produits et les indicateurs de fin. Vous pourrez ainsi confirmer que le flux complet a été conservé.

Lisez ou libérez une référence de sortie conservée via l’interface distincte `outputs`. Transmettez chaque valeur liée à l’API qui en est propriétaire : la référence de processus, la référence de sortie et le curseur de sortie sont distincts. Un appel ordinaire à `shell.exec` renvoie une sortie bornée dans la réponse et libère ses propres ressources de rétention avant de rendre la main.

Les observations de texte issues d’un SDK peuvent avoir un total produit inconnu ou des trous d’historique. Une attente supplémentaire ne récupère pas les octets écartés et ne réinitialise pas le budget d’observation. Si vous avez besoin de la sortie complète au-delà de ce budget, écrivez un journal applicatif avec une rétention explicite. Après une déconnexion ou une observation manquante, vérifiez l’issue de la commande avant de décider de la relancer.

## Ports et cycle de vie

Pour attendre qu’un service écoute, utilisez l’interface facultative `ports` si l’exécution l’annonce. Appelez `inspect(PortTarget(...))` pour une observation ou `wait(target, desired="listening" or "not_listening", timeout_seconds=...)` pour une attente bornée. `PortTarget` accepte un port de 1 à 65 535 et un choix d’adresse : `loopback` par défaut, ou `any` si disponible.

Envd permet d’observer les ports. Direct Local propose aussi cette fonction lorsque `allowed_ports` n’est pas vide, y compris pour les exécutions limitées aux fichiers. Direct Local ne sonde que les ports autorisés sur `127.0.0.1` et refuse `address="any"`. L’observation des ports n’expose pas le service et ne crée pas de tunnel public.

Fermez chaque périmètre d’exécution après usage. La fermeture libère ses ressources sans arrêter ni détruire la cible sous-jacente. La survie des processus dépend du backend. Séparez la [reprise du cycle de vie](lifecycle.md) de la répétition des commandes.
