---
title: Stockage, verrous, compactage et régulation des flux dans un moteur d’exécution d’agents
description: Les tests d’Agent Foundation mesurent l’effet de la pagination des index d’historique, le renouvellement des baux sous charge et le compromis entre débit et latence de contrôle sur WebSocket.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Vous ouvrez un fil sur lequel vous travaillez depuis trois semaines. Avant la dernière réponse, il y a des dizaines de milliers de messages et de traces d’appels d’outils. Vous cherchez une compilation qui a échoué. D’autres exécutions enregistrent leurs points de reprise dans le même fichier SQLite local, et l’agent qui corrige le problème a utilisé 90 % de sa fenêtre de contexte. Vous remontez le fil au moment où arrive un nouveau résultat d’outil.

Sur une installation hébergée, un worker de Service peut avoir 128 exécutions à superviser et 32 connexions à la base de données dans son pool principal. Un sandbox envoie des mégaoctets de sortie sur une connexion WebSocket inverse. Vous cliquez sur Arrêter. La requête tient en quelques centaines d’octets. Quelle part du journal de compilation devra encore transiter sur la connexion avant que vous voyiez la réponse ?

Dans les deux cas, une petite opération peut se retrouver derrière toute une file de travaux sans rapport avec elle. La file est parfois difficile à repérer. Lors d’un de nos tests, il a fallu près de quatre secondes pour lire à peine deux pages de messages dans l’historique. Les 99,7 % d’octets restants se trouvaient dans les métadonnées.

Nous avons pris pour référence [Agent Foundation au commit `74eebcdb9`](https://github.com/converge-ai-labs/agent-foundation/tree/74eebcdb9). Nous avons repris les tests de stockage et de ramasse-miettes avec les modifications de [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) (intégrées dans `05f1d7a92`) et les tests de transport avec celles de [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) (intégrées dans `491cae7d1`). Les tests ont tourné sous Linux avec un i5-12450H et Python 3.13.7, des historiques et des charges synthétiques, des espaces de stockage locaux temporaires sur ZFS et une instance locale de PostgreSQL. Quand le délai de réponse du modèle importait, nous pilotions ses réponses par script. Le test antérieur des points de reprise a sa propre référence.

## Deux pages de messages et un répertoire de 22 Mo

Dans le [premier test des points de reprise](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/dev/harness-ui/README.md#long-history-performance-benchmark), l’encodage et la publication d’un point de reprise contenant 50 000 éléments d’affichage prenaient 4,46 ms. Avec 5 001 éléments, il fallait 826 ms. La plus petite conversation tenait en un seul long tour encore en cours.

La première version de l’archive d’affichage, introduite dans [#1019](https://github.com/converge-ai-labs/agent-foundation/pull/1019), regroupait les tours précédents en segments immuables. Pour le jeu de données le plus volumineux, il a fallu 12,08 secondes, une fois pour toutes, pour figer l’historique. Il ne restait que deux éléments dans la partie active. Leur publication avec les autres objets fréquemment modifiés nécessitait de traiter 20 000 octets de JSON non compressé, contre 66,21 Mo pour une sauvegarde complète. Dans la conversation à un seul tour, il fallait encore encoder 5,98 Mo à chaque sauvegarde. Il n’y avait aucun tour précédent à figer.

### Ce qui reste à l’écran quand le modèle a oublié

Un agent peut résumer le travail de la veille et repartir de ce résumé. La personne qui cherche l’assertion qui a échoué hier a toujours besoin du résultat d’origine de l’outil. [Mémoire d’agent et exécution durable](/blog/fr/agent-memory-and-durable-execution/) décrit ces deux historiques. En local, un manifeste rattache l’état natif de l’exécution et un historique d’affichage distinct au même point de reprise. On peut lire le contenu à afficher sans reconstituer la conversation du modèle.

Dans [Display v2](https://github.com/converge-ai-labs/agent-foundation/pull/2451), chaque élément reçoit un numéro d’ordre. Même la partie finale, encore modifiable, [est découpée en pages](https://github.com/converge-ai-labs/agent-foundation/pull/2453) de 128 éléments et 256 Kio de données encodées au maximum chacune. Un appel d’outil resté sans réponse peut maintenir des milliers d’éléments ultérieurs dans cette partie active. Le lecteur peut aller directement à la page qui contient l’appel. À l’écriture, il faut encore parcourir et repaginer la partie active, en réutilisant les objets de contenu identique.

Quand un champ stockable à part dépasse 16 Kio, la page en conserve un aperçu et une référence `ContentRef`. Harness UI garde la valeur complète dans la limite par défaut de 256 Mio par objet non compressé. Au-delà, la publication échoue et le point de reprise précédent reste sélectionné. Service stocke à part les champs d’affichage publics de plus de 32 Kio. Il en conserve au plus 16 Mio chacun, sans couper de caractère UTF-8. Une valeur JSON tronquée revient sous forme de texte avec `truncated=true`. Déplier le champ permet de récupérer le préfixe conservé. Dans les deux environnements, l’agent reprend à partir de l’état natif.

### Changer les interlocuteurs sans toucher au texte

Nous avons maintenu l’état natif autour de 14 Kio et mesuré le temps nécessaire au propriétaire pour obtenir une fenêtre `raw` sur les 64 derniers éléments, encodage JSON compris. Chaque sauvegarde modifiait les quatre derniers caractères de la dernière réponse, publiait les objets et sélectionnait le nouveau point de reprise dans SQLite sous condition. Nous avons préparé le préfixe immuable avant de lancer le chronomètre. Chaque médiane porte sur 11 essais après deux tours de chauffe. Lors d’une passe distincte, nous avons compté les octets décompressés renvoyés par le lecteur d’objets.

À 250 tours, en passant de 5 000 à 50 000 éléments, le temps médian d’ouverture en v2 est passé de 15,31 à 16,85 ms. Nous avons ensuite gardé le texte des 50 000 éléments en changeant uniquement ceux qui correspondaient à des saisies de l’utilisateur. Désormais, un élément sur deux ouvrait un tour. La partie active contenait toujours deux éléments. Les deux lectures ont consulté deux pages de contenu, soit environ 64 Ko. L’ouverture de l’historique de 25 000 tours a pris 3 811,83 ms. La sauvegarde des quatre caractères modifiés a pris 2 951,29 ms.

Pour trouver ces pages, il fallait décoder tout le répertoire. Le lecteur a décompressé 22,46 Mo, dont 22 399 622 octets pour le manifeste et le répertoire. La réponse ne pesait que 66 072 octets. Le tableau `turns` occupait à lui seul 21,93 Mo, aperçus compris. Lors d’un profilage distinct, deux parcours du gros objet dans [`objects.py`](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/a13n_harness_ui/storage/objects.py#L787-L822) ont pris 92 à 97 % du temps : l’un pour comparer le JSON canonique aux octets stockés, l’autre pour recalculer l’empreinte du contenu.

Dans [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591), nous avons paginé le répertoire lui-même. La racine `ContinuationDisplay` de la v3 contient des plages qui pointent vers un seul niveau de pages immuables de type `display_directory`. Chacune contient jusqu’à 128 tours et 256 Kio de données encodées. Le lecteur recherche les plages qui recoupent la fenêtre. Quand seule la partie active change, le processus d’écriture réutilise le répertoire des tours figés. Les pages de contenu et les références aux champs de la v2 restent les mêmes, tout comme le contrat OpenAPI de la WebUI.

![Le point de reprise sépare l’état natif de la racine d’affichage v3 qui renvoie, via les pages du répertoire, aux pages de contenu et aux champs volumineux](display-layers.svg "Figure 1. Une fenêtre lit les plages du répertoire dont elle a besoin. Pour déplier le résultat d’un outil, le lecteur suit une référence de plus jusqu’au champ.")

| Éléments |  Tours | Éléments actifs | P50 d’ouverture (ms), v2 → v3 | P50 de sauvegarde (ms), v2 → v3 | Octets décompressés à l’ouverture, v2 → v3 |
| -------: | -----: | --------------: | ----------------------------: | ------------------------------: | -----------------------------------------: |
|    5,000 |    250 |               2 |                 15.31 → 12.48 |                    24.06 → 7.68 |                          341,413 → 225,675 |
|   50,000 |    250 |               2 |                 16.85 → 12.06 |                    38.78 → 5.60 |                          378,557 → 221,577 |
|    5,000 |  2,500 |               2 |                679.13 → 11.75 |                   192.73 → 8.33 |                        2,342,112 → 188,291 |
|   50,000 | 25,000 |               2 |              3,811.83 → 11.06 |                2,951.29 → 21.11 |                       22,463,620 → 270,192 |
|    5,001 |      1 |           5,001 |                   9.78 → 7.91 |                 310.98 → 331.82 |                          150,703 → 150,809 |

Pour 25 000 tours, la v3 a lu une page de répertoire et deux pages de contenu. La fenêtre adaptative `conversation` de l’interface n’a renvoyé que huit éléments dans les deux versions. Sa médiane est passée de 3 043,43 à 11,11 ms. Dans le cas à un seul tour, les 5 001 éléments étaient encore modifiables. Il a fallu repaginer toute la partie active à l’écriture et le temps médian de sauvegarde est passé de 310,98 à 331,82 ms.

![Temps médians d’ouverture et de sauvegarde des mêmes historiques avec le répertoire intégré de la v2 et le répertoire paginé de la v3](display-v2-results.svg "Figure 2. À 25 000 tours, le temps d’ouverture des 64 derniers éléments est passé de 3 811,83 à 11,06 ms. Un seul tour inachevé impose encore de réécrire toute la partie active.")

Dans un historique de 5 000 éléments, nous avons aussi placé un résultat d’outil de 150 Kio dans le troisième élément en partant de la fin. Aucune des deux versions n’a lu le champ à l’ouverture de la fenêtre. Le déplier a demandé une seule lecture du champ et restitué les octets d’origine. La médiane de cette requête distincte est passée de 12,39 à 9,87 ms pour 250 tours et de 320,57 à 8,77 ms pour 2 500 tours.

<details><summary>Mise à niveau des anciennes archives et interprétation des temps</summary>

Sur le jeu de 50 000 éléments et 25 000 tours, le worker en arrière-plan a construit 196 pages de répertoire et ramené la taille des données de la racine d’affichage de 22 398 327 à 169 080 octets. Les 392 références aux pages de contenu et les dates de modification des fichiers sont restées identiques. Le traitement a pris 7,51 secondes, démarrage et sélection du fichier auxiliaire pour la même source compris. Le premier point de reprise durable à l’utiliser a consacré 2,65 secondes à la vérification du graphe. Ces coûts ponctuels sont mesurés à part des médianes de sauvegarde. Pour convertir les premières archives v2 dont la partie active n’indique pas le nombre de lignes, il faut une lecture pour retrouver ces valeurs.

La machine était partagée et les caches du système de fichiers sont restés chauds. Deux essais indépendants sur l’historique de 5 000 éléments et 2 500 tours ont donné des temps médians d’ouverture de 679,13 et 313,93 ms en v2, puis de 11,75 et 11,14 ms en v3. Les deux essais ont décompressé exactement 2 342 112 octets en v2 et 188 291 en v3. Ces chiffres mesurent le travail de décodage indépendamment des accès physiques au disque.

</details>

La fenêtre doit aussi indiquer où reprendre la lecture. Si un filtre masque les éléments 81 à 85 lors du parcours des éléments 81 à 100, demander la page précédente à partir du premier élément visible, le 86, fait réexaminer ces cinq éléments. Le curseur associe `source_id` à l’`ordinal` de la borne déjà parcourue, ici 81. À l’écran, le navigateur suit la position d’un élément visible à mesure que des lignes plus anciennes s’insèrent au-dessus. Les nouvelles sorties en dessous peuvent modifier la hauteur du document sans déplacer cet élément. Si la source sélectionnée change, l’interface retrouve l’élément dans la nouvelle source avant de demander une autre page.

## Le ramasse-miettes s’apprête à supprimer une page que nous venons de réutiliser

Hier, la page A était accessible depuis une racine. Nous avons remplacé le point de reprise et un balayage a constaté que A n’était plus accessible. Un processus qui prépare un nouveau point de reprise produit maintenant exactement les octets de A. Il trouve le fichier existant et le réutilise. Avant que la nouvelle référence ne soit validée, le ramasse-miettes vérifie de nouveau la base. A reste inaccessible. S’il supprime le fichier à ce moment-là, la prochaine transaction peut être validée avec une référence à une page qui n’existe plus.

C’est le problème ABA dans un stockage adressé par le contenu. Le même nom réapparaît. Le fichier a un nouvel utilisateur que le parcours depuis les racines ne voit pas encore. Dans [#2446](https://github.com/converge-ai-labs/agent-foundation/pull/2446), nous avons mis en place un verrou dans SQLite entre publication et balayage, des verrous du système d’exploitation pour maintenir les sources en place et un cache SQLite des références aux objets. Nous avons retiré les trois dans la même modification. Les deux opérations à coordonner sont la réutilisation d’un ancien fichier et sa suppression.

### Publier les octets avant de choisir le point de reprise courant

Le processus d’écriture local calcule l’empreinte SHA-256 du contenu canonique. `ContinuationState` appelle `json.loads` sur l’historique des messages et l’état de l’environnement. Il évite ainsi de reconstruire et de revalider une arborescence de messages typés du modèle. L’encodeur rassemble les petits fragments de JSON en blocs d’environ 1 Mio avant de les transmettre à la fonction de hachage ou au compresseur.

L’enveloppe d’un nouvel objet contient son empreinte. Il faut donc disposer à nouveau des données après le calcul. Chaque processus a quatre tampons qui peuvent conserver chacun jusqu’à 16 Mio de la première passe. Si les données dépassent la capacité d’un tampon, le processus abandonne la copie partielle et recommence l’encodage. Si tous les tampons sont occupés, il traite les données au fil de l’eau sans attendre. Il vérifie le fichier temporaire compressé avant de créer le lien à son emplacement définitif.

Une fois le manifeste prêt, une courte transaction SQLite compare le point de reprise sélectionné à celui qui a servi de départ à l’écriture. Le pointeur n’avance que s’ils coïncident. L’échec de la comparaison avec échange (CAS) laisse des fichiers valides sans nouvelle racine. Même une sauvegarde réussie peut retirer un manifeste alors qu’une branche de la conversation référence encore certaines de ses pages.

Dans Service, le chemin standard de `RunState.to_json_bytes()` insère directement dans le JSON les octets déjà validés de l’historique. Depuis [#1357](https://github.com/converge-ai-labs/agent-foundation/pull/1357), nous conservons pour la tentative d’exécution en cours les octets encodés de la dernière partie active de l’affichage validée en base. Si les nouveaux octets sont identiques et qu’il n’y a ni nouvelle page ni nouveau champ, un seul PUT dans le stockage objet suffit pour sauvegarder l’état d’exécution. Un envoi dont la transaction a été annulée ne sert jamais de référence pour la comparaison. Chaque nouvelle tentative réécrit sa première partie active.

### Deux délais pour couvrir deux périodes à risque

Le ramasse-miettes examine les fichiers qui ont au moins 24 heures. Il prend un instantané des racines durables dans une courte transaction, points de redémarrage conservés compris, puis parcourt les références hors transaction. Il consigne sur disque les fichiers candidats inaccessibles. Avant de supprimer un fichier, il doit le retrouver lors d’un second parcours complet au moins une heure plus tard, avec la même date de modification.

Avant chaque lot de 64 suppressions au maximum, le ramasse-miettes vérifie si les racines ont changé. Sur une même connexion SQLite, `pragma_data_version` détecte les validations des autres connexions et `total_changes()` couvre les écritures locales. Un changement ou une connexion inconnue impose de reprendre un instantané. Les dépendances des nouvelles racines sont protégées jusqu’à la fin de la passe. Une dépendance rompue sous une racine toujours sélectionnée interrompt les suppressions.

Ce contrôle détecte une réutilisation déjà validée. Pour couvrir la période qui précède, le processus qui réutilise un fichier de plus de 12 heures actualise sa date de modification sous le verrou `objects.gc.lock`. Le ramasse-miettes prend ce même verrou juste le temps de revérifier l’âge et la date de modification du fichier et de le supprimer. Si la réutilisation passe en premier, le fichier redevient récent. Si la suppression passe en premier, le processus publie une nouvelle copie. Les nouvelles publications et les lectures ordinaires se passent de ce verrou.

![La date d’une ancienne page est actualisée avant sa sélection pendant qu’un second processus vérifie les candidats à la suppression](gc-aba-and-contention.svg "Figure 3. Actualiser la date d’une ancienne page la protège avant que la nouvelle racine ne soit visible. Un balayage simultané augmente encore la latence d’écriture.")

Pour la référence en v2, nous avons créé 384 fils avec 768 racines et 6 402 fichiers. Sur sept paires de balayages avant la fin du délai de grâce, le temps médian est passé de 530,41 à 300,80 ms à la seconde passe. Pour 1 154 objets parents, l’identité et les métadonnées du fichier correspondaient aux entrées du cache des arêtes du graphe, local au processus. Le nombre de lectures et de vérifications des parents est passé de 1 154 à zéro. Les deux passes ont tout de même recensé les fichiers, vérifié les feuilles et consigné 4 096 candidats. Aucun fichier n’a été supprimé.

Pour tester la suppression, nous avons simulé l’âge des fichiers et la date de la première observation, puis lancé la seconde passe normale dans un autre processus. Sur des copies du stockage, nous avons enchaîné les essais dans cet ordre : repos, balayage, balayage, repos. Chaque essai comportait 320 sauvegardes de points de reprise. Une sauvegarde sur quatre réutilisait un ancien fichier candidat.

| Autre processus      | Sauvegardes | P50 de publication + sélection (ms) | P95 (ms) | P99 (ms) |
| -------------------- | ----------: | ----------------------------------: | -------: | -------: |
| Au repos             |         640 |                                6.53 |     8.91 |    10.21 |
| En cours de balayage |         640 |                                7.81 |    11.09 |    14.11 |

À chaque essai avec le ramasse-miettes actif, les 320 sauvegardes ont eu lieu pendant le balayage. Le ramasse-miettes a supprimé 4 016 fichiers et préservé les 80 pages réutilisées, sans changer leurs numéros d’inode. Nous avons rouvert les racines finales, puis lu et vérifié 2 306 des 2 306 objets accessibles. Les validations en écriture se sont poursuivies pendant tout le balayage. Le P99 a augmenté de 3,90 ms.

En v3, `CheckpointPruner` suit aussi les pages immuables `display_directory` jusqu’aux objets `display_page` et à leurs références aux champs. L’âge minimal de 24 heures, l’intervalle d’une heure entre les vérifications et la portée restreinte du verrou restent les mêmes. Lors de chacune des deux répétitions du balayage avec 6 403 objets, nous avons vérifié les 2 307 objets accessibles, conservé les 80 pages réutilisées et supprimé 4 016 objets orphelins.

## Trente-deux producteurs d’écritures, un seul fichier SQLite

Imaginez que 32 conversations terminent un appel d’outil au même instant. Chacune a une mise à jour de consommation à enregistrer. Ouvrir 32 transactions et les laisser se disputer l’unique accès en écriture de SQLite immobiliserait des connexions pendant que le travail attend dans la file. La personne qui ouvre un fil a elle aussi besoin d’une connexion.

Le pool asynchrone de Harness UI compte cinq connexions et peut en ouvrir dix de plus à la demande. Les lectures courtes ordinaires peuvent occuper 14 de ces places, ce qui en laisse une pour les écritures asynchrones. Les écritures synchrones courtes les plus courantes disposent d’un pool distinct d’une seule connexion, sans dépassement possible, et d’un thread d’écriture. Chaque appelant met une fonction en file d’attente. Dès qu’il peut l’exécuter, le thread prend la connexion, obtient le droit d’écrire avec `BEGIN IMMEDIATE`, lit les valeurs courantes, applique les modifications et valide ou annule la transaction.

Pour mettre à jour la consommation, par exemple, on peut préparer les écritures à partir d’un instantané du registre avant d’entrer dans la file. Le thread d’écriture vérifie à nouveau l’instantané dans la transaction. Si quelqu’un a fait avancer le registre, l’appelant reprend la préparation à partir de la nouvelle version. La préparation coûteuse se fait ainsi hors du verrou d’écriture, sans qu’une mise à jour périmée puisse écraser une entrée plus récente.

### Trois insertions et deux annulations

Par défaut, chaque écriture est validée séparément. Un appelant comme le registre de consommation peut opter pour `group=True`. La première requête programme immédiatement le traitement du lot. Les suivantes peuvent rejoindre le dernier lot compatible jusqu’à ce que le thread le prenne en charge, qu’une écriture isolée s’intercale ou que le lot atteigne 32 requêtes. Aucune temporisation n’attend que le lot soit plein.

Dans les [tests du thread d’écriture](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/tests/test_sqlite_writer.py), trois insertions partagent une transaction. Chacune s’exécute sous son propre `SAVEPOINT`, y compris l’envoi des modifications à la base qui peut révéler une violation de contrainte. L’insertion 2 échoue. Le thread revient à ce point de sauvegarde et exécute l’insertion 3. Si on l’arrête juste avant la validation, une autre connexion voit une table vide et les trois appelants attendent encore. Dès qu’on le libère, les lignes 1 et 3 apparaissent et l’appelant 2 reçoit son erreur. Une erreur qui annule la transaction englobante, comme un conflit avec `INSERT OR ROLLBACK`, fait échouer tout le lot.

Annulons maintenant deux appels. L’une des tâches attend encore dans la file et peut en être retirée. Le thread a déjà admis l’autre : son appelant attend le résultat avant de céder la main. Les deux appelants reçoivent une annulation. L’insertion admise est validée et sa ligne reste en base. Pour savoir où reprendre, le successeur doit lire la base.

![Pools de lecture et d’écriture séparés, trois points de sauvegarde pour une seule validation et comparaison du nombre de validations, du P95 d’écriture et du P95 de lecture avec 1, 8 et 32 producteurs](sqlite-group-commit.svg "Figure 4. Les points de sauvegarde isolent les erreurs ordinaires. La validation de la transaction englobante détermine quand les écritures réussies deviennent visibles.")

### Le lecteur paie une partie du coût

Nous avons utilisé SQLite 3.50.4 en mode WAL avec `synchronous=NORMAL`. Ce réglage expose les dernières transactions validées à une perte en cas de coupure de courant. Chaque coroutine d’écriture incrémentait sa propre ligne et attendait la confirmation avant de soumettre la mise à jour suivante. Un lecteur interrogeait la ligne zéro en continu. Après 256 mises à jour de chauffe par scénario, nous avons regroupé trois séries de 1 024 mises à jour chacune.

| Producteurs | Groupement | Validations | Taille moyenne du lot | P95 d’écriture (ms) | P95 de lecture (ms) | Mises à jour/s |
| ----------: | ---------- | ----------: | --------------------: | ------------------: | ------------------: | -------------: |
|           1 | Non        |       3,072 |                  1.00 |                1.24 |               2.434 |          1,309 |
|           1 | Oui        |       3,072 |                  1.00 |                1.33 |               2.546 |          1,220 |
|           8 | Non        |       3,072 |                  1.00 |                7.46 |               3.263 |          1,630 |
|           8 | Oui        |         661 |                  4.65 |                6.12 |               5.419 |          2,195 |
|          32 | Non        |       3,072 |                  1.00 |               29.47 |               3.365 |          1,498 |
|          32 | Oui        |         155 |                 19.82 |               18.19 |               7.443 |          2,848 |

Avec un seul producteur, il n’y a rien à regrouper. Avec 32, le thread d’écriture a effectué 155 validations pour 3 072 mises à jour. Le P95 du délai entre la mise en file de la première requête d’un lot et le début du traitement est passé de 28,50 à 11,45 ms. Après acquisition du verrou, le P95 du temps passé sur le thread d’écriture, validation et notification du résultat comprises, est passé de 0,80 à 13,89 ms. Les lectures courtes ont continué à aboutir sur leurs propres connexions, mais leur P95 a plus que doublé. Sur une page qui multiplie les requêtes, ce coût se ressent même quand le débit d’écriture est excellent.

Les tâches de maintenance peuvent passer leur tour. Une requête `advisory` rend la main immédiatement si la file locale est occupée. Si elle est admise, elle règle temporairement `busy_timeout` sur 25 ms. À cinq reprises, nous avons maintenu un `BEGIN IMMEDIATE` dans un autre processus pendant environ 180 ms. Les cinq écritures de maintenance ont trouvé la base occupée et cédé la place, en 27,11 ms en médiane. Les 1 689 lectures commencées et terminées pendant ces périodes de verrouillage ont affiché un P95 de 0,914 ms. L’écriture ordinaire suivante a retrouvé le délai initial de 30 000 ms. Le délai court borne l’attente du verrou. Une fois le verrou acquis, il faut aussi limiter le volume du travail.

## Deux connexions PostgreSQL pour ce qui ne peut pas attendre

Dans une installation comme celle que décrit [Comment exploiter une plateforme d’agents IA auto-hébergée](/blog/fr/self-hosted-ai-agent-platform/), un worker de Service peut gérer 128 exécutions avec un pool principal de 32 connexions, sans capacité supplémentaire. La plupart de ces exécutions passent une bonne partie de leur temps à attendre un modèle ou un outil, sans session ouverte en base. La difficulté survient quand beaucoup se terminent en même temps. Le worker a besoin de connexions pour enregistrer les résultats. Il lui en faut aussi une pour vérifier qu’il est toujours autorisé à poursuivre ces exécutions.

Mettre en cache le résultat d’un contrôle de droits, même quelques secondes, change l’effet d’une révocation. Si un administrateur retire un droit ou archive un espace de travail, une réponse tirée du cache pourrait prolonger l’exécution au-delà du prochain signal de vie. Nous vérifions les droits courants à chaque signal. Dans [#2033](https://github.com/converge-ai-labs/agent-foundation/pull/2033), nous avons donné à la supervision son propre pool, `supervisor_storage`, de deux connexions sans capacité supplémentaire. Nous avons aussi essayé de réduire le nombre de commandes `EXPIRE` envoyées à Redis pour les lots de sortie en direct, avant de rétablir le renouvellement de l’expiration à chaque lot du flux.

### Qui prend la prochaine exécution ?

Redis réveille un worker. PostgreSQL décide à qui revient l’exécution. Un fil contient la conversation. Chaque exécution de l’agent peut donner lieu à plusieurs tentatives. Une tentative correspond à la période pendant laquelle un worker détient un bail sur cette exécution. Les opérations qui ont besoin des trois lignes les verrouillent dans l’ordre `thread → run → attempt`. La prise en charge d’une exécution se limite à `run → attempt`. Avec `FOR UPDATE OF runs SKIP LOCKED`, le worker peut choisir les exécutions prêtes par ordre de disponibilité et laisser la première ligne, si elle est verrouillée, à celui qui la détient.

Une seule transaction recherche les tentatives précédentes en bloc, insère les nouvelles, fait avancer les exécutions et consigne les tâches à livrer dans une boîte d’envoi. Une reprise ajoute le nettoyage de l’ancienne tentative. La présence d’un abonné ajoute des notifications de cycle de vie. Voilà pourquoi la prise en charge d’une exécution peut demander dix instructions SQL, et celle de 128 exécutions seulement neuf.

Nous avons utilisé PostgreSQL 17.12 sur l’interface de bouclage, avec `fsync` et `synchronous_commit` activés. Nous avons pris le chemin prévu pour un seul membre, qui évite la requête supplémentaire de répartition des travaux en attente entre workers. Après cinq interrogations de chauffe, nous avons compté les instructions dans la tâche appelante, hors contrôle des transactions. Une instruction qui touche plusieurs lignes compte une fois. Avec `executemany`, chaque jeu de paramètres compte une fois.

| Prise en charge                | Essais | SQL | P50 (ms) | P95 (ms) |
| ------------------------------ | -----: | --: | -------: | -------: |
| File vide                      |     30 |   2 |     9.41 |    15.69 |
| 1, sans abonné                 |     20 |   8 |    37.04 |    42.70 |
| 1, sans abonné, reprise        |     20 |  10 |    41.06 |    50.94 |
| 1, premier candidat verrouillé |     20 |   8 |    39.15 |    50.18 |
| 128, avec abonné               |     15 |   9 |   281.29 |   764.08 |
| 128, avec abonné, reprise      |     15 |  11 |   312.18 |   372.16 |

Quand le premier candidat était verrouillé, un autre worker prenait le suivant. Sa médiane dépassait de 2,11 ms celle du scénario sans verrou. Pour ces lots non vides, le nombre d’instructions était de `8 + int(recovery) + ceil(outbox_rows / 256)`. Les deux gros lots ont produit 256 et 384 lignes dans la boîte d’envoi. Des messages plus volumineux peuvent atteindre la limite d’insertion de 1 Mio avant la limite du nombre de lignes. Ramenés à une exécution, les temps médians des lots sont de 2,20 et 2,44 ms. Toutes les exécutions du premier lot ont pourtant attendu la même transaction, dont la durée médiane était de 281,29 ms.

### Le signal de vie doit lui aussi obtenir une connexion du pool

Le superviseur vérifie les annulations et les droits courants de l’ensemble des tentatives. Il essaie ensuite de verrouiller uniquement celles dont le bail est à renouveler, en sautant les lignes occupées par l’enregistrement d’un point de reprise. Leur renouvellement reste en attente. La prolongation du bail exige de vérifier que la tentative est toujours courante et que le bail n’a pas expiré d’après l’horloge de la base. Faute de confirmation d’un renouvellement attendu, le worker cesse de lancer de nouveaux travaux.

| Tentatives | SQL du contrôle | P50 du contrôle (ms) | SQL du contrôle + renouvellement | P50 du contrôle + renouvellement (ms) |
| ---------: | --------------: | -------------------: | -------------------------------: | ------------------------------------: |
|          1 |               4 |                 8.11 |                                6 |                                 14.35 |
|         64 |               4 |                12.87 |                                6 |                                 37.29 |
|        128 |               4 |                17.58 |                                6 |                                 64.09 |

Chaque cellule résume 30 appels. Le nombre d’instructions est resté constant. Le traitement et la mise à jour de toutes ces lignes prenaient encore du temps. Pour mesurer le temps d’attente d’une connexion, nous avons lancé 48 tâches qui occupaient les 32 connexions principales par périodes successives de 200 ms. Pendant ce temps, nous renouvelions les baux par lots de 128.

| Pool de renouvellement | P50 (ms) | P95 (ms) | Plus de 200 ms | Pool principal occupé, délai de 500 ms |
| ---------------------- | -------: | -------: | -------------: | -------------------------------------- |
| Dédié 2 + 0            |    70.24 |   100.49 |      0/25 (0%) | 10/10 terminés                         |
| Partagé 32 + 0         |   186.44 |   296.69 |     8/25 (32%) | 5/5 hors délai                         |

Pour la dernière colonne, nous avons gardé les 32 connexions principales jusqu’à la fin du test. Un renouvellement sur le pool partagé pouvait épuiser son délai avant même d’émettre sa première requête. Deux connexions réservées ont permis au superviseur de continuer à travailler sur la même base.

![La prise en charge saute les lignes verrouillées et le contrôle des baux utilise un pool distinct de celui qui valide les points de reprise](postgres-pools-and-locks.svg "Figure 5. Les verrous de ligne décident à qui revient le travail. Un pool distinct permet au superviseur de vérifier cette attribution quand le pool principal est saturé.")

Cela suppose de libérer les connexions dès que possible. Le worker envoie les objets du point de reprise hors transaction. Il verrouille ensuite les lignes dans l’ordre prévu, vérifie le jeton du bail, sa validité et la tentative courante, puis contrôle le pointeur précédent avant de valider le nouveau. Si un envoi se termine après qu’un autre worker a pris la main, les objets sont bons pour le ramasse-miettes. Le pointeur courant ne bouge pas.

Un navigateur lent est une autre raison de rendre la connexion. Dès qu’un flux de Session atteint 1 024 signaux en attente ou 4 Mio, il cesse d’accepter les sorties en direct, vide sa file et se ferme. [#2263](https://github.com/converge-ai-labs/agent-foundation/pull/2263) a ajouté un délai maximal à chaque envoi réseau. Un envoi bloqué pendant 15 secondes met fin à la réponse. Le lecteur peut se reconnecter à partir de l’état d’affichage validé. Le worker peut fermer la transaction du point de reprise sans attendre que le navigateur rattrape son retard.

## Que peut-on faire entre 90 % et 95 % ?

Un outil signale un échec alors que le contexte est rempli à 91 %. L’agent peut encore lancer un test plus ciblé et en examiner la sortie. Si nous commençons tout de suite à résumer les anciens messages, l’attente du test peut couvrir presque tout le temps de génération du résumé. Si l’outil produit assez de sortie pour faire passer le taux de remplissage directement à 96 %, l’occasion est perdue.

C’est le même problème d’ordonnancement que dans [Lancer l’inférence avant le réveil du sandbox](/blog/fr/starting-inference-before-the-sandbox-wakes/), avec une contrainte supplémentaire : l’historique à résumer peut changer avant le retour du résultat.

Quand le compactage en arrière-plan est activé, Harness peut figer un préfixe complet dès le seuil de 90 %. La requête sortante et tout lot d’appels d’outils à cheval sur la limite restent dans le suffixe. Si le nombre de requêtes est limité, il faut encore avoir droit à au moins deux requêtes. En dessous de 95 %, le travail au premier plan peut continuer dès l’admission de l’opération. Au seuil de blocage, il attend une opération compatible ou passe au compactage synchrone si aucune opération en cours ne peut fournir de résultat utilisable.

### Une seconde de résumé sans travail à faire en parallèle

Nous sommes partis de 20 tours et d’une fenêtre de contexte de 10 000 jetons. Un modèle piloté par script mettait `G = 1,000 ms` à renvoyer un résumé. Nous avons réparti le travail prévu au premier plan `W` entre un outil et une étape du modèle. Dans le scénario sans chevauchement, le premier contrôle indiquait déjà 96 %. Nous avons utilisé la boucle réelle de Harness et l’opérateur local en arrière-plan sur SQLite, avec un tour de chauffe et cinq tours mesurés par mode et par point.

L’attente supplémentaire est la durée du tour moins la médiane de la même séquence au premier plan avec le compactage désactivé. `max(0, G − W)` estime la part de la génération que le premier plan doit encore attendre.

| W (ms) | Génération sans chevauchement (ms) | P50 du tour de référence (ms) | Surcoût P50 en synchrone (ms) | Surcoût P50 en arrière-plan (ms) |
| -----: | ---------------------------------: | ----------------------------: | ----------------------------: | -------------------------------: |
|      0 |                              1,000 |                         31.65 |                      1,018.27 |                         1,033.67 |
|    500 |                                500 |                        582.22 |                      1,038.11 |                           492.00 |
|  1,000 |                                  0 |                      1,069.51 |                      1,020.89 |                            28.30 |
|  1,500 |                                  0 |                      1,640.77 |                        997.94 |                            18.01 |

Sans chevauchement, le traitement en arrière-plan a vérifié l’état stocké puis a dû se rabattre sur le compactage synchrone. Il a coûté 15,40 ms de plus. Avec 1 500 ms de travail utile, l’attente supplémentaire est tombée à 18,01 ms. Ajouter délibérément une pause d’une demi-seconde pour atteindre ce chiffre serait un mauvais calcul : le tour complet a pris 1 658,78 ms, contre 1 097,81 ms pour `W = 1,000`.

![Le travail de l’outil au premier plan se déroule en parallèle de la génération du résumé jusqu’au seuil de blocage](compaction-overlap.svg "Figure 6. Le travail utile peut masquer le temps de génération. Si les deux seuils sont franchis d’un coup, le résumé entier reste sur le chemin critique.")

Nous avons chronométré à part les étapes de coût fixe sur 30 essais. Figer le préfixe, prendre le verrou du système d’exploitation et consigner l’admission ont pris 11,68 ms en médiane. Après publication des objets, préparer la clôture de l’opération et sélectionner le point de reprise ont pris 7,43 ms. La somme de ces médianes, 19,11 ms, donne un ordre de grandeur des frais de gestion qui subsistent. Les durées des tours incluent les variations de l’ordonnancement et de la référence. La différence entre deux médianes peut donc être légèrement inférieure aux 500 ms de génération sans chevauchement prévues par le calcul.

### Le résumé peut être prêt après la fin de l’exécution qui l’a demandé

La politique de base de Harness et les révisions d’agents de Service désactivent par défaut le compactage en arrière-plan. Harness UI l’active pour les nouveaux fils racines natifs où le compactage est activé. Les deux environnements autorisent une seule opération non soldée par fil. Son identité comprend la longueur du préfixe et une empreinte, ce qui permet à l’exécution suivante de déterminer si un résumé terminé s’applique encore.

Prenons une nouvelle exécution qui actualise ses instructions système après que la précédente a demandé un résumé. Le calcul de l’empreinte écarte uniquement les entrées de type `SystemPromptPart`. Il conserve les positions des messages et l’ordre des autres parties. Si l’utilisateur cite les anciennes instructions, son texte compte toujours. Modifier le résultat d’un outil antérieur change l’empreinte. Ajouter un résultat de test après la coupure laisse le préfixe intact.

En cas de correspondance, le résumé remplace le préfixe au prix d’une perte de détail. Les messages plus récents viennent à sa suite. Ils gardent leur sens, mais un ancien `provider_response_id` pourrait rattacher la prochaine requête à une conversation distante qui contient toujours le préfixe écarté. Harness efface ces identifiants, ceux de la conversation et les anciens marqueurs de compactage du fournisseur, tout en conservant le texte lisible des résumés précédents.

En local, le générateur détient un [verrou de fichier du système d’exploitation par opération](https://github.com/converge-ai-labs/agent-foundation/pull/2408). Une ligne à l’état `running` dont le verrou est libre signale une interruption. Dès que le fil n’a plus de consommateur ni de générateur actif, les résultats non récupérés peuvent expirer sept jours après `created_at`. Dans Service, la ligne de `compactions` a son propre bail renouvelable, indépendant de l’exécution qui a déclenché l’opération. Dans un fil inactif, un résultat non consommé peut expirer sept jours après `completed_at`. Si le responsable de la génération disparaît, aucun des deux environnements ne rejoue sa requête.

Le résultat est consommé quand le point de reprise correspondant est sélectionné. Service clôt l’opération dans la transaction qui vérifie le bail. En local, nous avons changé les instructions entre deux exécutions, appliqué le résultat disponible, puis provoqué un conflit de CAS sur le pointeur courant. La transaction a été annulée et le résultat est resté à l’état `ready`. La seconde tentative de sélection a réussi. En tout, nous n’avons généré qu’un résumé. Un [test distinct de l’historique](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness/tests/test_background_compaction.py) modifie les instructions système typées entre plusieurs travaux et vérifie que les instructions courantes et chaque entrée intermédiaire sont conservées exactement une fois.

## La réponse à la commande Arrêter attend derrière le journal de compilation

Le sandbox reçoit `process.kill` et peut même exécuter la commande alors que la personne qui a cliqué sur Arrêter attend toujours. La requête part vers le sandbox. La réponse doit revenir sur la connexion TCP dans le même sens que la sortie. Une file de priorité dans le démon peut faire passer la réponse avant le prochain bloc, mais pas avant deux mégaoctets que le noyau a déjà acceptés.

[Comment un environnement d’exécution lance une commande](/blog/fr/how-an-execution-environment-runs-a-command/) suit le parcours de la commande sur cette connexion. Pour voir où se forme la file, prenons un transfert avec un crédit de huit blocs de 64 Kio chacun. À 4 Mio/s, il faut 125 ms pour vider une fenêtre pleine. Quatre flux peuvent placer 2 Mio devant la prochaine réponse, soit environ une demi-seconde de transmission.

### Quatre accusés de réception, quatre garanties distinctes

Le démon Rust additionne les octets de données binaires de tous les flux de la connexion WebSocket inverse, en-têtes de trame et sélecteurs compris. À l’origine, dès qu’une trame portait la taille du lot à 64 Kio ou plus, le processus d’écriture envoyait un Ping et attendait le Pong correspondant avant d’envoyer d’autres données. Le lecteur continue à recevoir les requêtes pendant une écriture en attente, et les réponses de contrôle peuvent passer pendant que les données patientent. Dès que les données sont prêtes à partir, `MAX_CONTROL_BURST = 8` leur donne la main après huit messages de contrôle consécutifs.

| Signal                         | Ce que l’émetteur peut en déduire                                                                                                             |
| ------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------- |
| Pong WebSocket                 | La couche de transport du pair est arrivée jusqu’au Ping après les octets précédents. L’application peut encore être en train de les traiter. |
| `CREDIT` EIP                   | Le récepteur a consommé un bloc de ce flux et avancé sa position cumulée. Une des huit places se libère.                                      |
| `END_ACK` lors d’un envoi      | Le récepteur a clos la copie temporaire. Les lecteurs de la destination voient encore le fichier précédent.                                   |
| Succès de `file.commit_writer` | Le démon a vérifié le nombre d’octets, l’empreinte et les règles de la destination, puis publié la copie complète de manière atomique.        |

La distinction compte en cas de déconnexion. Si le nettoyage de session intervient avant l’acceptation de la demande de validation, il peut supprimer la copie temporaire. Si la validation est acceptée d’abord, le nettoyage doit laisser cette copie intacte. Si la réponse manque à partir de cet instant, il faut vérifier le résultat. Un Pong ne permet pas de savoir quel fichier est désormais visible.

### Le coût d’un aller-retour sur une liaison lente

Nous avons installé sur l’interface de bouclage un proxy limitant le débit à 4,0 Mio/s et fait varier le temps d’aller-retour (RTT). Le véritable client Python lisait jusqu’au bout un ou quatre flux `file.open_reader` et lançait des sondes `environment.readiness` en série avec une pause de 30 ms. Les sondes utilisent la classe `reconcile`, et `process.kill` la classe `control`. Les deux réponses partagent la même socket de sortie. Nous avons mesuré l’attente avec quatre connexions par point, en décalant la première sonde et en excluant celles lancées dans les 100 dernières ms d’un transfert quand nous disposions d’échantillons antérieurs.

Sur le démon d’origine, la transmission d’un lot de 64 Kio prenait environ 16 ms. Avec un RTT de 50 ms, le processus d’écriture passait ensuite environ 50 ms de plus à attendre le Pong. Un flux atteignait 0,840 Mio/s. Quatre flux partageaient le même cycle d’envoi et d’attente pour un débit cumulé de 0,856 Mio/s.

Dans [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590), nous avons remplacé l’unique emplacement de Ping par une file FIFO (`VecDeque`). Le processus d’écriture démarre avec de la place pour deux lots et peut envoyer le second avant l’arrivée du premier Pong. La fenêtre varie de 1 à 16 lots de 64 Kio. Le processus suit à la fois le nombre de Ping et le nombre réel d’octets en attente d’acquittement. À la taille de fenêtre maximale, il cesse d’admettre des données à 1 Mio. Au plus une trame déjà en transit peut franchir cette limite.

Le processus d’écriture estime le délai en file par `sample_rtt − min_rtt`. Si la fenêtre est pleine et que le délai ne dépasse pas 20 ms, il ajoute une place. Au-delà de 35 ms, il en retire une. Un RTT plus faible abaisse aussitôt la référence. Pour suivre une route devenue plus lente, `MinRtt` peut relever la référence en prenant la plus petite mesure sur une fenêtre de 10 secondes parmi les Ping émis sans autre Ping en attente. Une file persistante de lots en pipeline ne peut pas, à elle seule, relever cette référence.

La [RFC 6455 §5.5.3](https://www.rfc-editor.org/rfc/rfc6455.html#section-5.5.3) autorise un pair à envoyer un seul Pong pour le plus récent de plusieurs Ping en attente. Le Pong correspondant acquitte donc ce Ping et tous les précédents. Le délai de 20 secondes court à partir du plus ancien Ping en attente.

![Quatre étapes de confirmation du Pong WebSocket à file.commit_writer, latence de la sonde de disponibilité et débit de quatre flux pour des RTT de 2 ms et 50 ms](websocket-backpressure.svg "Figure 7. Quatre signaux distinguent la vidange de la socket de la publication atomique. À 50 ms de RTT, l’envoi en pipeline de lots de 64 Kio multiplie le débit de quatre flux par 2,69 tout en maintenant le P50 de la sonde de disponibilité à 77,17 ms.")

Nous avons comparé des versions de production de `a13n-envd` sur la même liaison à 4,0 Mio/s. Deux serveurs de test fonctionnaient sans limite globale par connexion : l’un gardait le crédit de huit blocs par flux, l’autre envoyait des données en continu. À 2 ms de RTT, nous avons envoyé 4 Mio sur un flux ou 2 Mio sur chacun de quatre flux. À 50 ms, nous avons divisé ces volumes par deux. Le débit indiqué est la médiane du débit cumulé. Les deux dernières colonnes portent sur la même sonde de disponibilité sous charge.

|   RTT | Flux | Débit avant → après (Mio/s) | P50 de la sonde avant → après (ms) | P50 de la sonde, crédit seul / envoi continu (ms) |
| ----: | ---: | --------------------------: | ---------------------------------: | ------------------------------------------------: |
|  2 ms |    1 |               2.970 → 3.373 |                      11.34 → 33.06 |                                 129.47 / 1,053.45 |
|  2 ms |    4 |               2.934 → 3.359 |                      11.51 → 45.71 |                                 552.66 / 2,117.26 |
| 50 ms |    1 |               0.840 → 2.063 |                      53.25 → 73.49 |                                   131.88 / 565.62 |
| 50 ms |    4 |               0.856 → 2.302 |                      53.33 → 77.17 |                                 548.00 / 1,136.69 |

À 50 ms de RTT, le pipeline a multiplié le débit par 2,46 sur un flux et par 2,69 sur quatre. Le coût se voit surtout sur la liaison à faible latence. Avec quatre flux, la médiane de la sonde est passée de 11,51 à 45,71 ms, encore bien en dessous des 552,66 ms avec le seul crédit et des 2 117,26 ms en envoi continu. Comme les sondes se succédaient en série, une réponse lente retardait l’échantillon suivant. Ces deux dernières médianes portent respectivement sur 16 et cinq sondes.

À 20,0 Mio/s avec 50 ms de RTT, le produit de la bande passante par le délai vaut 1 Mio. Un lot prend 3,125 ms à transmettre. Attendre 50 ms de plus après chaque lot impose au mécanisme d’origine un plafond théorique de `0.0625 MiB / 0.053125 s ≈ 1.176 MiB/s`. Nous avons mesuré les performances de l’écriture en pipeline sur cette liaison :

| Flux | Transfert par flux | Plafond à un lot (Mio/s) | Débit en pipeline (Mio/s) | P50 de la sonde (ms) |
| ---: | -----------------: | -----------------------: | ------------------------: | -------------------: |
|    1 |              8 Mio |                    1.176 |                     6.643 |                54.66 |
|    4 |              4 Mio |                    1.176 |                    10.017 |                76.48 |

### Laisser de la place pour la réponse à chaque étape

Service relaie les trames binaires entre Worker et Control par une paire de flux Redis Streams. Chaque sens disposait de huit places, soit exactement le nombre de blocs autorisé par EIP. Le relais transporte aussi les trames de rattachement et de fin. L’arrivée d’une neuvième trame avant que le lecteur libère une place mettait le producteur en sommeil pendant 20 ms.

[#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) a porté la capacité de `StreamPair` de 8 à 10 trames par sens (`EIP_TRANSFER_WINDOW_CHUNKS + 2`). Il y a ainsi de la place pour un `ATTACH` et huit `CHUNK`, ou huit `CHUNK` et un `END`, sans attente supplémentaire. La capacité de la file et les règles du protocole ont des rôles distincts : l’émetteur attend toujours de récupérer le crédit en suspens avant d’envoyer `END`.

Une trame en attente coûtait auparavant trois allers-retours vers Redis : vérifier le propriétaire, lire, puis acquitter. Un seul script Lua, `_TAKE`, vérifie désormais le propriétaire et les clés des deux flux, renouvelle leur délai d’expiration, lit la première trame après le curseur, contrôle sa taille et la supprime, le tout de façon atomique. Si le flux est vide, le relais utilise toujours un `XREAD` bloquant suivi d’un acquittement distinct. Nous avons mesuré le relais séparément avec une véritable instance de Redis 7 et quatre envois par scénario.

| Liaison Redis                          | Envoi | Débit avant → après (Mio/s) | Facteur |
| -------------------------------------- | ----: | --------------------------: | ------: |
| Bouclage local, RTT d’environ 0.15 ms  | 8 Mio |               46.26 → 59.23 |   1.28× |
| Liaison interzone simulée, RTT de 2 ms | 4 Mio |                 3.84 → 5.90 |   1.54× |

Une requête a aussi besoin d’une place avant d’atteindre la socket. Le client, le routeur de Service et le démon Rust utilisent les mêmes quatre valeurs d’`AdmissionClass`. La classe `ordinary` couvre les tâches comme le lancement d’une commande. `keepalive` et `control` disposent de capacités réservées pour maintenir les sessions en vie et arrêter le travail. `reconcile` peut utiliser les places ordinaires et se rabattre sur une réserve pour les contrôles d’état. Le routeur de Service réserve respectivement deux, huit et quatre places à ces trois classes. La session Python a des places distinctes pour le cycle de vie, quatre places de contrôle et deux de réconciliation. Si une file ordinaire pleine bloquait toutes les requêtes à une seule étape, les réserves des autres étapes ne serviraient à rien.

Il en va de même pour la taille après encodage. Dans Service, la valeur par défaut de `client_environments.message_bytes` est `M = 4 MiB`. La requête change de forme en cours de routage quand Control réécrit l’identifiant JSON-RPC et ajoute éventuellement un délai maximal. La réponse change de forme au retour.

| Étape                             | Budget en octets                        | Raison de l’écart                                                                                                               |
| --------------------------------- | --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| Requête de Worker                 | `min(M, native limit) − 64`             | Réserver 64 octets au transfert, soit en général une limite de `M − 64`.                                                        |
| Enveloppe Redis                   | `M + 8,192`                             | Ajouter les métadonnées de routage autour du même message interne.                                                              |
| Réponse relayée                   | `max(4,096, B − 32)`                    | `B` est la plus petite des limites de réponse locale et demandée. Rétablir l’identifiant de l’appelant et revérifier la taille. |
| Trame binaire de Service          | `min(1 MiB, native frame limit)`        | Compter l’en-tête de 24 octets, la session et l’identifiant de ressource en plus des données.                                   |
| Écriture de texte dans la requête | `min(1 MiB, max_request_bytes) − 4,096` | Prévoir la place pour l’enveloppe de contrôle et vérifier l’encodage UTF-8 et les échappements JSON.                            |

Quand `file.open_writer` est disponible, les écritures de texte plus volumineuses passent par des blocs binaires de 64 Kio. `append` garde la méthode textuelle car elle valide le préfixe existant. Passer implicitement à un ajout binaire changerait les critères de validité d’un fichier texte.

## Que faut-il terminer avant de passer à la suite ?

| Opération                                 | Où le travail s’accumule                                                                     | Ce qu’il faut coordonner                                                                                               | Coût accepté                                                                                                                  |
| ----------------------------------------- | -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| Ouvrir et sauvegarder l’historique        | Index des tours et pages de contenu                                                          | Choisir les plages du répertoire et les pages de contenu dans la même source                                           | Un long tour actif exige toujours un parcours complet à la sauvegarde                                                         |
| Réutiliser une page                       | Parcours de la racine d’affichage jusqu’aux champs via les pages de répertoire et de contenu | Sérialiser l’actualisation des dates des anciens fichiers et leur suppression sous un même verrou de portée restreinte | Deux observations retardent la récupération d’espace et les balayages augmentent les percentiles élevés de latence d’écriture |
| Enregistrer le travail local              | Accès unique en écriture de SQLite                                                           | Notifier le résultat après validation de la transaction englobante                                                     | Lots plus longs et lectures simultanées plus lentes                                                                           |
| Superviser les exécutions                 | Attente d’une connexion et verrous de ligne                                                  | Réserver des connexions et vérifier le bail à la validation                                                            | Connexions supplémentaires et traitement des lignes à chaque lot                                                              |
| Remplacer le contexte                     | Génération du résumé                                                                         | Vérifier le préfixe et solder l’opération avec le point de reprise sélectionné                                         | Perte de détails de l’historique et peu de gain en cas de hausse soudaine                                                     |
| Arrêter un processus pendant un transfert | Socket partagée et relais binaire                                                            | Borner le total des octets non acquittés sur les flux et retirer les trames de la file de façon atomique               | Une fenêtre plus large augmente le débit au prix d’une attente plus longue des réponses de contrôle                           |

Quand lire 64 éléments prend plusieurs secondes, comptez les octets nécessaires pour les trouver. Quand un signal de vie de six instructions SQL dépasse le délai imparti, vérifiez s’il a pu obtenir une connexion. Quand la commande Arrêter paraît lente, relevez à la fois l’heure d’arrivée de la requête et l’heure de départ de la réponse. Chaque paire de mesures distingue le travail demandé de celui qui le précédait dans la file.
