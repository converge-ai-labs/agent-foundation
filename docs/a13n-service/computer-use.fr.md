---
title: Travailler avec un bureau graphique
description: Provisionnez des bureaux graphiques Linux ou dans le cloud pour vos agents Service, configurez les coordonnées en pixels ou en mode relatif et prenez la main sur le bureau dans Console.
---

Commencez par configurer un [fournisseur et un modèle d’environnement](environments.md), puis préparez un bureau compatible avec votre déploiement. Activez les outils Computer une fois les fonctions d’observation et les autorisations requises vérifiées. Ce guide couvre l’interaction de l’agent et la prise de contrôle par une personne. Pour automatiser uniquement le navigateur, consultez le [guide des navigateurs](browsers.md).

## Computer Use : contrôle de bureau

Pour travailler sur un bureau, il vous faut un environnement graphique compatible, le jeu d’outils **Computer** activé pour l’agent et les autorisations Computer sur le montage du fil. Préparez le bureau, puis activez l’observation ou l’interaction.

### Créer un bureau Docker

1. Configurez le **Canal d’opérations de l’environnement** et l’**Adresse d’accès à l’hôte** du fournisseur Docker. Les workers doivent pouvoir joindre cette adresse et le port attribué par Docker. L’accès au moteur Docker passe par une connexion distincte.
2. Créez un modèle Docker et choisissez **Environnement de bureau**. Le préréglage sélectionne l’image de bureau, l’exécution via HTTP et la vérification de la disponibilité du bureau.
3. Sélectionnez ce modèle comme environnement par défaut de l’agent, ou créez une instance et ajoutez-la à une conversation.
4. Une fois l’instance en cours d’exécution, choisissez **Vérifier le bureau** dans **Environnements et mémoire**, puis accordez les autorisations décrites ci-dessous.

Utilisez l’interface de bouclage ou une route HTTP privée explicitement approuvée dans la politique de trafic sortant. Les autres noms d’hôte nécessitent une adresse IP d’écoute explicite. Pour une image graphique personnalisée compatible avec Envd HTTP, définissez `execution: "envd_http"` et `desktop: true`. Pour prendre la main, vous devez aussi configurer une route vers la visionneuse accessible depuis le navigateur, comme indiqué plus bas.

### Bureaux Vercel préparés automatiquement

1. Ajoutez un fournisseur Vercel avec un jeton d’accès. Choisissez **Charger les équipes Vercel**, puis sélectionnez une équipe et un projet accessibles avec ce jeton.
2. Créez un modèle en choisissant **Environnement de bureau → Envd automatique**.
3. Créez une instance. L’installation peut prendre plusieurs minutes sur chaque nouvelle cible. Console affiche l’étape en cours et le temps écoulé. Si vous quittez la page, revenez à **Instances d’environnement** pour suivre la progression.
4. Une fois l’instance prête, vérifiez l’aperçu du bureau et activez les autorisations de l’agent.

Utilisez un jeton qui autorise les opérations sur le cycle de vie du sandbox et dont la durée de validité convient à un usage sans intervention. Service effectue l’installation directement sur le sandbox Ubuntu persistant qui sera utilisé, et conserve son identité si la création reprend. Aucun sandbox de construction ni instantané de préparation n’est nécessaire. Vous pouvez aussi utiliser un instantané personnalisé précis avec les composants préinstallés. Les instantanés natifs d’arrêt et de reprise conservent leurs propres autorisations de cycle de vie.

### Activer l’observation et l’interaction

1. Activez le jeu d’outils **Computer** de l’agent et enregistrez. Les approbations propres à chaque outil restent en vigueur.
2. Dans **Environnements et mémoire**, ouvrez les **Autorisations Computer** du montage. Autorisez l’observation pour les captures d’écran ou l’interaction pour les actions à la souris et au clavier.
3. Envoyez un nouveau message demandant à l’agent de décrire l’écran. Développez le détail de son travail et choisissez **Afficher la capture d’écran** à l’étape d’observation.
4. Pour une tâche interactive, vérifiez la capture suivante pour confirmer que l’application a changé comme prévu.

Les autorisations Computer sont désactivées par défaut. Les modifications s’appliquent aux exécutions acceptées par la suite, y compris sur `workspace`. Le contrôle de disponibilité est indépendant : **Vérifier le bureau** sonde une instance active sans capturer l’écran, envoyer d’action, accorder d’autorisation ni démarrer une instance arrêtée. Une capture enregistrée montre l’état du bureau au moment de l’étape ; utilisez la visionneuse pour le voir en direct.

Les clients API mettent à jour un montage via `PATCH /api/v1/threads/{thread_id}/environments/{name}` avec l’ETag du fil. Ce corps de requête autorise uniquement l’observation via Computer :

```json
{"permission_ceiling":{"operations":["environment.computer.describe","environment.computer.observe","environment.computer.zoom"]}}
```

La liste des actions remplace l’ensemble des autorisations. Incluez les actions sur les fichiers et les actions d’exécution que vous souhaitez conserver ; les préréglages de Console les préservent. Les autorisations Computer régissent les outils Computer. Les outils Shell et les autres outils conservent leurs propres autorisations.

### Autorisations d’accessibilité native

Le jeu d’outils Computer comprend des opérations de lecture sémantique et des outils de modification groupés : `computer_ax`, `computer_uia` et `computer_atspi`. Identifiez le système d’accessibilité avec `computer_accessibility_describe`, vérifiez les capacités effectives de la cible, puis confirmez chaque modification par une nouvelle lecture ou une capture d’écran. La disponibilité du système natif est indépendante des autorisations.

L’autorisation d’observation couvre les sept actions de lecture `environment.computer.a11y_*`. Pour autoriser une modification précise via un outil groupé, ajoutez l’action de la plateforme (par exemple `environment.computer.uia_invoke` ou `environment.computer.atspi_do_action`) au plafond d’autorisations du montage. Les références conservées vers des nœuds et des plages de texte restent liées à leur montage et à leur exécution d’origine. Vérifiez si les résultats ont été tronqués avant de conclure à l’absence d’un nœud.

Les lectures et les modifications sémantiques suivent les mêmes règles d’accès Computer lors d’une prise de contrôle. Après restitution, une modification native exige une nouvelle capture d’écran suivie d’une nouvelle décision du modèle. Une lecture sémantique, une projection ou une relecture après modification ne remplace pas cette capture. Si le résultat d’une modification native est inconnu, vérifiez l’état réel de la cible avant de réessayer.

### Mode de coordonnées de Computer

Si le modèle renvoie des positions relatives, ajoutez ce fragment à la configuration de l’agent :

```json
{"toolsets":{"computer":{"enabled":true,"config":{"coordinate_space":"normalized_1000"}}}}
```

Transmettez directement des positions comprises entre 0 et 1000. Les outils les convertissent en pixels de la capture d’écran, y compris pour les deux extrémités d’un glisser-déposer. Pour les modèles qui renvoient des pixels, utilisez le mode par défaut `pixels`. Les distances de défilement et la saisie clavier restent inchangées. Vérifiez le résultat dans l’application après chaque action.

### Prérequis pour accéder au bureau

Activez `desktop: true` et `desktop_assistance: true` dans la recette pour permettre à une personne d’afficher le bureau et d’en prendre le contrôle dans Console. Configurez séparément les outils Computer de l’agent et les autorisations du montage. Si votre application souhaite que l’agent puisse demander explicitement de l’aide, fournissez-lui un outil personnalisé. Préparez un point d’accès compatible avec desktop-access v2 en suivant le [guide des fournisseurs](../environments/providers.md).

Pour Docker, configurez `desktop_viewer_url`, par exemple `wss://desktop.example/{container_id}/websockify`, avec un routage vers le port 6081 de chaque conteneur. Cette route est distincte des accès au moteur Docker et à Envd. Le protocole WS sans chiffrement est accepté uniquement sur l’interface de bouclage. Pour E2B, utilisez un modèle de bureau préparé automatiquement ou un modèle personnalisé compatible ; le modèle `desktop` standard ne suffit pas. Les autres fournisseurs utilisent leur superviseur déjà déployé et leurs propres routes. Ouvrir la visionneuse ne démarre pas l’environnement et ne prolonge pas sa durée de vie.

### Prendre et rendre le contrôle du bureau

1. Dans une conversation interactive, sélectionnez l’icône **Bureau** à côté de **Navigateur**. Le panneau de droite affiche automatiquement le montage d’environnement sélectionné en lecture seule.
2. Choisissez **Prendre le contrôle** pour vous réserver les commandes Computer. Service bloque les nouveaux appels Computer et active la saisie une fois l’autorisation obtenue. Les appels déjà admis peuvent se terminer, y compris en envoyant des actions.
3. Utilisez le bureau : les opérations de fichiers, le shell, les processus, les scripts, les autres bureaux et le travail du modèle de l’agent se poursuivent.
4. Si vous êtes actif sur le bureau, Console renouvelle votre droit de contrôle à l’approche de l’échéance. En cas d’inactivité, Console vous avertit avant son expiration. Pour continuer, utilisez le bureau ou choisissez **Renouveler le contrôle**. La durée par défaut est de cinq minutes. Les opérateurs règlent cette durée et les bornes des demandes via `control.desktop_control_seconds`, `control.desktop_control_min_seconds` et `control.desktop_control_max_seconds`.
5. Lorsque vous avez terminé, choisissez **Rendre le contrôle**. Service révoque la saisie et confirme le relâchement des touches et des boutons maintenus avant de rouvrir le canal Computer.

Fermer la visionneuse ou la page déconnecte cette visionneuse. Le contrôle reste en place jusqu’à sa restitution explicite ou à l’expiration du droit de contrôle. Les autorisations de connexion de courte durée se renouvellent indépendamment de ce droit. Une seule identité à la fois contrôle un bureau natif, même si plusieurs alias d’environnement ou plusieurs fils se le partagent. Les visionneuses en lecture seule restent indépendantes. Le contrôle du navigateur suit son propre cycle de vie.

Chaque requête ordinaire au modèle indique l’état actuel de l’accès Computer pour les montages connus de bureaux natifs, séparément des autorisations et de la disponibilité du bureau. Si l’agent voit qu’une personne a la main, il peut appeler `computer_notify(alias="workspace")` pour être averti à la restitution sans tenter d’action bloquée. Un appel Computer bloqué pendant la prise de contrôle inscrit aussi automatiquement l’agent à cette notification. Les inscriptions sont dédupliquées par fil et par prise de contrôle. Une inscription après restitution renvoie `already_available` et ne vaut pas pour une prochaine prise de contrôle. L’agent peut continuer un autre travail ou terminer son tour sans interroger l’état en boucle. À la fin de la prise de contrôle, y compris si elle est annulée avant l’activation de la saisie, la boîte de réception existante transmet une seule notification aux appelants éligibles. Une prise de contrôle ultérieure n’efface pas cet événement. La notification invite l’agent à vérifier l’état actuel de l’accès Computer : le bureau a pu redevenir indisponible et la notification ne crée aucune nouvelle inscription. L’agent doit observer le bureau dans son état actuel et prendre une nouvelle décision avec le modèle avant d’envoyer une action. Les anciens gestes ne sont pas rejoués. Un sous-agent dont l’exécution est terminée n’est pas redémarré. Les questions et approbations en attente nécessitent toujours le lot complet de réponses habituel.

Si la révocation de l’accès de la visionneuse ou le relâchement des touches et boutons maintenus ne peut pas être confirmé, l’accès Computer reste bloqué jusqu’au rétablissement d’un état confirmé. Les appels Computer de l’agent qui ont échoué ou ont été abandonnés ne retardent pas la prise de contrôle. Ces règles couvrent les appels Computer gérés, y compris ceux effectués dans CodeAct. Les autres processus du système invité, l’automatisation graphique lancée via Shell et les clients indépendants continuent de fonctionner.

### Mettre à niveau le contrôle du bureau

[Suivez la procédure de mise à niveau coordonnée du contrôle du bureau](upgrade-notes.md#desktop-control-cutover).

### Bureaux Sprites préparés automatiquement

1. Ajoutez un fournisseur Sprites avec son organisation et un jeton qui autorise la gestion des labels de propriété, l’exécution, la suppression et la configuration des URL.
2. Créez un modèle avec **Environnement de bureau** activé.
3. Créez une instance. Chaque nouveau Sprite installe Envd, les dépendances du bureau et Chrome. Console affiche la progression. Vous pouvez revenir plus tard pour la consulter ou relancer une installation dont l’échec est confirmé.
4. Une fois l’instance prête, choisissez **Afficher le bureau** pour obtenir une capture. Pour interagir avec le bureau, utilisez sa prise de contrôle depuis une conversation.

Pendant la mise en veille, un Sprite existant conserve ses fichiers et son installation. Un nouveau Sprite effectue sa propre installation. En cas d’échec, le fournisseur conserve la cible créée pour que vous puissiez relancer explicitement l’installation ou la supprimer. Sprites ne propose pas d’arrêt explicite. L’accès depuis le navigateur utilise des autorisations temporaires et l’authentification VNC ; le jeton de l’API cloud reste dans Service.
