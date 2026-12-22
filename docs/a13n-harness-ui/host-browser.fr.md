---
title: Utiliser le navigateur de l’hôte
description: Automatisez Chromium sur un hôte Linux ou macOS, prenez la main pour vous connecter à un site et annotez des captures d’écran pour l’Agent.
---

Utilisez le navigateur de l’hôte lorsque l’Agent doit agir sur un site ou que vous voulez examiner une page ensemble. Commencez par [démarrer la WebUI](webui.md#start-the-server). Ce navigateur fonctionne sur le serveur, séparément du navigateur qui affiche la WebUI.

## Naviguer sur l’hôte

**Browser** permet à l’Agent de naviguer avec Chromium sur le serveur pendant que vous observez sa fenêtre native. Linux affiche un bureau privé partagé. macOS affiche uniquement la fenêtre du navigateur appartenant à la conversation. La navigation exige un hôte Linux ou macOS, le partage de l’ordinateur et un Run en mode Full Control. Sous Windows, un navigateur peut afficher un hôte compatible, mais Windows ne peut pas héberger ce bureau.

### Première configuration

1. [Installez les composants de l’hôte](#install-host-components) sur le serveur qui exécute la WebUI. Les appareils clients n’ont besoin que d’un navigateur ordinaire. Laissez le partage de l’ordinateur activé au démarrage de la WebUI.
2. Démarrez la WebUI avec `browser.mode: auto`, la valeur par défaut. Harness UI détecte les composants installés et prépare le navigateur partagé. Vérifiez l’état du runtime et ses composants dans **Settings → Environments → Host browser**. Si le démarrage échoue, corrigez l’erreur et utilisez **Retry browser startup**.
3. Démarrez une conversation en **Full Control** et demandez à l’Agent de naviguer. Un Run reçoit les outils du navigateur si celui-ci est prêt à son admission. La première navigation ou création d’onglet ouvre la fenêtre de la conversation. Vous pouvez aussi choisir **Browser → Open browser**, même pendant un Run.
4. La première utilisation du navigateur en direct ouvre le panneau sans déplacer le focus clavier. Si Files ou Changes est ouvert, ou sur un écran étroit, choisissez **View browser**. Fermer le panneau laisse le navigateur actif et empêche sa réouverture automatique pendant ce Run.
5. Pour une connexion ou une intervention manuelle sous Linux, sélectionnez **Take control**, terminez l’action, puis choisissez **Hand back to Agent**. Sous macOS, choisissez **Pause automation**, utilisez le navigateur en local sur le Mac, puis sélectionnez **Resume automation**.

Activez **Navigateur de l’hôte** dans **Environnements** pour la conversation. Utilisez **Settings → Environments → Host browser** pour choisir le mode global Auto ou Disabled et remplacer le chemin de l’exécutable. Enregistrez, puis redémarrez. Les conversations ordinaires, les fichiers et le shell n’allouent pas de page de navigateur. Le démarrage du navigateur ne retarde pas un Run. Si le navigateur est indisponible, l’Agent reçoit le motif et continue sans les outils associés. Après rétablissement, lancez un nouveau Run pour utiliser le navigateur ; les outils d’un Run actif restent inchangés.

### Installer les composants sur l’hôte

**Linux :** installez Chrome, Chromium ou Edge selon les instructions de votre distribution ou du fournisseur. Sous Debian ou Ubuntu, préparez TigerVNC avec :

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends tigervnc-standalone-server
```

Commandes de fenêtre et redimensionnement TigerVNC facultatifs :

```bash
sudo apt-get install --no-install-recommends openbox x11-xserver-utils
```

Installez Chrome, Chromium ou Edge séparément : les commandes ci-dessus ajoutent la couche d’affichage VNC et le gestionnaire de fenêtres. Harness inclut cdp-use et génère les mots de passe VNC ainsi que les données d’authentification X11. Aucune configuration séparée de Node.js, `vncpasswd`, `xauth` ou websockify n’est nécessaire. Avec Docker, installez les composants dans l’image ou le conteneur du serveur. Exécutez vous-même les éventuelles **Manual installation commands** dans un shell sur l’hôte.

Exécutez le navigateur en tant qu’utilisateur non root avec le sandbox Chromium activé. Le compte root exige `--browser-no-sandbox` ou `A13N_HARNESS_UI_BROWSER_NO_SANDBOX=1` pour désactiver explicitement la protection du sandbox Chromium. `--browser-sandbox` prend le pas sur cette variable. WayVNC et Sway requièrent de toute façon un compte non root.

**macOS :**

1. Installez Chrome, Chromium ou Edge et lancez Harness UI sous le compte connecté au bureau.
2. Choisissez **Browser → Open browser** pour ouvrir une fenêtre. Chromium est le seul composant navigateur requis.
3. Pour l’aperçu facultatif sous macOS 14 ou ultérieur, accordez l’autorisation d’enregistrement de l’écran à l’application qui exécute Harness UI. **Open Mac Screen Recording settings** ouvre les paramètres de l’hôte où accorder l’autorisation.
4. Gardez le Mac déverrouillé et la fenêtre du navigateur visible. Après avoir accordé l’autorisation ou déverrouillé le Mac, choisissez **Reconnect**. Si macOS le demande, redémarrez l’application hôte.

L’aperçu capture uniquement la fenêtre créée par Harness UI pour la conversation, y compris la véritable barre d’adresse. L’automatisation reste disponible si l’autorisation manque ou si la capture échoue. L’aperçu reste en lecture seule : il ne transmet ni le clavier, ni la souris, ni le presse-papiers. Le partage d’écran et les mots de passe VNC sont inutiles ; les anciens identifiants VNC enregistrés et l’ancienne variable d’environnement de mot de passe ne sont plus utilisés.

La capture se limite à la fenêtre de conversation liée, à l’exclusion du bureau, du navigateur personnel et des fenêtres d’autres conversations. Les fenêtres contextuelles séparées et les boîtes de dialogue natives restent hors de l’aperçu. Si la fenêtre associée est fermée ou introuvable, utilisez **Reset browser** pour rétablir l’aperçu. Utilisez le zoom local. Vous pouvez redimensionner la zone d’affichage de la page pendant la prise de contrôle, sans changer la résolution physique.

### Détecter et choisir les exécutables

La sélection automatique privilégie Chrome, puis Chromium et Edge parmi les navigateurs installés. Linux cherche dans le `PATH` du serveur ; macOS consulte `/Applications` et `~/Applications`. Installez les programmes manquants avant de choisir **Scan** ou **Retry browser startup**. Redémarrez le serveur après avoir modifié son `PATH`.

| Affichage sous Linux | Composants requis                                   | Redimensionnement                           |
| -------------------- | --------------------------------------------------- | ------------------------------------------- |
| TigerVNC, recommandé | `Xtigervnc` ou `Xvnc`                               | Prise en charge facultative de RandR/xrandr |
| x11vnc               | x11vnc et Xvfb                                      | Bureau de taille fixe                       |
| WayVNC               | WayVNC compatible, Sway sans écran, compte non root | Bureau dynamique                            |

La détection automatique choisit le premier adaptateur complet dans cet ordre. WayVNC nécessite des sockets Unix privés et un mode d’affichage sans saisie. Les bureaux Linux disposent de répertoires privés et dédiés pour l’affichage et le runtime, isolés du bureau des utilisateurs connectés. Un gestionnaire de fenêtres X11 comme Openbox, Fluxbox, IceWM ou twm permet de déplacer et de fermer les fenêtres. La navigation de base fonctionne sans lui.

Pour remplacer le chemin, ouvrez **Settings → Environments → Host browser**, choisissez un exécutable détecté ou **Other** et saisissez un chemin absolu. Enregistrez, puis redémarrez. **Automatic** efface la sélection personnalisée. Un chemin explicite invalide échoue immédiatement et fait ressortir l’erreur de configuration. **Scan** analyse le brouillon et actualise l’état des composants requis et facultatifs, sans enregistrer ni démarrer le navigateur. Même après une détection réussie, une bibliothèque partagée manquante ou des permissions d’affichage insuffisantes peuvent empêcher le démarrage.

**Active configuration** indique les réglages utilisés par l’application. Les modifications enregistrées prennent effet au redémarrage de Harness UI. **Retry** utilise la configuration active sans ouvrir de pages de conversation.

Sous macOS, les paramètres proposent un interrupteur facultatif **Window preview**. Les exécutables et mots de passe VNC ne concernent que Linux.

Le profil partagé se trouve dans `<data_root>/browsers/profile`, en général `~/.a13n-harness-ui/data/browsers/profile`. Son emplacement ne se règle pas séparément. Les conversations et Projects partagent une seule instance et un seul profil Chromium, avec des fenêtres et onglets d’Agents distincts. Les profils personnels ne sont pas importés ; les répertoires de profils existants ne sont ni déplacés ni fusionnés.

Sous Linux, le navigateur géré utilise un stockage de mots de passe simple pour ne pas attendre le déverrouillage du trousseau. Les mots de passe et cookies enregistrés **ne sont pas protégés par le trousseau de l’OS**. Protégez le profil et ses sauvegardes comme des identifiants. Le trousseau système et le stockage des identifiants sous macOS restent inchangés. Redémarrez Harness UI après la mise à jour pour appliquer ce comportement. Le profil est conservé, mais une nouvelle connexion peut être nécessaire sur les sites dont les données de connexion étaient chiffrées par le trousseau.

### Démarrer et piloter le navigateur

L’affichage démarre en lecture seule. Sous Linux, **Take control** met en pause les outils de navigation et la collecte des pages dans toutes les conversations, puis donne le focus à la fenêtre de cette conversation. Un seul panneau peut transmettre les entrées à la fois. **Hand back to Agent** révoque les entrées humaines et impose une nouvelle observation de la page. Vous pouvez rendre la main depuis une autre conversation, même sans onglet ouvert. Prendre la main depuis une autre conversation transfère les entrées et donne le focus à sa fenêtre. Les outils de navigation de tous les Agents restent en pause.

Chaque requête au modèle contient un bref état de disponibilité du navigateur. Pendant la prise de contrôle, l’Agent peut appeler `browser_notify_on_handback` pour demander un rappel, sans accéder à la page ni attendre. Un appel bloqué à un outil de page enregistre le même rappel. Les demandes répétées sont regroupées. Si vous avez déjà rendu la main, l’outil indique que le navigateur est disponible, sans créer de notification future. L’Agent peut terminer les tâches indépendantes ou finir son tour sans interroger l’état en boucle. La restitution ne notifie que les conversations concernées, y compris celles dont le tour est terminé. L’Agent peut alors observer de nouveau la page et reprendre le travail pertinent. Les approbations en attente nécessitent toujours votre décision. L’arrêt, l’archivage et l’effacement du contexte annulent les avis en attente. Ces avis résident dans le serveur et le runtime du navigateur en cours d’exécution. Les Goals terminés le restent.

Pour changer d’appareil, ouvrez le même Thread dans un autre navigateur, puis sélectionnez **Take control here**. Le précédent contrôleur perd la saisie tandis que l’Agent reste en pause. Le simple fait d’ouvrir le Thread reste sans effet sur le contrôle. Après une déconnexion, choisissez **Reconnect control** pour reprendre la main en maintenant l’Agent en pause, ou **Hand back to Agent** pour relancer l’automatisation.

La barre d’outils indique **Taking control…** pendant la fin des opérations en cours, puis **Connecting control…** et **Waiting for the first frame…**. Attendez **You have control** avant de saisir du texte ou de cliquer. La connexion peut garder l’image précédente avec un message d’attente. En cas d’expiration du délai, vous pouvez réessayer. Vous pouvez aussi rendre la main si la connexion est encore en cours ou a échoué.

Sous macOS, choisissez **Pause automation** avant d’interagir avec le navigateur directement sur le Mac. Cette action met aussi en pause les outils et la collecte des pages de toutes les conversations. Choisissez **Resume automation** quand vous avez terminé. L’Agent doit observer la page actualisée avant de continuer. Fermer le panneau laisse l’automatisation en pause. L’aperçu WebUI reste en lecture seule du début à la fin.

Sous Linux, cliquez sur le bureau distant avant de saisir du texte. Les méthodes de saisie locales composent le texte sur votre appareil puis collent le texte validé dans le champ distant. Le champ doit accepter le collage et l’hôte doit posséder les polices adaptées. Le transfert Unicode sous Linux requiert un serveur avec presse-papiers étendu, comme TigerVNC ou WayVNC. La version testée de x11vnc n’en dispose pas.

Pendant la prise de contrôle sous Linux, les presse-papiers texte des bureaux au premier plan sont synchronisés jusqu’à 65 536 caractères. HTTPS ou localhost et l’autorisation d’accès au presse-papiers du navigateur sont requis. Les raccourcis Command du client deviennent des raccourcis Ctrl sous Linux. Rendre la main, se déconnecter ou fermer le panneau arrête la synchronisation. Le pont de presse-papiers distant transfère uniquement du texte brut. Les boîtes de dialogue de fichiers parcourent les fichiers de l’hôte.

Après avoir pris la main, ouvrez **Display**. Choisissez **Page viewport**, puis sélectionnez un format, changez l’orientation ou saisissez une taille en pixels CSS pour contrôler la mise en page responsive. La largeur minimale de Chromium peut dépasser celle d’un préréglage de téléphone ; le panneau indique la taille réelle. Le redimensionnement conserve la page et la connexion sans émuler de téléphone, d’agent utilisateur ni d’appareil tactile.

Sur un écran Linux redimensionnable, choisissez **Desktop** pour modifier la taille du framebuffer virtuel. Avec x11vnc/Xvfb, le framebuffer reste fixe et la zone d’affichage de la page s’ajuste à l’intérieur. **Match panel** reprend une fois la taille du panneau. **Auto-fit** suit cette taille quand vous l’activez pendant la session de contrôle en cours, sans prolonger sa durée. **Viewer zoom** change uniquement le zoom de l’aperçu, y compris en lecture seule. Pour définir la taille initiale du bureau Linux dans `config.yaml`, renseignez `browser.default_display_size: {width: 1280, height: 800}`, enregistrez et redémarrez.

| Action                                                        | Résultat                                                                                              |
| ------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Fermer le panneau, changer de conversation ou terminer le Run | Le navigateur continue à fonctionner                                                                  |
| **Browser options → Close conversation tabs**                 | Ferme les fenêtres actuelles et conserve l’association du Run pour lui permettre de rouvrir des pages |
| **Reset browser**                                             | Recrée la fenêtre de la conversation à un emplacement visible                                         |
| **Reconnect**                                                 | Reconnecte l’aperçu sans redémarrer Chromium                                                          |
| Fermer le dernier onglet de la conversation                   | L’association reste active ; l’Agent ou **Open browser** peut rouvrir un onglet                       |
| Quitter Chromium ou perdre un processus d’affichage requis    | Le runtime partagé et toutes les fenêtres s’arrêtent                                                  |

Si seule la connexion de contrôle est perdue, Harness UI se reconnecte au même Chromium et rattache les onglets de conversation encore ouverts. Avant de répéter une action interrompue, observez la page pour vérifier son résultat. Harness UI ne la rejoue pas.

Après une réinitialisation ou une panne du runtime, une nouvelle session s’ouvre en lecture seule. Sélectionnez **Try again** après l’arrêt du runtime partagé. Envoyez une nouvelle requête dans la conversation touchée pour utiliser la fenêtre de remplacement. Les anciennes actions ne sont pas rejouées et les outils en attente échouent aussitôt. La réinitialisation d’une conversation ne ferme pas les fenêtres des autres. Un incident peut entraîner la perte des données de page non enregistrées. Au redémarrage du serveur, le mode Auto prépare de nouveau le navigateur partagé. Fermer un onglet pendant la prise de contrôle laisse l’automatisation en pause. **Close conversation tabs** rend également la main si cette conversation détient le contrôle.

Sous Linux, la personne aux commandes peut voir et manipuler d’autres fenêtres du bureau privé partagé. Sous macOS, l’aperçu est limité à une fenêtre, mais les connexions aux sites, mots de passe enregistrés et préférences restent partagés via le profil Chromium. Les droits et le réseau du navigateur relèvent de l’hôte, hors de l’isolation du sandbox. Linux utilise noVNC. Sa notice de licence et de sources est disponible à `/assets/LICENSE.noVNC`, et les autres notices incluses à `/third-party-licenses.txt`.

### Capturer et annoter une capture d’écran

1. Dans un panneau Browser connecté, cliquez sur l’icône d’appareil photo **Capture and annotate screenshot**. L’image locale du bureau Linux ou de la fenêtre macOS se fige avec les commandes du navigateur, tandis que le navigateur continue à fonctionner.
2. Recadrez l’image ou ajoutez des flèches, des formes, des marques à main levée, du texte ou de la mosaïque avec une souris, un stylet ou le doigt. Utilisez **Opaque redaction** pour masquer les informations privées : la mosaïque est un effet visuel.
3. Utilisez **Select** ou le sélecteur **Annotations** pour choisir un élément. Déplacez-le, redimensionnez-le, supprimez-le avec Suppr ou ajustez sa position avec les flèches (Maj pour un déplacement plus grand). Ctrl/Cmd+Z annule ; Ctrl/Cmd+Shift+Z rétablit. Maj contraint les proportions ou les angles des formes et des flèches.
4. Validez le texte avec Ctrl/Cmd+Enter ou annulez-le avec Échap. En dehors de la saisie de texte, **Copy PNG** ou Ctrl/Cmd+Enter copie le résultat et remet le focus sur la conversation.
5. Collez explicitement l’image dans la zone de saisie, vérifiez la pièce jointe, ajoutez vos consignes, puis envoyez.

Vous pouvez capturer l’écran sans prendre la main, pendant que l’Agent travaille. L’éditeur suspend uniquement la saisie distante et la synchronisation du texte de ce panneau. La copie attend la fin des écritures de texte déjà demandées au presse-papiers. Collez explicitement l’image dans la zone de saisie lorsque vous voulez l’envoyer.

Les dimensions du PNG suivent le recadrage en pixels source, indépendamment du zoom de l’aperçu ou de la densité de l’écran. Le clavier permet de modifier les marques existantes ; leur création et le recadrage nécessitent un dispositif de pointage. Un échec de copie ou d’export conserve les modifications. Réessayez ou utilisez **Download PNG**, qui laisse l’éditeur ouvert. La fermeture demande confirmation si elle efface du texte ou l’historique d’annulation et de rétablissement. Le collage dans la conversation suit les limites habituelles des pièces jointes.

## Navigateur de l’appareil

Activez **Contrôle du navigateur** lors de la [connexion d’un appareil](environments-and-projects.md#connect-and-approve-envd). Si l’appareil est déjà associé, redémarrez Envd avec la commande habituelle en ajoutant `--browser auto` ou définissez `A13N_ENVD_BROWSER_MODE=auto`.

Pour utiliser les onglets ouverts, activez le débogage à distance dans `chrome://inspect/#remote-debugging` sur l’appareil et acceptez la demande de connexion. Si aucun point de connexion n’est détecté, le mode `auto` ouvre le navigateur avec un profil distinct.

Dans **Environnements** de la conversation, activez **Navigateur** à côté de l’appareil, choisissez **Navigateur par défaut** et appliquez les modifications.
