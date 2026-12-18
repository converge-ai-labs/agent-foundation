---
title: Installation et mises à jour
description: Installez Harness UI avec uv tool install pour obtenir le TUI et la WebUI, vérifiez l’installation et mettez-la à jour.
---

Installez le paquet publié pour une utilisation courante. Il comprend à la fois l’interface terminal et les ressources WebUI précompilées. Installez [uv](https://docs.astral.sh/uv/getting-started/installation/) avant de poursuivre.

## Installer Harness UI

1. Installez Harness UI dans un environnement d’outil dédié :

   ```console
   uv tool install a13n-harness-ui
   ```

2. Vérifiez que votre shell trouve la commande :

   ```console
   a13n-harness-ui --help
   ```

   L’aide doit afficher la syntaxe et les sous-commandes. Si le shell ne trouve pas la commande, lancez `uv tool update-shell`, redémarrez le shell, puis réessayez.

3. Ouvrez le répertoire dans lequel l’Agent doit travailler et lancez Harness UI :

   ```console
   cd your-repository
   a13n-harness-ui
   ```

   Remplacez `your-repository` par votre répertoire. Au premier lancement, suivez le guide pour [configurer votre premier Agent](setup.md). Il se termine par un message de test qui vérifie la connexion au modèle indépendamment des outils de fichiers et de shell.

## WebUI

Pour utiliser la même installation depuis un navigateur, exécutez :

```console
a13n-harness-ui webui
```

Ouvrez le lien de connexion affiché et laissez le serveur tourner au premier plan. La WebUI dispose de son propre assistant de configuration. Le partage des fichiers et du terminal natifs de l’hôte est activé par défaut. Lancez `a13n-harness-ui webui --no-share-computer` pour le désactiver. Consultez le guide [WebUI](webui.md) avant de partager l’accès.

### Prérequis de Browser Use

Le navigateur de l’hôte, facultatif, fonctionne sur l’hôte Linux ou macOS de la WebUI, indépendamment de votre navigateur client. Il exige un navigateur compatible et les permissions d’affichage ou de bureau propres à la plateforme. Suivez la [configuration du navigateur de l’hôte](host-browser.md#first-time-setup) pour vérifier les prérequis, l’installer et ouvrir une première page. `--no-share-computer` désactive ce navigateur ainsi que le partage natif des fichiers et du terminal.

## Mettre à jour

Mettez à jour ensemble toutes les installations qui partagent un répertoire de données :

1. Arrêtez leurs processus TUI et WebUI.

2. Pour une installation effectuée avec `uv tool`, lancez :

   ```console
   a13n-harness-ui update
   ```

   La commande exige `uv` dans le `PATH` et ne demande pas de confirmation supplémentaire. Sous Windows, elle ouvre une fenêtre de mise à jour puis s’arrête pour permettre le remplacement de l’exécutable. Attendez le message de réussite dans cette fenêtre, puis appuyez sur Entrée pour la fermer. Sous macOS et Linux, attendez simplement la fin de la commande.

   Sous Linux, si le répertoire des outils uv est sur ZFS, la commande utilise par défaut `UV_LINK_MODE=copy` pour éviter les erreurs de clonage des fichiers. Définissez `UV_LINK_MODE` pour remplacer cette valeur.

   Les scripts qui ont besoin du code de sortie de l’installateur doivent appeler directement `uv tool upgrade a13n-harness-ui`. Pour une mise à jour directe sur ZFS, consultez le [dépannage des mises à jour](automation-and-troubleshooting.md#update-harness-ui-and-the-envd-runtime). Sous Windows, un code de sortie nul de la commande de mise à jour indique uniquement que la fenêtre a pris le relais. Pour les autres installations, utilisez le gestionnaire de paquets d’origine.

3. Une fois toutes les installations partagées à jour, redémarrez les applications et rechargez les pages WebUI ouvertes.

Mettez à jour toutes les installations qui partagent le répertoire de données avant de lancer la nouvelle version. Les points de contrôle actuels utilisent le codec de contenu `2`. Une ancienne application qui ne prend en charge que le codec `1` ne pourra pas les lire. Consultez les notes de version lors d’un changement majeur de format de point de contrôle et mettez à jour ensemble tous les processus qui partagent le répertoire de données. Consultez aussi ces notes avant de mélanger des versions ou de revenir à une version antérieure. Conservez une sauvegarde datant d’avant toute transition de format incompatible.

Harness UI affiche les versions disponibles dans le terminal et sous **Settings → Diagnostics → About** dans la WebUI. Pour ignorer la vérification une fois, utilisez `--no-update-check`. Pour les prochains démarrages, définissez `process.update_check: false` dans le YAML racine. Voir les [mises à jour et journaux](automation-and-troubleshooting.md#logs-updates-and-exit).

### Compatibilité des dépendances

Laissez le gestionnaire de paquets mettre à jour Harness UI et résoudre ses dépendances compatibles ensemble (Harness, Stream Protocol, Envd Client et journalisation). En cas d’échec de résolution, vérifiez et assouplissez les contraintes de version personnalisées de votre environnement.

### Runtime du sandbox

Le mode Full Control ne demande aucun téléchargement Envd. Le mode Sandbox récupère au besoin la version du démon qui correspond au paquet `a13n-envd-client` installé, y compris après une mise à jour. Pour un build depuis les sources en version `0.0.0`, fournissez explicitement un exécutable `a13n-envd` validé. Voir l’[installation d’Envd](../a13n-envd/installation.md).

## Exécuter depuis les sources

Utilisez cette procédure pour développer Harness UI ou reproduire les exemples de documentation sur `main`. Installez d’abord les prérequis indiqués dans [CONTRIBUTING.md](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md), puis exécutez :

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
make a13n-harness-ui
```

La cible Make synchronise les dépendances verrouillées, reconstruit la [compétence de configuration intégrée](skills-and-content-plugins.md#built-in-configuration-skill) et démarre sans vérifier les mises à jour. Relancez cette cible après un changement de branche. Pour reconstruire uniquement la compétence après une modification de la documentation, exécutez `make a13n-harness-ui-skills`.

Ces pages suivent `main`. Si une version publiée diffère, consultez sa documentation et ses métadonnées pour connaître les réglages pris en charge.

## Étape suivante

[Configurez votre premier Agent](setup.md), connectez votre compte de fournisseur de modèles et vérifiez que l’Agent répond.
