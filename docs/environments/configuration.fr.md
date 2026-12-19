---
title: Configurer les fournisseurs
description: Créez et validez les configurations de fournisseurs, les recettes et les identifiants pour provisionner des environnements locaux, conteneurisés ou cloud et vous y connecter.
---

Commencez par choisir un [backend](index.md#choose-a-backend). Préparez séparément les paramètres de la cible, les réglages du compte et les identifiants :

| Entrée                                          | Contenu attendu                                               | Exemple                                                     |
| ----------------------------------------------- | ------------------------------------------------------------- | ----------------------------------------------------------- |
| Configuration de la cible (`environment_model`) | Réglages de l’espace de travail et de l’exécution             | Répertoire racine, montages de conteneur, méthodes requises |
| Configuration du compte (`configuration_model`) | Adresse du backend et choix du compte                         | Docker Engine, domaine E2B, point d’accès HTTP              |
| Identifiant (`credential_model`)                | Secret d’accès courant                                        | Clé API ou jeton HTTP EIP                                   |
| Ressource d’exécution partagée                  | Connexion active ou environnement d’exécution géré par l’hôte | Appareil Local Envd partagé                                 |
| `EnvironmentState`                              | Référence sauvegardée de la cible choisie                     | Identité d’un conteneur ou d’un sandbox                     |

Appelez `definition.execution_connector(recipe, configuration=..., credential=..., state=...)` pour valider ces entrées et construire un connecteur. Appelez `open()` quand vous êtes prêt à acquérir les ressources d’exécution. Pour emprunter une connexion de l’hôte, passez `runtime=...` avec les réglages du compte et omettez `credential`.

La création ou le démarrage de cibles gérées se fait séparément : `management.open_provider(configuration=..., credential=...)` acquiert le client de gestion. Suivez [Cycle de vie et état](lifecycle.md) pour cette procédure. Sauvegardez l’état de la cible pour les prochaines connexions et gardez les clients actifs en mémoire. Pour poursuivre une Session Envd en cours, fournissez un [indice de reprise de Session](remote-envd.md#state-concurrency-and-recovery) distinct.

Les sections suivantes expliquent les choix propres à chaque backend. Consultez la [référence générée des champs](configuration-reference.md) pour les schémas complets, les valeurs par défaut et les limites numériques.

## Connexions sortantes de l’hôte

Pour utiliser un proxy HTTP, définissez `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` ou `NO_PROXY` dans l’environnement du processus hôte. Les variantes en minuscules sont également acceptées. Ces réglages acheminent les connexions HTTP gérées par l’hôte. Configurez séparément le [trafic sortant de la Session](../a13n-envd/egress.md) pour les commandes exécutées sur l’appareil.

Gardez la vérification TLS active et utilisez une AC de confiance pour les points d’accès HTTPS privés. Définir `A13N_OUTBOUND_TLS_VERIFY=false` avant de construire un client HTTP géré désactive les vérifications du certificat et du nom d’hôte. Les clients existants ou fournis, les SDK tiers et les transports WebSocket conservent leurs propres réglages TLS. Consultez [Envd distant](remote-envd.md#connect-to-an-existing-http-daemon) pour la configuration du point d’accès et de l’AC.

## Direct Local

1. Réglez `root.path` sur un répertoire absolu existant de l’hôte, comme dans le [démarrage rapide](getting-started.md).
2. Gardez la configuration par défaut limitée aux fichiers, ou ajoutez les exécutables autorisés en suivant [l’exemple de commande](commands.md).
3. Pour la syntaxe shell, ajoutez un profil avec un identifiant unique, un exécutable en chemin absolu, éventuellement des arguments fixes, et un dialecte `posix` ou `powershell`. Activez explicitement le mode login pour un shell POSIX qui le permet. Les profils PowerShell ne proposent pas ce mode.
4. Choisissez l’accès aux variables d’environnement. `inherit_environment` vaut false par défaut. Un `allowed_environment_keys` vide refuse toute définition ou suppression explicite. Listez les clés autorisées ou passez `None` pour toutes les autoriser.

La configuration de la racine autorise l’écriture. Pour n’exposer que la consultation dans un montage Harness, retirez les actions d’écriture du plafond de permissions du montage. Direct Local utilise le compte de l’hôte sans sandbox système. Il est sans état : son connecteur utilise `state=None`.

Les limites de ressources du fournisseur s’appliquent aux données de fichiers, aux processus concurrents, à la durée réelle des commandes et aux sorties conservées. Elles sont distinctes des limites d’affichage des outils. Consultez leurs valeurs par défaut dans la [référence des champs](configuration-reference.md).

## Local Envd

Configurez Local Envd à deux niveaux :

1. **Démarrer l’appareil.** Fournissez au runtime de l’hôte un `LocalEnvdLaunchConfiguration` : identité d’exécution, sandbox de fichiers, mode réseau, répertoire par défaut, racines d’exécutables, profils shell et limites de ressources. Les racines d’exécutables et les profils shell sont initialement vides. Le [périmètre de l’hôte](../a13n-envd/isolation.md) détermine les fonctions d’isolation disponibles.
2. **Choisir chaque Session et sa vue de répertoire.** Dans `LocalEnvdEnvironmentConfiguration.session`, définissez les règles de démarrage : répertoire de travail, sandbox, `egress_mode`, `egress`, cycle de vie et choix des commandes. Le `working_directory` externe sélectionne la vue de répertoire ; `required_methods` et `expected_boundary` valident l’exécution obtenue. Un propriétaire de Session partagé côté hôte permet à plusieurs vues d’emprunter la même Session. La politique de fichiers détermine les accès du worker ; le répertoire de la vue détermine seulement le point de départ du travail.

Si le répertoire de travail est omis, le répertoire par défaut de l’appareil s’applique. Un hôte qui sauvegarde les choix d’exécution résout un répertoire explicite avant d’accepter du travail. Les limites de sortie doivent être cohérentes : les aperçus tiennent dans chaque flux, chaque Session réserve les deux flux et les tampons des Sessions tiennent dans le quota de l’appareil.

Gardez le `LocalEnvdProviderRuntime` partagé actif jusqu’à la fermeture de toutes les exécutions qui l’empruntent, puis fermez-le séparément ou quittez son contexte asynchrone. La fermeture d’une exécution libère son emprunt. Le propriétaire d’une Session partagée la détache au dernier emprunt libéré et conserve l’état de reprise. Local Envd est disponible pour les intégrateurs de la bibliothèque et dans Harness UI. Service ne propose pas ce fournisseur.

## Docker

Consultez [Exécution Docker](providers.md#docker-runtime) pour les réglages de la cible, les prérequis d’image et les clients Engine partagés. Dans la référence des champs, `DockerRecipe` sert à gérer la cible et `DockerEnvironmentConfiguration` à se connecter à la cible sélectionnée.

## Fournisseurs cloud

Pour les réglages de compte, les identifiants, les différences d’exécution et la préparation des bureaux, consultez [Fournisseurs cloud](cloud-providers.md). La [référence des champs](configuration-reference.md#cloud-providers) sépare les paramètres Harness à cible fixe des recettes de gestion Service, qui peuvent préparer automatiquement des images ou des snapshots. Construire un connecteur ne crée pas de cible facturable.

### E2B

Pour la configuration et les limites du backend, consultez [E2B](cloud-providers.md#e2b-runtime).

### Daytona

Pour la configuration et les limites du backend, consultez [Daytona](cloud-providers.md#daytona).

### Modal

Pour la configuration et les limites du backend, consultez [Modal](cloud-providers.md#modal).

### Vercel Sandbox

Pour la configuration et les limites du backend, consultez [Vercel Sandbox](cloud-providers.md#vercel-sandbox).

### Fly.io Sprites

Pour la configuration et les limites du backend, consultez [Fly.io Sprites](cloud-providers.md#flyio-sprites).

### boxd

Pour la configuration et les limites du backend, consultez [boxd](cloud-providers.md#boxd).

### kosa8

Pour la configuration et les limites du backend, consultez [kosa8](cloud-providers.md#kosa8).

## Envd distant sur HTTP ou WebSocket

1. Enregistrez ou sélectionnez l’appareil géré à l’extérieur. `RemoteEnvdStateData.device_id` l’identifie.
2. Définissez les règles de démarrage dans `RemoteEnvdEnvironmentConfiguration.session`, avec `egress_mode` facultatif et `egress` ne contenant que des références. Définissez `working_directory` au niveau externe pour la vue de répertoire, ainsi que `required_methods` et, au besoin, `expected_boundary`. Les droits de la Session doivent rester sous le plafond du déploiement du démon.
3. Fournissez les réglages de transport. HTTP utilise un `endpoint` et un `HttpEnvdCredential` distinct. WebSocket utilise le connecteur ou runtime authentifié de l’hôte.
4. Ouvrez une exécution pour acquérir la Session, puis fermez-la après utilisation. Le propriétaire externe reste chargé du provisionnement, de l’arrêt, de la destruction et du maintien en vie de la cible.

HTTP utilise par défaut 10 secondes pour l’initialisation, 30 secondes pour chaque requête et 32 requêtes en vol. Les liens privés en clair exigent une activation explicite. Par défaut, WebSocket attend la connexion pendant 10 secondes ; le runtime côté hôte gère la connexion et les réglages du protocole. Ces délais du fournisseur sont distincts des valeurs par défaut du client bas niveau.

Consultez [Envd distant](remote-envd.md) pour mettre en place le transport, ou le [client EIP Python](../a13n-envd/python-client.md) pour travailler directement sur les Sessions.
