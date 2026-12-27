---
title: Les performances des agents sur la durée
description: Comment nous limitons le coût de lecture et d’écriture des longues conversations dans Agent Foundation, partageons la base et les connexions distantes entre tâches et profitons de l’attente des outils pour compacter le contexte.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

À chaque étape, un agent ajoute généralement quelques entrées à la fin de la conversation. Le plus simple pour les sauvegarder est de réécrire tout l’historique. Si chaque étape ajoute à peu près autant de données que la précédente, doubler le nombre d’étapes de la tâche revient à presque quadrupler le volume total des écritures.

Dans Agent Foundation, nous pouvons résumer le début de la conversation pour faire de la place à la prochaine requête au modèle. Mais l’utilisateur doit toujours pouvoir consulter les résultats d’origine des outils. Et pour reprendre l’exécution, il faut savoir quels appels ont déjà abouti et lesquels attendent encore une confirmation. Le contexte du modèle a une taille limite. L’historique que doit conserver le moteur d’exécution peut être bien plus long.

Ces derniers temps, nous avons consacré beaucoup d’efforts à limiter la quantité d’historique à traiter à chaque étape. Quand plusieurs tâches tournent en parallèle, il faut aussi tenir compte de leurs effets les unes sur les autres. Enregistrer un point de reprise n’occupe une connexion à la base de données que très brièvement. Si des dizaines de tâches le font en même temps, une autre risque de ne pas pouvoir renouveler son bail à temps. De même, quand plusieurs flux de fichiers se partagent une connexion, ils influent sur le temps d’attente d’un tout petit message de contrôle.

## Stocker et lire de longues conversations

Un [point de reprise](/blog/fr/agent-memory-and-durable-execution/) indique à quel endroit l’agent peut reprendre son travail. En local, dans Harness UI, le même point de reprise référence séparément l’état de l’exécution et l’historique à afficher. À l’ouverture d’une conversation, l’interface lit directement ce dernier sans charger l’ensemble des messages du modèle et l’état des outils nécessaires à la reprise.

L’historique à afficher se prête bien à la pagination. Les tours terminés changent rarement et peuvent être enregistrés dans des pages immuables. Le tour en cours reçoit encore des résultats d’outils et la réponse affichée en fin de conversation peut évoluer au fil de l’exécution. Nous gardons donc cette partie à part et la repaginons à chaque sauvegarde. Les résultats d’outils volumineux sont stockés séparément. La page en garde un aperçu et une référence. Nous ne lisons l’original que si l’utilisateur déplie le résultat.

Une fois le contenu paginé, nous avons comparé le temps de lecture des 64 derniers éléments de deux conversations. Chacune comptait 50 000 éléments, avec exactement le même texte à chaque position et seulement deux éléments dans le dernier tour. Nous avons simplement changé les entrées considérées comme des messages de l’utilisateur. Nous avons ainsi obtenu une conversation de 250 tours et une autre de 25 000.

Dans les deux cas, nous n’avons lu que deux pages de contenu, soit environ 64 Ko au total. La première lecture a pris 17 millisecondes. La seconde, 3,8 secondes.

La différence tenait au répertoire. Pour que l’interface puisse accéder directement à un tour, nous enregistrons le début et la fin de chaque tour ainsi qu’un aperçu de la demande et de la réponse. On peut ainsi afficher le sommaire d’une conversation sans en parcourir tout le contenu. Tant qu’il y a peu de tours, il est pratique de garder le répertoire dans un seul objet. À 25 000 tours, le manifeste et le répertoire occupaient à eux seuls 22,4 Mo après décompression.

À chaque ouverture, il fallait lire le répertoire entier. À chaque sauvegarde, il fallait le réécrire avec le dernier tour. Nous avons chronométré la décompression à part à deux reprises : elle a pris 6 et 15 millisecondes. L’essentiel du temps de lecture passait dans deux encodages du même JSON sous forme canonique, l’un pour vérifier le format stocké, l’autre pour calculer l’empreinte du contenu. Même pour remplacer les quatre derniers caractères de la dernière réponse, il fallait retraiter les aperçus des plus de vingt mille tours précédents.

![Les deux conversations de 50 000 éléments demandent de lire environ 64 Ko de contenu, mais la taille du manifeste et du répertoire augmente avec le nombre de tours](display-v2-results.svg "Figure 1. Pour lire les 64 derniers éléments, le volume de contenu varie à peine. Entre 250 et 25 000 tours, le manifeste et le répertoire d’origine passent de 0,31 Mo à 22,40 Mo.")

Nous avons donc appliqué au répertoire la solution déjà utilisée pour le contenu. La racine de l’historique d’affichage n’a plus qu’à enregistrer les plages couvertes par les pages du répertoire et la partie finale encore modifiable. Chaque page de répertoire contient au plus 128 tours et ne dépasse pas 256 Kio une fois encodée. À la lecture, nous repérons d’abord les pages de répertoire utiles grâce aux plages, puis nous allons chercher le contenu. À la sauvegarde, nous réutilisons les tours clos et leurs pages de répertoire.

![L’état d’exécution et l’historique d’affichage sont stockés séparément. L’historique retrouve les pages figées via le répertoire et référence directement la dernière page encore modifiable](display-layers.svg "Figure 2. Dans la conversation de 25 000 tours, les 64 derniers éléments se répartissent entre une page de contenu figée et la page encore active. Une seule page de répertoire suffit pour les trouver.")

Pour cette même conversation de 25 000 tours, le volume de données décompressées à la lecture est passé de 22,46 Mo à 0,27 Mo. Nous avons ajouté une conversation composée d’un seul message de l’utilisateur suivi de 5 000 éléments de sortie. Voici les temps médians avant et après pagination du répertoire.

| Historique                    | Lecture des 64 derniers éléments | Sauvegarde du point de reprise |
| ----------------------------- | -------------------------------: | -----------------------------: |
| 50,000 éléments, 250 tours    |                 16.85 → 12.06 ms |                38.78 → 5.60 ms |
| 50,000 éléments, 25,000 tours |              3,811.83 → 11.06 ms |            2,951.29 → 21.11 ms |
| 5,001 éléments, un seul tour  |                   9.78 → 7.91 ms |             310.98 → 331.82 ms |

Une fois le répertoire paginé, la conversation qui comptait le moins d’éléments était la plus longue à sauvegarder. Tout le tour reste modifiable. Il faut donc encore parcourir les 5 001 éléments et les répartir à nouveau en pages à chaque sauvegarde. Même si on finit par réutiliser la plupart des pages, déterminer lesquelles sont restées intactes prend du temps.

## Réutiliser et supprimer des pages entre deux points de reprise

La pagination a aussi changé notre façon d’enregistrer les points de reprise. D’une sauvegarde à la suivante, la quasi-totalité du contenu reste identique. Quand une conversation se sépare en deux branches, celles-ci partagent aussi une bonne partie de leur historique. Si chaque point de reprise en gardait sa propre copie, ajouter quelques lignes suffirait à dupliquer une grande quantité de données anciennes.

Nous donnons à chaque fichier de page le nom de l’empreinte de son contenu. Quand deux points de reprise partagent une page, une seule copie sur disque suffit. La sauvegarde se déroule en deux temps. Nous écrivons d’abord les nouveaux objets. Puis une courte transaction SQLite fait passer le pointeur de la conversation de l’ancien point de reprise au nouveau. Au moment de valider, nous vérifions que le pointeur est toujours à la position attendue pour éviter d’écraser la progression qu’un autre processus vient d’enregistrer.

Entre ces deux étapes, il y a un moment où le fichier est déjà sur disque mais où sa nouvelle référence n’apparaît pas encore en base. En nettoyant les anciens fichiers en arrière-plan, on risque surtout de passer à côté d’**une ancienne page qui vient d’être réutilisée**.

Supposons qu’aucun point de reprise ne référence plus une page. Le ramasse-miettes l’inscrit sur la liste des fichiers à supprimer. Un autre processus produit exactement le même contenu, trouve le fichier encore présent et s’épargne une écriture. Même si le ramasse-miettes consulte à nouveau la base juste avant la suppression, il ne verra toujours aucune référence tant que le nouveau point de reprise n’aura pas été validé.

On pourrait protéger la publication et le nettoyage par un verrou commun. Le problème, c’est que le ramasse-miettes doit partir des points de reprise de toutes les conversations et suivre les références de proche en proche pour retrouver les objets encore utilisés. Une sauvegarde qui ne modifie que quelques pages risquerait d’attendre la fin du balayage de tout le répertoire de données.

Nous avons limité le verrou à deux opérations. Quand le processus d’écriture réutilise un ancien fichier, il actualise sa date de modification. Quand le ramasse-miettes s’apprête à le supprimer, il vérifie cette date et supprime le fichier sous le même verrou. Si la réutilisation passe en premier, le ramasse-miettes constate le changement de date et laisse le fichier en place. Si la suppression passe en premier, le processus d’écriture constate l’absence du fichier et en écrit une nouvelle copie.

Le balayage peut ainsi se faire hors verrou. Pour supprimer un fichier, il faut réunir deux conditions. La dernière écriture ou réutilisation doit remonter à au moins 24 heures. Deux balayages espacés d’au moins une heure doivent l’avoir trouvé sans référence, avec une date de modification inchangée. Avant de traiter chaque lot de candidats, le ramasse-miettes vérifie aussi si les points de reprise ont changé en base. Une partie de l’espace disque se libère plus tard, mais la lecture de l’historique et l’écriture de nouvelles pages peuvent continuer pendant le balayage.

![Après deux balayages, un processus réutilise une page et modifie son horodatage. Le ramasse-miettes détecte ce changement et conserve la page.](gc-aba-and-contention.svg "Figure 3. Le balayage établit une liste de candidats. Le ramasse-miettes traite jusqu’à 64 fichiers par lot et vérifie à nouveau la date de modification sous verrou avant chaque suppression.")

Nous avons testé cet enchaînement avec deux processus. L’un s’occupait de nettoyer 4 096 fichiers candidats. L’autre effectuait 320 sauvegardes de suite et réutilisait une page de la liste une fois sur quatre. Nous avons fait deux balayages d’environ trois secondes chacun. À chaque fois, les 320 sauvegardes se sont achevées avant la fin du balayage. Chacun a préservé les 80 pages réutilisées et supprimé les 4 016 autres. En regroupant les écritures des deux essais, le 99e centile du temps de sauvegarde est passé de 10,21 millisecondes au repos à 14,11 millisecondes pendant le balayage.

## La file d’écriture de SQLite

Sortir les écritures de fichiers de la transaction a beaucoup allégé le travail de SQLite. Une transaction peut se limiter à changer une référence à un point de reprise ou à mettre à jour une entrée du registre de consommation. Lorsque plusieurs tâches tournent en même temps, ces petites transactions se succèdent à un rythme soutenu.

SQLite n’autorise qu’un seul accès en écriture à la fois. Si chaque coroutine prend une connexion avant de demander le verrou d’écriture à la base, toutes celles qui attendent leur tour immobilisent une connexion. Même si SQLite permet les lectures simultanées, l’interface risque de ne plus trouver de connexion pour lire les données.

Dans Harness UI en local, nous confions ces écritures courtes à un thread dédié. Les requêtes attendent d’abord dans l’application. Ce n’est qu’à leur tour qu’elles utilisent la connexion d’écriture pour ouvrir une transaction. Les lectures ordinaires passent par un autre pool de connexions. Pendant que le thread d’écriture travaille, quelques requêtes s’accumulent naturellement dans la file. C’est l’occasion de regrouper les validations.

Nous n’avons pas ajouté de temporisation pour attendre l’écriture suivante. Si le thread est libre, il exécute la requête dès son arrivée. Quand il a terminé, si plusieurs écritures qui acceptent le regroupement sont déjà dans la file, il les traite dans la même transaction, par lots de 32 au maximum.

Les requêtes partagent la validation, mais chacune garde son propre résultat. Si la deuxième de trois insertions enfreint une contrainte d’unicité, par exemple, on peut revenir au point de sauvegarde qui la précède et valider la première et la troisième ensemble. Les appelants reçoivent leurs résultats une fois la transaction englobante terminée. On sait aussi à quel moment on peut annuler une requête. Tant qu’elle est dans la file, on peut la retirer. Une fois que le thread d’écriture l’a prise en charge, l’appel attend l’issue de la transaction avant de rendre la main.

![Trois écritures partagent une transaction. La deuxième est annulée par retour à son point de sauvegarde et les deux autres sont validées ensemble](sqlite-group-commit.svg "Figure 4. Les points de sauvegarde isolent l’échec d’une écriture. Le thread confirme les résultats aux appelants après validation de la transaction englobante.")

Pour le test, 32 coroutines mettaient chacune à jour une ligne différente pendant qu’une autre lisait en continu. Avec le regroupement, 155 validations ont suffi pour les mêmes 3 072 mises à jour. Les écritures ont gagné en vitesse, mais les lectures simultanées ont ralenti.

| 32 coroutines d’écriture                  | Validation individuelle | Validation par lot |
| ----------------------------------------- | ----------------------: | -----------------: |
| Mises à jour par seconde                  |                   1,498 |              2,848 |
| Délai de confirmation de l’écriture (P95) |                29.47 ms |           18.19 ms |
| Temps de lecture (P95)                    |                3.365 ms |           7.443 ms |

En décomposant le temps d’écriture, nous avons vu que l’attente de chaque lot dans la file était passée d’environ 20 millisecondes à 5. En revanche, le traitement du lot une fois le verrou d’écriture acquis est passé d’environ 0,3 milliseconde à 5,8 millisecondes. La file a raccourci et les transactions se sont allongées. Pour choisir la taille des lots dans une application interactive, nous regardons aussi la latence des lectures effectuées en parallèle.

## Attribuer les tâches et renouveler les baux dans PostgreSQL

Dans [a13n Service](/blog/fr/self-hosted-ai-agent-platform/), qui gère les exécutions hébergées, plusieurs workers peuvent prendre simultanément des tâches dans PostgreSQL. Si nous imposions ici aussi une file unique, il suffirait que la première tâche soit verrouillée pour que les autres workers attendent, même avec de nombreuses tâches prêtes à démarrer juste derrière.

Pour attribuer une tâche, nous utilisons `FOR UPDATE SKIP LOCKED` afin de sauter les lignes déjà verrouillées par d’autres transactions. Dans la transaction, le worker consigne qui prend en charge l’exécution et quand le bail expire. Dès la validation, il rend la connexion au pool. Il peut ensuite attendre la réponse du modèle, lancer des commandes et envoyer les objets du point de reprise hors transaction.

Le verrou de ligne ne protège que l’attribution. Une exécution peut durer plusieurs heures. Pendant ce temps, le worker émet régulièrement un signal de vie pour vérifier les demandes d’annulation et les droits courants et, au besoin, prolonger le bail. Si le worker s’arrête en cours de route, un autre peut prendre le relais à l’expiration du bail. Même si le premier reçoit plus tard un résultat d’outil, son bail expiré ne lui permet plus d’enregistrer sa progression.

Cette organisation a une dépendance facile à manquer. Plus le système est chargé, plus on risque de voir plusieurs tâches enregistrer leurs résultats au même moment. Si elles prennent toutes les connexions à la base, le signal de vie ne peut même pas émettre sa première requête. Les tâches continuent de tourner normalement, tandis que la requête chargée de le vérifier attend en queue de file.

Un signal de vie peut contrôler plusieurs tâches d’un coup. Nous avons fait l’essai avec 1, 64 et 128 tâches actives. Dans les trois cas, il a fallu 6 instructions SQL pour contrôler le lot et renouveler les baux. Le traitement par lot réduit les allers-retours avec la base, mais il reste à obtenir une connexion. Nous avons réservé deux connexions PostgreSQL à la supervision de chaque worker, à part des 32 qui traitent les requêtes ordinaires.

![Les 32 connexions du pool principal sont occupées. Deux connexions à PostgreSQL restent réservées aux signaux de vie.](postgres-pools-and-locks.svg "Figure 5. Une transaction courte protège l’attribution de la tâche. Le bail protège les validations ultérieures. Le pool distinct permet au renouvellement de commencer même quand le pool principal est saturé.")

Nous avons lancé 48 tâches qui se disputaient les connexions du pool principal et les gardaient 200 millisecondes à chaque fois, tout en renouvelant les baux de 128 exécutions. Avec le pool partagé, 8 renouvellements sur 25 ont pris plus de 200 millisecondes. Avec le pool distinct, le plus lent a pris 105 millisecondes. La différence s’est encore accentuée lorsque nous avons gardé les 32 connexions principales occupées en permanence. Les 5 renouvellements sur le pool partagé ont dépassé le délai de 500 millisecondes. Les 10 sur le pool distinct ont abouti à temps.

## Compacter le contexte en cours d’exécution

Une tâche longue passe beaucoup de temps à attendre les résultats des outils. Pendant ces intervalles, on peut rendre les connexions à la base aux autres tâches. L’agent lui-même peut aussi prendre de l’avance sur certains travaux, comme la génération d’un résumé du contexte.

Le moment d’un compactage synchrone s’impose assez naturellement. Si la prochaine requête au modèle a besoin de plus de place, on résume d’abord les anciens messages, puis on envoie la requête. À chaque compactage, la tâche attend donc toute la durée de génération du résumé. Pourtant, quand la fenêtre est presque pleine, la partie de l’historique à résumer n’a souvent pas changé depuis longtemps.

Avec le compactage en arrière-plan, nous distinguons le moment où nous commençons à préparer le résumé de celui où il faut libérer de la place. Avec les seuils par défaut, dès que le contexte est rempli à 90 %, le moteur peut sélectionner une partie complète au début de l’historique et la faire résumer en arrière-plan. Le travail au premier plan continue. À 95 %, si un résumé compatible est en cours, l’exécution attend qu’il soit prêt. Faute de tâche de fond utilisable, elle passe au compactage synchrone.

Dès lors que les deux activités se déroulent en parallèle, la génération du résumé et la modification de l’historique doivent relever de tâches distinctes. Pendant la génération, le premier plan continue d’ajouter des messages. L’exécution peut même avoir pris fin quand le résumé arrive. Si la tâche de fond réécrivait directement l’historique dont elle disposait au départ, elle écraserait tous les ajouts ultérieurs.

La tâche de fond enregistre le résumé, la position du dernier message couvert et une empreinte de cette partie de l’historique. C’est avant d’appeler le modèle ou à la prochaine reprise que le moteur décide d’utiliser le résumé. Si l’empreinte correspond, le résumé remplace cette partie et les messages ajoutés depuis restent intacts. Si une entrée de l’utilisateur ou un résultat d’outil a changé dans la partie visée, le moteur écarte le résumé. Nous avons exclu les instructions système du calcul de l’empreinte. L’exécution suivante peut ainsi mettre à jour ses instructions et réutiliser le résumé précédent.

En local, un verrou de fichier indique qui se charge de la génération. Dans Service, un bail indépendant joue ce rôle. Si le responsable disparaît en cours de route, son successeur ne renvoie pas automatiquement la même requête au modèle. L’utilisation d’un résumé déjà produit est validée avec le point de reprise. Si, à la sauvegarde, un autre processus a déjà fait avancer le pointeur, la transaction est annulée. On peut retenter la sauvegarde en réutilisant le résumé tant que le début de l’historique correspond encore.

![Le premier plan ajoute des messages pendant la génération du résumé. Seul le début de l’historique est remplacé lors de l’application du résumé](compaction-overlap.svg "Figure 6. On fixe la portée du résumé dès le début de sa génération. Les résultats d’outils ajoutés entre-temps sont conservés à la suite du résumé.")

Nous avons fixé le temps de génération du résumé à une seconde et fait durer le travail au premier plan une demi-seconde, une seconde, puis une seconde et demie. Une fois déduit le temps du travail au premier plan, le compactage a ajouté respectivement 492, 28 et 18 millisecondes d’attente. À l’inverse, un seul résultat d’outil volumineux peut faire passer le remplissage du contexte de moins de 90 % à plus de 95 %. Il n’y a alors plus de temps pour travailler en parallèle. En arrière-plan comme en mode synchrone, l’attente est d’environ une seconde.

## Les messages de contrôle pendant le transfert de gros fichiers

Un [environnement d’exécution distant](/blog/fr/how-an-execution-environment-runs-a-command/) peut se connecter à son hôte par une liaison WebSocket inverse. Plusieurs flux de fichiers se partagent cette connexion. Les réponses aux demandes d’état de l’environnement et aux commandes d’arrêt de processus circulent dans le même sens.

Donner la priorité à un message de contrôle permet de le faire passer avant les blocs de fichiers qui n’ont pas encore été envoyés. Mais dès que les données sont confiées à TCP, une réponse qui arrive plus tard doit passer derrière ces octets. Pour que la priorité ait un effet, l’émetteur doit garder une partie des données en réserve jusqu’à la prochaine décision sur l’ordre d’envoi.

Le protocole de transfert accorde déjà à chaque flux un crédit de 8 blocs de 64 Kio au maximum en attente d’acquittement. Cela limite la place qu’un flux peut occuper, mais quatre flux réunis peuvent mettre 2 Mio de données en file. Sur une connexion qui transmet 4 Mio par seconde, il faut une demi-seconde rien que pour écouler ces données.

Nous avons donc ajouté une limite à l’échelle de la connexion. Après avoir envoyé environ 64 Kio de données, le démon insérait un `Ping` et attendait le `Pong` du pair avant d’envoyer le lot suivant. La réponse indiquait que le WebSocket du pair avait lu jusqu’à cet endroit. Les messages de contrôle pouvaient partir pendant l’attente.

Ce mécanisme fonctionnait bien quand le temps d’aller-retour était très court. Sur une liaison à 50 millisecondes d’aller-retour, il fallait environ 16 millisecondes pour transmettre un lot, puis attendre encore 50 millisecondes avant d’envoyer le suivant. Ouvrir d’autres flux de fichiers n’y changeait rien : ils attendaient tous le même `Pong`.

Nous avons conservé l’acquittement par lot tout en autorisant plusieurs lots en transit. Au départ, l’émetteur peut en envoyer deux de suite. Même si le pair ne répond qu’au deuxième `Ping`, sa réponse confirme la réception des deux lots. L’émetteur estime l’attente en file d’après le temps supplémentaire que cet aller-retour a pris par rapport à la normale. Quand la fenêtre est pleine et que l’attente estimée ne dépasse pas 20 millisecondes, il autorise un lot de plus. Au-delà de 35 millisecondes, il en autorise un de moins. L’écart entre les deux seuils limite les oscillations de la taille de la fenêtre. Tous les flux de fichiers se partagent cette fenêtre de 1 à 16 lots. Les messages de contrôle peuvent toujours s’intercaler entre les trames de données.

![Comparaison de l’attente après chaque lot et de l’envoi en pipeline. Le deuxième Pong peut acquitter les deux premiers lots](websocket-backpressure.svg "Figure 7. Avec le pipeline, l’émetteur peut envoyer le deuxième lot avant de recevoir le premier Pong. Les messages de contrôle peuvent toujours partir entre les deux lots.")

Nous avons limité la bande passante à 4 Mio/s et lancé quatre flux de lecture de fichiers en continu, tout en demandant régulièrement si l’environnement était prêt. Le tableau compare le débit cumulé des quatre flux et le temps médian de réponse à la requête de disponibilité, d’abord avec une attente après chaque lot, puis avec l’envoi en pipeline.

| Temps d’aller-retour | Débit de transfert des fichiers | Temps de réponse à la requête de disponibilité |
| -------------------- | ------------------------------: | ---------------------------------------------: |
| 2 ms                 |               2.93 → 3.36 Mio/s |                               11.51 → 45.71 ms |
| 50 ms                |               0.86 → 2.30 Mio/s |                               53.33 → 77.17 ms |

Les transferts à longue distance en ont le plus profité. On peut continuer à envoyer des données pendant le temps qu’on passait à attendre l’acquittement. Sur la liaison à seulement 2 millisecondes d’aller-retour, le débit a moins progressé et la requête a attendu environ 34 millisecondes de plus. En ne mesurant que la vitesse de copie des fichiers, on aurait facilement manqué ce coût.

## Comment nous mesurons les tâches longues aujourd’hui

Quand nous avons commencé à paginer l’historique d’affichage, nous nous intéressions au nombre de pages qu’il fallait lire à l’ouverture. Or les deux conversations qui nous ont amenés à revoir le répertoire demandaient exactement deux pages chacune. Passer de cinq mille à cinquante mille éléments dans une conversation et répartir les mêmes cinquante mille éléments sur davantage de tours mettent à l’épreuve deux aspects différents du système.

Cela a aussi changé notre façon de choisir les scénarios de test. Quand nous mesurons la sauvegarde, un autre processus récupère en même temps les anciennes pages. Pour mesurer le débit d’écriture local, nous laissons une coroutine lire en continu. Pour tester le renouvellement des baux des tâches hébergées, nous saturons d’abord le pool principal avec des requêtes ordinaires. Pour les résumés, nous testons aussi bien le cas où la génération dispose de tout le temps nécessaire que celui où un seul appel d’outil absorbe tout l’espace restant.

Une tâche longue peut durer des heures. Pendant ces heures, l’utilisateur ouvre encore la conversation, les workers doivent renouveler leurs baux et il peut être nécessaire d’arrêter une commande à tout moment. Nous mesurons maintenant ces opérations courtes au milieu de la tâche longue, pendant qu’elle se poursuit.

<details><summary>Méthode de mesure et mise à niveau du stockage</summary>

Les tests ont tourné séparément sur la même machine Linux. Les conversations sont synthétiques. Le temps de lecture comprend l’accès au stockage, la vérification et l’encodage de la réponse en JSON. Après deux tours de chauffe, nous avons mesuré 11 fois chaque lecture et chaque sauvegarde et retenu la médiane. Le chronométrage de la sauvegarde va de la publication des objets à la validation du point de reprise. Pour le ramasse-miettes, nous avons utilisé le format d’affichage v2 et mesuré 640 sauvegardes dans chacune des deux conditions, au repos et pendant le balayage. SQLite fonctionnait en mode WAL. Pour les baux, nous avons utilisé PostgreSQL 17. Un modèle piloté par script générait les résumés en un temps fixe. Pour les transferts de fichiers, nous avons utilisé le démon et le client réels de l’environnement d’exécution, avec un proxy entre les deux pour régler la bande passante et la latence. Les requêtes de disponibilité utilisaient `environment.readiness`.

La mise à niveau de l’historique d’affichage local de la v2 à la v3 permet de réutiliser les pages de contenu existantes. Si plusieurs instances de Harness UI partagent un répertoire de données, arrêtez-les et mettez-les toutes à niveau avant que l’une d’elles n’écrive des points de reprise en v3.

</details>
