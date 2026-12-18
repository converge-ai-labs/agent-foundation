---
title: Connecteurs
description: Reliez vos comptes de services externes tels que GitHub à Harness UI pour les utiliser dans les conversations WebUI et les workflows événementiels du Bot.
---

Les connecteurs ajoutent des comptes et des outils à l’échelle de l’instance, pour les conversations WebUI et le [Bot](bot.md). Chaque connexion possède sa configuration, ses identifiants privés et son état. Vous pouvez connecter plusieurs comptes du même type. Les conversations en terminal, Live et les sous-agents ne reçoivent pas automatiquement les outils des connecteurs.

## Connecter GitHub

1. Ouvrez **Settings → Connections → Connectors**.
2. Choisissez **Add connection → GitHub**, nommez le compte, puis sélectionnez **Continue**. Une annulation avant **Continue** ne crée aucun compte.
3. Ouvrez **Create a personal access token** si vous avez besoin d’un jeton. Choisissez les permissions de dépôt et d’organisation correspondant aux opérations que vous souhaitez autoriser.
4. Saisissez le jeton et sélectionnez **Save connection**. L’enregistrement termine la configuration et ferme la boîte de dialogue.
5. Envoyez un nouveau message pour utiliser la connexion. Un Run existant garde les outils capturés à son démarrage.

La liste présente d’abord vos comptes enregistrés, chacun avec son état. Si vous laissez la configuration d’un nouveau compte inachevée, choisissez **Keep for later** ou **Remove connection**. Un compte conservé propose **Continue setup**.

Le type de jeton, l’approbation de l’organisation et les permissions GitHub déterminent les opérations disponibles. L’enregistrement conserve la configuration localement. Pour contacter GitHub et vérifier la connexion, choisissez **Test connection** dans le menu du compte. Le fournisseur connaît déjà les paramètres de connexion GitHub : la configuration ne demande que votre jeton.

Le premier enregistrement exige un jeton non vide. Les espaces en début et en fin sont supprimés et les caractères de contrôle sont refusés. Un champ vide conserve le jeton déjà enregistré. L’indication **Saved** confirme qu’un jeton est stocké. **Remove saved token** le supprime. Le remplacement et la suppression du jeton ne peuvent pas être soumis ensemble. Les identifiants sont stockés en clair dans la base privée de l’instance, protégée par les permissions du système de fichiers de l’hôte. Ne collez pas de jeton dans une conversation, des instructions d’Agent ou un appel d’outil.

Le connecteur GitHub fournit des outils MCP. Il ne relève pas les notifications, ne génère pas d’entrées automatiques pour le Bot et n’implémente pas d’application OAuth GitHub distincte.

## Connecter Linear ou Notion

1. Dans **Settings → Connections → Connectors**, choisissez **Add connection → Linear** ou **Notion**, nommez le compte et continuez.
2. Sélectionnez **Connect** et donnez votre consentement dans le navigateur. Si la fenêtre a été bloquée, utilisez **Continue authorization**. L’autorisation est conservée dans le stockage privé de cette instance et les jetons sont renouvelés automatiquement.
3. Choisissez **Test connection** pour vérifier séparément la connexion MCP, puis **Done**. Envoyez un nouveau message pour que le Run capture les outils du compte.

Linear utilise la lecture-écriture par défaut. Pour changer de mode, ouvrez les paramètres du compte, réglez **Access** sur `read_only` ou `read_write` et sélectionnez **Save settings**. Ouvrez ensuite **Edit connection** et redonnez votre autorisation. Le mode lecture seule utilise le point d’accès dédié et le périmètre exact `read`. En lecture-écriture, le connecteur utilise le point d’accès standard et les périmètres découverts. Tout changement de mode efface l’autorisation locale précédente. Envoyez un nouveau message après autorisation pour capturer les outils sélectionnés. Notion demande les périmètres découverts et ne possède pas de réglage local de lecture seule : vérifiez l’écran de consentement et les permissions de l’espace de travail. Aucun des deux connecteurs ne déclare de source d’événements ou de réveils automatiques du Bot. GitHub continue d’utiliser un jeton d’accès personnel.

Utilisez **Reconnect** si l’autorisation expire ou qu’elle ne peut pas être renouvelée de manière sûre. **Disconnect** efface l’autorisation locale. Fermer une configuration inachevée annule la connexion en attente ; une autorisation terminée reste enregistrée. La connexion initiale et la reconnexion nécessitent la WebUI. Ces fournisseurs utilisent le même [service OAuth à enregistrement dynamique](mcp.md#oauth-authorization) que les ressources MCP ordinaires ; ils partagent l’application OAuth et le stockage des jetons.

## Connecteurs et serveurs MCP

Les connecteurs correspondent à des services précis, comme GitHub. Le fournisseur du service définit le parcours de connexion. Le sélecteur **Add connection** liste les intégrations installées.

Pour configurer un serveur MCP quelconque, utilisez les paramètres [Serveurs MCP](mcp.md). Ces ressources sont sélectionnées sur l’Agent et restent utilisables dans le TUI. La prise en charge de MCP distant dans le SDK des connecteurs est une bibliothèque Python destinée aux développeurs d’intégrations de services.

## Accès des Agents aux outils

Découvrez les outils des connecteurs avec `list_connectors`, `list_connector_tools`, `discover_connector_tools` et `describe_connector_tool`, puis exécutez-les avec `call_connector_tool`. Chaque compte utilise son **Group name** enregistré, par exemple `github` ou `work-github`. Sa description indique le nom du compte. À la création, un nom normalisé est proposé. Vous pouvez le modifier avant de continuer ou plus tard dans **Manage → Account settings**. Les noms de groupes sont uniques parmi les connexions. Ils commencent par une lettre et contiennent au maximum 32 caractères : lettres minuscules, chiffres et tirets simples. Renommer le compte ne change pas son groupe. Si vous changez le groupe, lancez un nouveau Run pour utiliser ses outils.

Lors d’une mise à jour, les comptes existants reçoivent automatiquement des noms de groupe lisibles, avec des suffixes numériques si nécessaire. Les identifiants de compte, les secrets et la configuration sont conservés. Les captures antérieures à l’introduction des noms de groupe explicites ne sont pas prises en charge ; démarrez un nouveau Run.

Lorsque CodeAct est activé, l’agent peut attendre ces mêmes opérations dans `run_code` ou `run_program`. GitHub et les autres fournisseurs qui utilisent la bibliothèque Remote MCP prennent en charge cette voie. Les méthodes du service distant restent accessibles par `call_connector_tool`, sans devenir des fonctions Python distinctes. Les autres plugins déclarent leur propre politique CodeAct, indiquée par `codeact_eligible` dans les résultats de découverte. Les permissions des outils et les vérifications des comptes capturés restent applicables. Pour une approbation qui ne peut pas être résolue pendant l’appel, utilisez un appel d’outil ordinaire : CodeAct ne conserve pas de point d’exécution Python suspendu et ne rejoue pas automatiquement les appels précédents.

## Configurer un connecteur depuis une conversation

Un agent peut proposer une carte de configuration. Cette carte n’accepte aucun identifiant et ne crée à elle seule ni compte ni session de configuration. Choisissez un compte existant ou **Add another account**, puis ouvrez la même boîte de dialogue que dans les paramètres. Les formulaires s’ouvrent séparément de la transcription. Une fois le compte prêt, la carte affiche une confirmation concise et un lien **Manage**.

Les cartes de conversation restent visibles en dehors des blocs de travail repliés, y compris celles proposées via CodeAct. Le Bot publie délibérément une carte de configuration dans sa conversation ordinaire tout en gardant le flux d’outils interne replié. Les invités peuvent voir une carte publiée explicitement. Seuls les utilisateurs ayant accès à tout l’atelier peuvent configurer l’instance.

Une configuration terminée met à jour les données enregistrées sans lancer de Run ni rejouer d’opération bloquée. Envoyez un nouveau message lorsque vous souhaitez que l’agent utilise la connexion.

## Modifier, désactiver ou supprimer un compte

Dans le menu du compte, **Manage** ouvre un résumé en lecture seule, les indications sur les identifiants enregistrés et les réglages courants. **Edit connection** ouvre la boîte de dialogue de configuration distincte ; **Set up again** est aussi disponible dans le menu. Choisissez des noms qui distinguent les comptes. Désactiver un compte bloque les nouvelles opérations et retient les entrées externes en attente, sans annuler les écritures déjà réalisées sur le service. La suppression efface les identifiants privés, l’état et les entrées en attente. Les identifiants de connexion supprimés ne sont pas réutilisables.

Si la configuration ou un autre navigateur modifie les valeurs enregistrées, une boîte de dialogue non modifiée se met à jour automatiquement. Un brouillon modifié est conservé et signale un conflit. Choisissez alors **Reload saved settings** avant d’enregistrer. La fermeture d’une boîte modifiée demande une confirmation avant d’abandonner les changements. Après une modification du compte, la configuration GitHub se rouvre avec les réglages actuels. Une ancienne boîte déjà ouverte refuse les actions : sélectionnez **Refresh status**, puis **Start again** pour la recharger. Les champs privés sont vidés à l’envoi. Si le résultat d’une action est inconnu, utilisez **Refresh status** avant toute autre action. Vérifiez l’état du service avant de relancer explicitement l’action. Les sessions de configuration expirent et ne survivent pas au redémarrage de l’application ; les réglages enregistrés, si.

Une seule instance de l’application WebUI possède le runtime du Bot et des connecteurs pour un même répertoire de données. Une autre instance peut lire l’état enregistré mais ne peut pas exploiter les comptes. Si un plugin manque, ses données de connexion sont conservées et le compte est indiqué comme indisponible.

## Règles d’événements et remise au Bot

Un plugin peut déclarer des événements, des conditions et l’option **Deliver external input to Bot**. Les paramètres affichent les conditions du plugin sous forme de champs structurés. Le plugin décide quels événements correspondent à ses règles ; l’hôte ne fournit pas de langage de règles universel.

La collecte et la mise en correspondance continuent indépendamment de l’activation ou de la mise en pause du Bot. Les entrées acceptées rejoignent la boîte de réception commune, de taille limitée. Le Bot arrêté ou en pause, un Model manquant ou une décision humaine en attente retarde la remise. Modifier une règle conserve les événements déjà retenus. La désactiver les met en attente, la supprimer les efface. Le fournisseur GitHub ne déclare aucune source d’événements.

## Développer un connecteur de confiance

Importez le SDK public depuis `a13n_harness_ui.connectors`. Une `Definition` fournit une déclaration sûre, des validateurs Pydantic de configuration et de conditions et un contexte asynchrone qui produit un `Controller`. Le contrôleur fournit l’état, le parcours de configuration facultatif, la capacité native et sa capture, les services et un producteur lié à la génération de configuration. Enregistrez une définition explicite avec `HarnessUiIntegrations(connectors=(definition,))` ou publiez une fabrique sans argument dans le groupe de points d’entrée Python `a13n_harness_ui.connectors`.

```toml
[project.entry-points."a13n_harness_ui.connectors"]
example = "example_connector:Example"
```

Utilisez le contexte associé pour accéder aux identifiants privés, gérer l’état dans sa portée, enregistrer atomiquement l’état et les entrées et rechercher les services typés. Les entrées-sorties externes précèdent la courte transaction d’enregistrement. Versionnez le codec de votre document d’état. Quand un événement sélectionné est retenu, enregistrez son entrée et le curseur ensemble. Un enregistrement refusé ne doit pas avancer le curseur. Respectez la version de configuration capturée et la politique de remise au Bot.

Le profil des formulaires prend en charge les objets, chaînes et mots de passe, booléens, nombres, énumérations, valeurs nulles, tableaux ou lignes et références locales acycliques. Déclarez les secrets avec `writeOnly`. Un schéma de configuration racine `readOnly: true` laisse le résumé du compte visible et réserve les modifications au parcours de configuration. Indications facultatives : `x-a13n-saved` (tableau racine de chemins JSON Pointer pour les champs secrets enregistrés), `x-a13n-null-label`, `x-a13n-selected-label`, `x-a13n-empty-label` et `x-a13n-add-label` (libellés de champs). Ces indications décrivent uniquement la présence et le texte d’affichage. Gardez les valeurs des identifiants hors des états, du contexte, des captures, des valeurs de configuration, des journaux et des entrées du modèle. Les schémas qui sortent de ce profil sont marqués indisponibles.

Les contrôleurs détiennent les ressources partagées jusqu’à la fin des exécutions racines admises. Les outils natifs restent des capacités propres à chaque Run. Le producteur d’arrière-plan redémarre en cas de changement de configuration. Les actions de configuration sont explicites et sérialisées. Les lectures observent le `Step` actuel, tandis qu’un worker de flux facultatif fait progresser les attentes externes. Fermez les ressources de flux facultatives après annulation. Les plugins de connecteurs exécutent du Python de confiance dans le processus hôte.

### Conventions de présentation

Tous les connecteurs utilisent la même liste de comptes et le même moteur de rendu pour la configuration. Dans `Declaration`, `brand="github"` sélectionne un logo partagé et `logo_url="https://example.com/logo.png"` permet de fournir une image publique pour un service non répertorié. Aucun enregistrement côté frontend n’est nécessaire. Utilisez une URL stable sans identifiants : le navigateur la charge sans référent. Une image manquante, non prise en charge ou en erreur laisse place à une icône générique. Utilisez un nom de service court et une description concise.

`SetupAction(icon="save", ...)` déclare une indication sémantique. Les valeurs prises en charge sont `edit`, `test`, `save`, `continue`, `done`, `refresh`, `open_url` et `copy`. L’hôte choisit le pictogramme et la disposition. Les actions d’envoi secondaires `edit` et `test` deviennent des boutons avec icône, infobulle et libellé accessible. Les actions principales et de confirmation gardent leur texte. Si l’indication est inconnue ou omise, le texte reste affiché ; les actions d’URL ou de copie utilisent par défaut l’icône de leur type. Ne déduisez pas le comportement de l’icône, n’insérez pas de secret dans l’URL d’un logo et ne fondez pas la présentation sur les identifiants d’action. Gardez visibles les permissions, la différence entre configuration enregistrée et connexion vérifiée, ainsi que les consignes de reprise.

### Implémenter un service avec Remote MCP

Faites hériter votre contrôleur de `a13n_harness_ui.connectors.remote_mcp.RemoteMcp` pour réutiliser les outils natifs et l’accès programmatique typé. Associez-lui une `Definition` qui définit le nom du service, son modèle de configuration et son parcours de configuration, puis produit le contrôleur depuis `open()`. Implémentez `connection(configuration)` pour renvoyer une `ResolvedMcpRecipe` sûre, ou `None` tant que le compte est incomplet. Fixez dans le code le point d’accès du service et sa politique de transport. Référencez les en-têtes privés via `McpPrivateValueSource` pour que la recette ne contienne pas les identifiants eux-mêmes.

La bibliothèque fournit la capture MCP native, la création de capacités, la résolution des identifiants et les vérifications de génération et d’activation. Pour OAuth avec enregistrement dynamique, renseignez `oauth` dans la recette distante et utilisez le service OAuth de l’application fourni par le contexte associé. Déclarez une action de configuration `oauth` pour afficher les commandes d’autorisation partagées. Linear et Notion utilisent cette voie sans dupliquer le stockage ou le renouvellement des jetons. Un fournisseur peut sélectionner les outils natifs dans sa recette (`None` les autorise tous, un tuple vide n’en autorise aucun), sans exposer les réglages du transport MCP dans le frontend. Consultez le [fournisseur GitHub](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-harness-ui/a13n_harness_ui/connectors/github.py) pour une implémentation concrète.

Le contrôleur publie aussi la version 1 d’un service typé `mcp`, sans exporter les identifiants :

```python
from a13n_harness_ui.connectors.remote_mcp import RemoteMcpService

service = context.service(
    "connector-account-id", "mcp", api_version=1, expected_type=RemoteMcpService
)
tools = await service.list_tools()
```

Le fournisseur vérifie en interne l’activation, la configuration actuelle et la sélection des outils. Les outils MCP destinés aux agents continuent à passer par le transport natif et ToolSearch. Consultez l’[exemple exécutable de connecteur](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/harness-ui-connectors) pour la déclaration, la configuration, la correspondance des règles gérée par le plugin et l’admission atomique des événements.
