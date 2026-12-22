---
title: Client EIP Python
description: Connectez-vous aux appareils Envd avec a13n-envd-client en Python, négociez les Sessions EIP, transférez des fichiers et sorties de processus en flux et appelez les méthodes RPC générées.
---

Utilisez `a13n-envd-client` pour implémenter un fournisseur d’environnements ou une autre intégration EIP de confiance. Il gère la connexion à l’appareil, les périmètres des Sessions et les opérations du protocole. Pour une application d’agents, commencez par les [fournisseurs d’environnements](../environments/index.md), qui adaptent ces opérations pour Harness.

L’hôte prépare la cible : il installe et lance Envd, fournit les identifiants et conserve l’état de la cible. Avec un WebSocket inversé, l’hôte accepte et authentifie aussi la connexion. Le client bas niveau prend le relais dès qu’un transport est disponible.

## Installation

Utilisez Python 3.13 ou une version ultérieure :

```console
uv add a13n-envd-client
```

Pour les images personnalisées et les points d’accès distants, utilisez des versions correspondantes du client et du démon natif. Pour les exemples depuis les sources, utilisez le fichier de verrouillage du dépôt et le démon compilé depuis la même révision.

À l’initialisation, le client et le démon échangent leurs capacités. L’interopérabilité dépend des schémas utilisés pour les échanges et des méthodes annoncées par le démon. Le client utilise l’espace de noms Python généré `eip.v1` et le profil de trames de données binaires `1`. EIP `1.0` identifie le schéma source. Le client et le démon ne négocient ni ne comparent cet identifiant. Sous Linux, `sandbox.mode: filesystem` nécessite la prise en charge de Landlock ABI 3 ou supérieure sur la cible.

## Connexion à un démon HTTP existant

Démarrez un démon HTTP. Définissez `ENVD_ENDPOINT` sur son origine de base, par exemple `https://sandbox.example:8080` ; le client ajoute automatiquement `/eip/control`. Donnez à `ENVD_CREDENTIAL` l’identifiant fourni par l’hôte et à `ENVD_DEVICE_ID` l’identité attendue de l’appareil. Puis exécutez :

```python
import asyncio
import os

from a13n_envd_client import EIPDeviceConnection, HttpTransport
from a13n_envd_client.eip.v1 import SessionConfiguration


async def main() -> None:
    transport = HttpTransport(
        endpoint=os.environ["ENVD_ENDPOINT"],
        credential=os.environ["ENVD_CREDENTIAL"],
    )
    device = await EIPDeviceConnection.initialize(
        transport, expected_device_id=os.environ["ENVD_DEVICE_ID"],
    )
    async with device:
        info = await device.describe()  # Discovery does not open a Session.
        print(info.device_id, info.default_working_directory)
        async with await device.open_session(
            configuration=SessionConfiguration(
                working_directory=info.default_working_directory,
            ),
            required_methods=("file.read_text",),
        ) as session:
            print(session.session_id, session.descriptor.working_directory)



if __name__ == "__main__":
    asyncio.run(main())
```

L’exemple initialise l’appareil, consulte son répertoire par défaut et y ouvre une Session. L’initialisation vérifie l’identité et lit le descripteur de l’appareil sans ouvrir de Session. `open_session()` crée un périmètre indépendant avec un répertoire de travail fixe et vérifie son état opérationnel avant de rendre la main.

Quitter le contexte interne ferme cette Session. Quitter le contexte de l’appareil ferme le transport et les Sessions qu’il possède. Le démon externe et les fichiers de l’appareil restent disponibles pour l’hôte qui en est propriétaire.

## Choisir un transport

Choisissez le transport que votre hôte a préparé :

| Transport                                     | À fournir                                                            | Responsabilités et contraintes                                                                                         |
| --------------------------------------------- | -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `StdioTransport(reader, writer, process=...)` | Flux asyncio gérés par le parent                                     | Contrôle EIP et trames binaires multiplexés sur des tubes de confiance                                                 |
| `StdioTransport.from_process(process)`        | Sous-processus asyncio déjà lancé avec stdin et stdout sur des tubes | L’hôte gère la politique de lancement, le répertoire d’exécution obligatoire, la lecture de stderr et le confinement   |
| `HttpTransport(endpoint, credential, ...)`    | URL de base du démon et identifiant d’attachement                    | Requêtes authentifiées et flux de transfert bruts ; le client gère son pool de connexions HTTP                         |
| `AcceptedWebSocketTransport(connection, ...)` | `WebSocketConnection` acceptée et authentifiée                       | Exige la négociation de `eip.v1` ; l’écoute, l’ouverture de connexion et l’authentification de l’upgrade sont externes |

HTTP et stdio limitent par défaut à 16 Mio chaque requête et chaque réponse de contrôle (`max_request_bytes` et `max_response_bytes`). Pour `AcceptedWebSocketTransport`, les deux limites valent 1 Mio. `max_transfer_frame_bytes` vaut 1 Mio par défaut sur les trois transports. Définissez des valeurs positives. La négociation peut les abaisser aux plafonds du descripteur. La disponibilité des méthodes se vérifie séparément.

### Options HTTP

| Option                                    | Valeur par défaut        | Signification                                                                                                                                  |
| ----------------------------------------- | ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `verify`                                  | `True`                   | Vérification TLS ; accepte un contexte SSL ou un chemin d’AC ; `False` désactive explicitement la vérification des certificats et noms d’hôtes |
| `request_timeout`                         | `30.0` secondes          | Délais de connexion et de requête ; le budget de lecture du canal de contrôle tient compte des délais d’opération                              |
| `allow_plaintext_private_link`            | `False`                  | Autorise explicitement HTTP en clair sur les liens privés compatibles des fournisseurs                                                         |
| `max_request_bytes`, `max_response_bytes` | `16777216` octets chacun | Limites des requêtes et réponses de contrôle                                                                                                   |
| `max_transfer_frame_bytes`                | `1048576` octets         | Taille maximale d’une trame de transfert                                                                                                       |

Les connexions HTTPS respectent `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` et leurs équivalents en minuscules via `httpx2`. Traitez le proxy de l’opérateur comme un élément de confiance du routage. Les connexions en clair sur la boucle locale et les liens privés compatibles des fournisseurs passent en direct pour maintenir les identifiants sur le lien prévu. Les redirections sont désactivées.

Configurez TLS avec `verify` : `SSL_CERT_FILE` et `SSL_CERT_DIR` ne sélectionnent pas les racines de confiance de ce transport. `normalize_http_endpoint()` vérifie les mêmes règles d’URL sans se connecter. Consultez [Envd distant](../environments/remote-envd.md) pour les origines autorisées, TLS et la responsabilité des identifiants.

Pour un adaptateur WebSocket accepté sur mesure, fournissez `subprotocol` et les méthodes asynchrones `send`, `recv`, `close` et `wait_closed`. Authentifiez la connexion avant de la transmettre au transport. Traduisez les déconnexions du framework en `EOFError` ou `OSError` et implémentez `wait_closed` sans consommer les messages dont la boucle `recv` du transport a besoin.

## Propriété des connexions d’appareil et des Sessions

Gardez une `EIPDeviceConnection` active pour tous les adaptateurs qui empruntent ses Sessions. Initialisez-la avec le transport et `expected_device_id`. Réservez `expected_device_id=None` à l’enregistrement explicite lors du premier contact. Conservez l’identité renvoyée et vérifiez-la lors des connexions suivantes.

L’initialisation accepte aussi un nom et une version de client, `initialization_timeout=10.0`, `request_timeout=None` et `max_in_flight=32` par Session. Les méthodes de l’appareil séparent la découverte de l’exécution :

- `descriptor` lit les informations de l’appareil en cache ; `describe()` récupère une vue à jour. Les deux exposent les informations système, la syntaxe des chemins, le répertoire par défaut et la disponibilité de l’exploration des répertoires.
- `metrics()` lit le dernier échantillon en cache si `device.metrics` est annoncé. Cet appel n’ouvre pas de Session et ne déclenche aucune collecte. `sample` reste à `None` jusqu’à la fin de la première collecte. Consultez [Supervision et échantillonnage](monitoring.md#system-information-and-resource-monitoring).
- `list_directories(DirectoryListParams(...))` liste un niveau de répertoire, avec un chemin absolu, une position, une limite, l’identité attendue de l’appareil et sa génération. L’appel n’ouvre pas de Session.
- `open_session(configuration=None, required_methods=(), readiness_timeout=10.0)` crée une nouvelle Session. Sans configuration fournie, le client envoie une configuration vide qui hérite des réglages de démarrage. Utilisez `SessionConfiguration` pour choisir le répertoire de travail, le sandbox, le mode de trafic sortant, le cycle de vie et les commandes disponibles dans les limites des droits du déploiement. Fournissez `configuration.egress` lorsque le mode effectif de la Session est contrôlé ; les modes hérité et bloqué refusent ce champ. `required_methods` vérifie que le démon annonce ces méthodes. Les permissions effectives relèvent du périmètre d’exécution.
- `attach_session(descriptor, owner_epoch=None)` reprend exactement la Session existante avant son expiration, dans la même génération de l’appareil. Par défaut, l’époque correspond à celle du descripteur sauvegardé plus un. Si plusieurs acteurs peuvent intervenir en reprise, l’hôte doit allouer et sauvegarder une époque plus récente sous son verrou d’exécution. Les opérations et transferts ne sont ni rejoués ni repris.
- `close()` ferme les Sessions gérées localement, puis la connexion physique.

Une Session possède son `client` généré, ses transferts, commandes, sorties et son espace d’identifiants d’accusés. Son identité, sa génération et son répertoire de travail restent fixes. Plusieurs Sessions peuvent fonctionner en parallèle sur chaque transport. Un même identifiant d’opération dans deux Sessions renvoie à des éléments distincts.

Inspectez la Session avec `EIPSession.describe()` et `readiness(timeout=10.0)`. Utilisez `open_reader()`, `open_writer()`, `open_output()` et `observe_computer()` pour accéder aux ressources. Le client maintient la Session active par keepalive. `close()` et `abort()` laissent les Sessions voisines et le transport emprunté intacts. `abort()` tente une fermeture dans un délai borné ; les opérations à l’issue incertaine restent à vérifier.

Passez `SessionLifecyclePolicy(idle_timeout_ms=3600000, max_lifetime_ms=None)` via `SessionConfiguration.lifecycle` pour choisir la politique de rétention immuable de la Session. Par défaut, l’appareil impose une heure d’inactivité et aucune durée de vie maximale. `EIPSession.detach()` arrête le keepalive, met fin à l’attachement et actualise l’échéance d’inactivité tout en conservant les commandes natives, les sorties et les preuves d’opération. Sauvegardez le descripteur avant le détachement pour rattacher la Session plus tard. Une fermeture explicite détruit ces ressources. Le redémarrage du démon ou l’expiration de la Session rend les anciennes ressources indisponibles.

Si la réponse de `process.start` est incertaine, utilisez la méthode générée `process_resolve_start` avec `ProcessResolveStartParams(context=..., target_operation_id=...)`. Elle observe le lancement d’origine sans relancer la commande. Si la requête réussit, elle renvoie la référence et l’accusé d’origine avec l’état actuel du processus. En l’absence de preuve, l’issue reste inconnue.

L’actualisation du descripteur peut restreindre les méthodes et les limites. Une réponse « non prêt » ou une erreur de protocole locale à la Session invalide ce périmètre. La corruption ou la perte du transport ferme tous les périmètres locaux de la connexion.

## Lire et écrire des fichiers binaires

Passez des chemins absolus dans **l’espace de noms du système de fichiers de l’appareil**, par exemple `/work/report.txt` sous POSIX, ou `/C:/work/report.txt` et `/UNC/server/share/report.txt` sous Windows. Les alias de montage et les chemins agrégés virtuels relèvent de la couche Environments de Harness. Le répertoire de travail fournit le chemin par défaut ; le compte d’exécution et le périmètre configuré déterminent les accès.

Lorsque la Session est prête et dispose des méthodes et accès nécessaires, écrivez puis lisez un fichier :

```python
from a13n_envd_client.eip.v1 import EIPPath

path = EIPPath(path="/work/report.txt")

async with session.open_writer(path, mode="upsert") as writer:
    await writer.write(b"Hello from EIP\n")
    committed = await writer.commit()

async with session.open_reader(path) as reader:
    async for chunk in reader:
        print(chunk.decode("utf-8"), end="")
    completion = reader.completion
```

Cet exemple écrit des octets ASCII. Pour des flux UTF-8 quelconques, utilisez un décodeur incrémental : un bloc peut se terminer au milieu d’un caractère. Pour stabiliser l’utilisation mémoire, dirigez les transferts volumineux vers une destination à capacité bornée.

### Lecture

`open_reader(path, byte_range=None, transfer_timeout_ms=None)` renvoie un contexte `EIPFileReader` à usage unique. Il attache le transfert, valide les positions et les empreintes, puis ferme le lecteur avec une preuve d’achèvement typée. Consultez `opened` pour le résultat de l’ouverture et `open_context` pour son contexte d’opération. `completion` devient disponible quand la preuve terminale est établie.

### Écriture

`open_writer(path, mode=..., executable=None, transfer_timeout_ms=None)` renvoie un contexte `EIPFileWriter` à usage unique, dans lequel les écritures restent en attente de validation. Passez un `FileWriteMode` généré ou sa valeur textuelle. `write()` accepte bytes, bytearray et memoryview, applique les limites de transfert et découpe les blocs selon la taille de trame négociée.

> [!IMPORTANT]
> Appelez `await writer.commit()` pour publier le fichier. Quitter le contexte sans validation réussie abandonne les données préparées. La validation scelle le flux, vérifie SHA-256 et le nombre d’octets, puis appelle l’opération de validation du démon.

Consultez `opened`, `transferred_bytes`, `open_context`, `commit_context` et `result` après validation pour obtenir les preuves d’opération. Conservez l’identifiant de la validation si une reprise peut être nécessaire. Une validation envoyée peut aboutir malgré l’expiration du délai local. L’annulation peut alors la signaler comme en cours ou déjà terminée.

## Lire les sorties de processus conservées

Utilisez `open_output(reference, start_offset=0, observed=None)` pour lire une sortie conservée indépendamment d’un processus actif. La référence accepte le type généré ou une chaîne. `observed` peut recevoir un `OutputInfo` antérieur correspondant.

```python
reader = session.open_output(output_reference)
while not reader.eof:
    page = await reader.read_page(wait_ms=1000)
    consume_bytes(page.data)
    # Persist offsets only under the Host's own output-retention policy.
```

Fournissez `output_reference` et `consume_bytes` dans cet extrait. Chaque `EIPOutputPage` contient `start_offset`, `next_offset`, `data`, `output` et `eof`. Le lecteur expose sa référence, sa position, les dernières informations de sortie et son état de fin de flux. L’itération asynchrone produit des blocs non vides et attend par pages d’une seconde.

Le lecteur vérifie l’identité de la référence, la continuité des positions, la progression monotone des compteurs et de l’achèvement, l’immuabilité des préfixes d’aperçu et les nombres d’octets terminaux. Des preuves invalides clôturent le périmètre de la Session avec une erreur de protocole. La fin de flux confirme que le producteur a terminé et que la fin des données conservées a été atteinte. Consultez `OutputInfo.content_complete` et les compteurs d’octets produits et conservés pour savoir si tous les octets produits ont été retenus.

## Diffuser un écran en continu

Utilisez `session.open_screen_stream()` dans une Session qui annonce les deux méthodes de diffusion d’écran. Le flux sélectionne par défaut l’écran principal ; passez `target_id` pour en choisir un autre. Parcourez les valeurs `ScreenFrame` pour lire les octets `jpeg`, ainsi que `width`, `height`, `sequence` et `captured_at_ms` de chaque image. Sortir du contexte arrête la capture et libère le lecteur.

```python
async with session.open_screen_stream(max_dimension=1280, min_interval_ms=1000) as stream:
    async for frame in stream:
        print(frame.sequence, frame.width, frame.height)
```

Par défaut, le flux saute les captures inchangées entre deux rafraîchissements périodiques. Passez `diff_skip=False` pour émettre chaque capture.

## Délais, annulation et accusés d’opération

Associez un `EIPCallContext` à chaque opération logique. Son identifiant, distinct de celui de la requête JSON-RPC, fait de 1 à 128 caractères. Le `timeout_ms` facultatif est un uint64 positif. Conservez le même identifiant pour rapprocher une opération selon les règles d’accusé et de relecture de sa méthode.

Un `timeout_ms` explicite fixe le budget de l’opération. L’admission locale a son propre délai. L’attente de réponse cumule le budget d’opération et la marge du coordinateur, qui vaut 30 secondes si aucun délai de requête n’est configuré. Avec cette marge, une opération de 60 secondes peut attendre sa réponse pendant 90 secondes. Sans budget d’opération, le délai de requête configuré s’applique. L’initialisation et la vérification de disponibilité conservent leurs délais englobants.

Après une annulation, une perte de connexion ou un dépassement de délai local, examinez toute opération de modification déjà envoyée avant de décider de la suite. Utilisez `receipt.get`, une relecture autorisée par la méthode dans sa fenêtre de rétention des preuves ou une inspection de l’état natif. Le client ne relance pas automatiquement les opérations ambiguës. `operation.cancel` demande l’arrêt : examinez la ressource cible pour confirmer l’état final.

Les intégrations de transport personnalisées utilisent `RequestCoordinator` pour la lecture unique sur l’appareil, la corrélation et l’admission bornée, puis `SessionRequester` pour les opérations et transferts de chaque périmètre. Les requêtes envoyées puis abandonnées par l’appelant conservent leur corrélation et leur capacité réservée jusqu’à une réponse ou un événement terminal du transport. L’annulation par l’appelant laisse les écritures stdio partagées en cours. Les intégrations ordinaires utilisent `EIPSession` et son client généré au-dessus de ces primitives.

## Référence des erreurs

Consultez l’exception et les éléments qu’elle contient pour distinguer un état local invalide, une panne de transport ou une erreur corrélée du démon :

| Exception                 | Signification ou preuve                                                   |
| ------------------------- | ------------------------------------------------------------------------- |
| `EIPClientError`          | Erreur de base du client                                                  |
| `EIPProtocolError`        | Trame, corrélation ou preuve de protocole invalide                        |
| `EIPTransportError`       | Panne du transport avant une réponse valide et corrélée                   |
| `EIPTransportClosedError` | Transport fermé, éventuellement avec des requêtes en vol                  |
| `EIPConnectionError`      | Échec de connexion ou d’échange ; vérifiez les accusés avant de réessayer |
| `EIPRequestTimeoutError`  | Délai d’attente local expiré ; examinez `dispatched`                      |
| `EIPMethodError`          | Erreur EIP valide et corrélée ; examinez `error` typé                     |
| `EIPSessionStateError`    | État local de Session ou d’utilitaire invalide, ou méthode indisponible   |
| `EIPTransferError`        | Transfert réinitialisé ou en échec ; `status` et `offset` facultatifs     |

Les transports personnalisés implémentent `EIPTransport` et échangent des `ControlFrame` ou des `DataFrame` binaires générés via `EIPTransportFrame`. Préservez le format des trames, les limites de taille, la sérialisation et les règles du cycle de vie. L’hôte reste responsable du provisionnement.

## Référence des méthodes générées

Importez les modèles de paramètres et de résultats, les énumérations, les codecs, `EIP_PROTOCOL_VERSION` et le client bas niveau `EIPClient` depuis `a13n_envd_client.eip.v1`. La table suit les métadonnées `METHODS` du module. L’IDL et le générateur définissent le protocole d’échange : si les schémas changent, actualisez l’IDL source et régénérez les modules clients.

Vérifiez le descripteur initialisé avant d’appeler une méthode. Vérifiez séparément que le client Python généré propose la méthode et que le démon configuré l’annonce.

Les lectures d’accessibilité natives ci-dessous suivent la classe de relecture `active_only`. Les modifications natives utilisent les méthodes exactes `computer.ax_*`, `computer.uia_*` et `computer.atspi_*`, avec des paramètres typés et un `AccessibilityMutationResult` ; elles suivent toutes `terminal_evidence`. La table `METHODS` générée répertorie chaque opération exacte, dont 19 modifications AX, 32 UIA et 30 AT-SPI. Vérifiez la liste des méthodes négociées avant l’appel.

| Méthode EIP                    | Méthode Python                 | Paramètres                        | Résultat                          | Classe de relecture |
| ------------------------------ | ------------------------------ | --------------------------------- | --------------------------------- | ------------------- |
| `browser.describe`             | `browser_describe`             | `BrowserDescribeParams`           | `BrowserState`                    | `ledger_external`   |
| `browser.open_cdp`             | `browser_open_cdp`             | `BrowserOpenCdpParams`            | `BrowserState`                    | `ledger_external`   |
| `browser.prepare`              | `browser_prepare`              | `BrowserPrepareParams`            | `BrowserState`                    | `ledger_external`   |
| `browser.stop`                 | `browser_stop`                 | `BrowserStopParams`               | `BrowserState`                    | `ledger_external`   |
| `computer.a11y_describe`       | `computer_a11y_describe`       | `ComputerA11yDescribeParams`      | `AccessibilityDescription`        | `active_only`       |
| `computer.a11y_find`           | `computer_a11y_find`           | `ComputerA11yFindParams`          | `AccessibilityTree`               | `active_only`       |
| `computer.a11y_inspect`        | `computer_a11y_inspect`        | `ComputerA11yInspectParams`       | `AccessibilityTree`               | `active_only`       |
| `computer.a11y_range`          | `computer_a11y_range`          | `ComputerA11yRangeParams`         | `AccessibilityRangeResult`        | `active_only`       |
| `computer.a11y_range_read`     | `computer_a11y_range_read`     | `ComputerA11yRangeReadParams`     | `AccessibilityRangeResult`        | `active_only`       |
| `computer.a11y_read`           | `computer_a11y_read`           | `ComputerA11yReadParams`          | `AccessibilityContent`            | `active_only`       |
| `computer.a11y_roots`          | `computer_a11y_roots`          | `ComputerA11yRootsParams`         | `AccessibilityTree`               | `active_only`       |
| `computer.read_clipboard`      | `computer_read_clipboard`      | `ComputerReadClipboardParams`     | `ComputerReadClipboardResult`     | `active_only`       |
| `computer.write_clipboard`     | `computer_write_clipboard`     | `ComputerWriteClipboardParams`    | `ComputerWriteClipboardResult`    | `terminal_evidence` |
| `computer.describe`            | `computer_describe`            | `ComputerDescribeParams`          | `ComputerDescribeResult`          | `active_only`       |
| `computer.observe`             | `computer_observe`             | `ComputerObserveParams`           | `ComputerObserveResult`           | `active_only`       |
| `computer.zoom`                | `computer_zoom`                | `ComputerZoomParams`              | `ComputerZoomResult`              | `active_only`       |
| `computer.close_observation`   | `computer_close_observation`   | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`       |
| `computer.open_screen_stream`  | `computer_open_screen_stream`  | `ComputerOpenScreenStreamParams`  | `ComputerOpenScreenStreamResult`  | `active_only`       |
| `computer.close_screen_stream` | `computer_close_screen_stream` | `ComputerCloseScreenStreamParams` | `ComputerCloseScreenStreamResult` | `active_only`       |
| `computer.click`               | `computer_click`               | `ComputerClickParams`             | `ComputerActionResult`            | `terminal_evidence` |
| `computer.move`                | `computer_move`                | `ComputerMoveParams`              | `ComputerActionResult`            | `terminal_evidence` |
| `computer.drag`                | `computer_drag`                | `ComputerDragParams`              | `ComputerActionResult`            | `terminal_evidence` |
| `computer.scroll`              | `computer_scroll`              | `ComputerScrollParams`            | `ComputerActionResult`            | `terminal_evidence` |
| `computer.type_text`           | `computer_type_text`           | `ComputerTypeTextParams`          | `ComputerActionResult`            | `terminal_evidence` |
| `computer.press_keys`          | `computer_press_keys`          | `ComputerPressKeysParams`         | `ComputerActionResult`            | `terminal_evidence` |
| `device.describe`              | `device_describe`              | `DeviceDescribeParams`            | `DeviceDescribeResult`            | `ledger_external`   |
| `device.metrics`               | `device_metrics`               | `DeviceMetricsParams`             | `DeviceMetricsResult`             | `ledger_external`   |
| `directory.list`               | `directory_list`               | `DirectoryListParams`             | `DirectoryListResult`             | `ledger_external`   |
| `egress.update`                | `egress_update`                | `EgressUpdateParams`              | `EgressUpdateResult`              | `ledger_external`   |
| `environment.describe`         | `environment_describe`         | `EnvironmentDescribeParams`       | `EnvironmentDescribeResult`       | `active_only`       |
| `environment.readiness`        | `environment_readiness`        | `EnvironmentReadinessParams`      | `EnvironmentReadinessResult`      | `active_only`       |
| `file.abort_writer`            | `file_abort_writer`            | `FileWriterAbortParams`           | `FileWriterAbortResult`           | `active_only`       |
| `file.close_reader`            | `file_close_reader`            | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`       |
| `file.commit_writer`           | `file_commit_writer`           | `FileWriterCommitParams`          | `FileWriterCommitResult`          | `terminal_evidence` |
| `file.copy`                    | `file_copy`                    | `FileCopyParams`                  | `FileCopyResult`                  | `terminal_evidence` |
| `file.discover_documents`      | `file_discover_documents`      | `FileDiscoverDocumentsParams`     | `FileDiscoverDocumentsResult`     | `active_only`       |
| `file.find`                    | `file_find`                    | `FileFindParams`                  | `FileFindResult`                  | `active_only`       |
| `file.list`                    | `file_list`                    | `FileListParams`                  | `FileListResult`                  | `active_only`       |
| `file.mkdir`                   | `file_mkdir`                   | `FileMkdirParams`                 | `FileMkdirResult`                 | `terminal_evidence` |
| `file.move`                    | `file_move`                    | `FileMoveParams`                  | `FileMoveResult`                  | `terminal_evidence` |
| `file.open_reader`             | `file_open_reader`             | `FileReaderOpenParams`            | `FileReaderOpenResult`            | `active_only`       |
| `file.open_writer`             | `file_open_writer`             | `FileWriterOpenParams`            | `FileWriterOpenResult`            | `active_only`       |
| `file.patch_text`              | `file_patch_text`              | `FilePatchTextParams`             | `FilePatchTextResult`             | `terminal_evidence` |
| `file.read_text`               | `file_read_text`               | `FileReadTextParams`              | `FileReadTextResult`              | `active_only`       |
| `file.remove`                  | `file_remove`                  | `FileRemoveParams`                | `FileRemoveResult`                | `terminal_evidence` |
| `file.search`                  | `file_search`                  | `FileSearchParams`                | `FileSearchResult`                | `active_only`       |
| `file.stat`                    | `file_stat`                    | `FileStatParams`                  | `FileStatResult`                  | `active_only`       |
| `file.tree`                    | `file_tree`                    | `FileTreeParams`                  | `FileTreeResult`                  | `active_only`       |
| `file.write_text`              | `file_write_text`              | `FileWriteTextParams`             | `FileWriteTextResult`             | `terminal_evidence` |
| `initialize`                   | `initialize`                   | `InitializeParams`                | `InitializeResult`                | `ledger_external`   |
| `operation.cancel`             | `operation_cancel`             | `OperationCancelParams`           | `OperationCancelResult`           | `active_only`       |
| `output.read`                  | `output_read`                  | `OutputReadParams`                | `OutputReadResult`                | `active_only`       |
| `output.release`               | `output_release`               | `OutputReleaseParams`             | `OutputReleaseResult`             | `terminal_evidence` |
| `port.inspect`                 | `port_inspect`                 | `PortInspectParams`               | `PortInspectResult`               | `active_only`       |
| `port.wait`                    | `port_wait`                    | `PortWaitParams`                  | `PortWaitResult`                  | `active_only`       |
| `process.close_stdin`          | `process_close_stdin`          | `ProcessCloseStdinParams`         | `ProcessCloseStdinResult`         | `terminal_evidence` |
| `process.inspect`              | `process_inspect`              | `ProcessInspectParams`            | `ProcessInspectResult`            | `active_only`       |
| `process.kill`                 | `process_kill`                 | `ProcessKillParams`               | `ProcessKillResult`               | `terminal_evidence` |
| `process.release`              | `process_release`              | `ProcessReleaseParams`            | `ProcessReleaseResult`            | `terminal_evidence` |
| `process.resolve_start`        | `process_resolve_start`        | `ProcessResolveStartParams`       | `ProcessStartResult`              | `active_only`       |
| `process.signal`               | `process_signal`               | `ProcessSignalParams`             | `ProcessSignalResult`             | `terminal_evidence` |
| `process.start`                | `process_start`                | `ProcessStartParams`              | `ProcessStartResult`              | `terminal_evidence` |
| `process.wait`                 | `process_wait`                 | `ProcessWaitParams`               | `ProcessWaitResult`               | `active_only`       |
| `process.write_stdin`          | `process_write_stdin`          | `ProcessWriteStdinParams`         | `ProcessWriteStdinResult`         | `terminal_evidence` |
| `receipt.get`                  | `receipt_get`                  | `ReceiptGetParams`                | `ReceiptGetResult`                | `active_only`       |
| `session.attach`               | `session_attach`               | `SessionAttachParams`             | `SessionOpenResult`               | `ledger_external`   |
| `session.close`                | `session_close`                | `SessionCloseParams`              | `SessionCloseResult`              | `ledger_external`   |
| `session.detach`               | `session_detach`               | `SessionDetachParams`             | `SessionDetachResult`             | `ledger_external`   |
| `session.keepalive`            | `session_keepalive`            | `SessionKeepaliveParams`          | `SessionKeepaliveResult`          | `ledger_external`   |
| `session.open`                 | `session_open`                 | `SessionOpenParams`               | `SessionOpenResult`               | `ledger_external`   |
| `shell.exec`                   | `shell_exec`                   | `ShellExecParams`                 | `ShellExecResult`                 | `terminal_evidence` |

Consultez le schéma d’un modèle de requête pour connaître ses champs et ses contraintes de validation exactes :

```python
from a13n_envd_client.eip.v1 import FileReadTextParams, METHODS

schema = FileReadTextParams.model_json_schema()
assert "context" in schema["properties"]
assert "file.read_text" in METHODS
```

Le [contrat EIP](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-envd) décrit les issues, les fenêtres de rétention des accusés, l’intégrité des transferts et la compatibilité. Suivez ses règles de relecture pour reprendre une opération de modification incertaine. Un nouvel identifiant correspond à une nouvelle opération.

## Valider et choisir une API de plus haut niveau

Lancez la suite de tests du client, fondée sur des scénarios du protocole, depuis un checkout du dépôt :

```console
uv run --locked pytest packages/a13n-envd-client/tests
```

Ces tests couvrent les trames, les Sessions, les erreurs, les transferts et les sorties. Pour le nettoyage natif et la disponibilité du démon, utilisez les vérifications d’intégration d’Envd. L’hôte établit le sandbox externe. Choisissez [Local Envd](index.md#try-local-envd) pour confier à l’hôte le lancement et la préparation des processus, ou [Opérations d’environnement](../environments/operations.md) pour les outils applicatifs.
