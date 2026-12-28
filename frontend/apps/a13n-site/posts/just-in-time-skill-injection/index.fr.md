---
title: Agent Skills et injection de compétences à la demande
description: a13n utilise les déclencheurs de SKILL.md pour suspendre un appel avant examen. Dans des tests avec 1 000 compétences au catalogue, la livraison en ligne a réduit de 88 à 90 % le nombre total de jetons.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Le catalogue de compétences d’un agent et son prompt doivent pouvoir évoluer indépendamment. a13n associe les compétences à une exécution, présente un catalogue distinct dans les instructions du modèle et fournit les procédures pertinentes au moment de les appliquer. Lorsqu’un appel correspond à une compétence que le modèle n’a pas lue, il est mis en pause avant d’être transmis à l’outil, alors que le modèle peut encore modifier ses arguments.

## Associer le catalogue et n’afficher qu’une sélection

Un agent personnel peut disposer de centaines de procédures pour les applications et les projets sur lesquels il travaille. Un agent d’entreprise peut en avoir des milliers, réparties entre équipes, environnements et fournisseurs. Si les instructions listent le nom et la description de chaque compétence, tout ajout allonge le prompt, même pour des demandes sans rapport. Le cache peut réduire le coût de ces entrées répétées, mais elles occupent toujours de la place dans le contexte du modèle.

`RunBindings.skill_selection` détermine le catalogue associé à l’exécution. `SkillCatalogExposure` règle ce qui apparaît dans les instructions système : `all` affiche le catalogue, `none` le masque, `untriggered` n’affiche que les compétences sans déclencheur effectif et `selected` affiche une sélection explicite. Par défaut, chaque entrée suit la déclaration de son fichier `SKILL.md` : `expose-in-instructions: false` masque l’entrée. Une entrée masquée n’ajoute aucun token de catalogue au prompt initial et conserve son mode de lecture habituel et ses permissions.

## Examiner l’opération avant son exécution

Une compétence peut déclarer jusqu’à 128 règles de déclenchement dans le front matter de `SKILL.md`. Une seule correspondance suffit. Dans la configuration de l’agent, `trigger_override` prend la valeur `inherit`, `none`, `replace` ou `append` ; la limite de 128 règles s’applique toujours après la prise en compte de ce réglage. Service peut remplacer la politique de compétences applicable à une exécution. Les quatre types de déclencheurs rattachent les procédures aux interfaces que l’agent utilise déjà :

- `shell` reconnaît le nom exact d’un exécutable sans son chemin, suivi de zéro à quatre éléments littéraux en tête de la sous-commande. Les lanceurs comme `sh`, `bash`, `sudo`, `npx` et `uv` ne sont pas valides comme exécutables déclencheurs.
- `path` vérifie si le chemin visé par une opération sur un fichier correspond à un chemin précis ou à un glob ancré sur le point de montage résolu.
- `tool` reconnaît un identifiant d’outil canonique ou un préfixe d’espace de noms explicite, comme `mcp/linear/*`.
- `tool_group` reconnaît tous les membres d’un groupe Tool Search nommé, y compris les appels transmis par le proxy.

Après la validation native des arguments, Harness vérifie les compétences applicables avant l’examen de la politique, l’approbation humaine ou l’exécution de l’outil. Un refus explicite est prioritaire et ce contrôle ne révèle alors aucune compétence. En cas de correspondance avec une compétence non lue, le résultat de l’outil indique `code: skill_review_required` et `executed: false`, sans décompter de nouvelle tentative. Le message précise que « l’appel n’est pas nécessairement incorrect » : le modèle peut consulter la procédure, puis relancer, modifier ou abandonner l’appel.

`reject` renvoie les chemins des fichiers `SKILL.md` à lire. `reject_and_inline` peut inclure le document complet dans le point de contrôle quand une seule compétence correspond et que son texte respecte les limites du résultat et du nombre d’octets (8 Kio par défaut, jusqu’à 20 000 octets). Dans les deux modes, les autorisations existantes continuent de déterminer ce qui peut s’exécuter. La consultation d’une compétence donne au modèle l’occasion de corriger l’opération ; elle n’accorde aucune permission et ne valide pas les données métier.

Cette pause est utile lorsque le coût d’un tour de modèle supplémentaire est faible par rapport à celui d’un appel erroné. Une demande de génération de média valide peut quand même lancer un rendu facturable avec le mauvais préréglage ou les mauvaises dimensions. Une CLI de mise en production peut accepter le mauvais profil de déploiement, et les outils spécialisés ou commerciaux peuvent imposer des conventions propres à l’équipe. Les déclencheurs sur les fichiers permettent de rappeler à l’agent les règles de design ou de produit avant qu’il ne modifie les fichiers concernés.

![Les compétences associées alimentent séparément les instructions et la recherche de correspondances. Les appels liés à une compétence non lue sont mis en pause après la validation des arguments, avant l’examen de la politique, l’approbation et l’exécution.](preflight-gate.svg "Figure 1. Les deux modes mettent l’appel en pause. Pour sa décision suivante, le modèle peut s’appuyer sur la procédure lue dans un fichier ou incluse dans le point de contrôle.")

Cet en-tête de `SKILL.md` fait correspondre le déclencheur à `make site-build` et garde la compétence hors des instructions initiales.

```yaml title=".agents/skills/site-build/SKILL.md"
---
name: site-build
description: Validate the public site build.
expose-in-instructions: false
triggers:
  - shell: [make, site-build]
---
```

Un refus explicite est prioritaire. Si un appel qui peut poursuivre correspond à une compétence encore non lue, `reject` indique le fichier à lire et `reject_and_inline` peut inclure la procédure dans la même réponse de suspension. Une fois la lecture faite, le nouvel appel reste soumis aux règles et aux approbations habituelles.

[MCP, Agent Skills et ACP (en anglais)](/blog/mcp-vs-skills-vs-acp/) situe cette étape dans une revue de pull request en lecture seule.

## Vérifier ce que le modèle voit encore

Harness détermine quelles parties du document ont été lues à partir de la requête préparée effectivement envoyée au modèle principal. Chaque reçu `_SkillPage` identifie la source et la révision du document, indique la plage de lignes renvoyée et `eof`, et contient une empreinte SHA-256 du texte. Le texte doit toujours figurer dans le résultat de l’outil et avoir la même empreinte. Un document est considéré comme lu lorsque les plages vérifiées pour une même révision couvrent sans interruption le texte de la position `0` jusqu’à la fin du fichier.

Si la compaction ou un filtre d’historique supprime ou remplace ce texte, le prochain appel correspondant peut de nouveau être mis en pause. Les points de contrôle qui incluent le document définissent `COLD_START_RETENTION_METADATA_KEY` sur `"preserve"` pour que le filtrage au démarrage à froid puisse les conserver. Un lot d’appels parallèles utilise l’état du contexte tel qu’il apparaît dans la requête qui l’a produit : lire une compétence en parallèle d’un appel qui a des effets de bord ne lève pas le blocage de cet appel.

Les appels directs, les appels transmis et CodeAct passent par le même contrôle. Un appel différé et approuvé avec des arguments inchangés conserve le résultat de sa vérification préalable ; si les arguments changent, une nouvelle compétence peut correspondre et devoir être lue. Un coupe-circuit par exécution cesse de bloquer les appels au titre d’une même compétence après quatre blocages par défaut. Les contrôles habituels de permission et d’exécution continuent de s’appliquer.

## Faire évoluer séparément la recherche de correspondances et le démarrage

Harness fixe la limite par défaut à 2 048 compétences et en accepte jusqu’à 10 000. Avec `A13N_CONTROL__MAX_AGENT_SKILLS`, Service applique les mêmes limites à l’ensemble formé par la sélection de l’espace de travail et celle des compétences intégrées. Service peut construire le catalogue à partir de manifestes à révision figée et synchroniser les paquets à l’ouverture de l’environnement. Lors d’une synchronisation à froid, chaque lot contient au plus huit fichiers ZIP.

Harness construit un index inversé immuable pour les identifiants exacts, les préfixes d’espace de noms, les groupes Tool Search et les exécutables shell. Pour les chemins, Harness parcourt toujours les règles de fichiers ; les globs sont résolus par rapport aux points de montage et compilés à l’avance. Dans le [benchmark de recherche de correspondances de la PR #2243](https://github.com/converge-ai-labs/agent-foundation/pull/2243), la construction de l’index a pris respectivement 88,6, 155,6 et 374,9 ms pour 1 000, 2 000 et 5 000 compétences (Intel Core i5-12450H, Python 3.13.7). Les recherches par identifiant exact, préfixe ou groupe sont restées autour de 2,5 à 2,9 µs, jusqu’à environ 3 810 fois plus rapides que le parcours linéaire à 5 000 compétences. La recherche pour un appel shell a pris de 10,4 à 11,8 µs (environ 857 fois plus rapide à 5 000 compétences) ; celle pour les fichiers, de 0,5 à 2,4 ms (environ 191 fois plus rapide à 5 000 compétences).

Avec un catalogue entièrement masqué provenant de l’environnement, vous pouvez activer `preparation="background"` pour lancer la découverte et l’indexation en parallèle de l’inférence. La première décision concernant un outil attend la fin de la préparation ; une exécution qui se limite au texte peut se terminer et annuler ce travail devenu inutile. Avec 5 000 entrées dans le manifeste, un délai de parcours simulé de 100 ms et un modèle factice, le délai médian avant l’envoi de la première requête au modèle est passé de 2 090,9 ms avec la préparation immédiate à 11,4 ms en arrière-plan.

![Temps de recherche de correspondances en échelle logarithmique pour un parcours linéaire et un index immuable à 1 000, 2 000 et 5 000 compétences, ainsi que les mesures de démarrage avec préparation immédiate ou en arrière-plan.](trigger-scaling.svg "Figure 2. Grâce à l’index, la recherche d’un outil par son identifiant canonique, d’un groupe ou d’un exécutable ne parcourt plus le catalogue. Les globs compilés réduisent le coût du parcours des règles de fichiers.")

## Ce qu’ont fait les modèles avec 1 000 compétences

Nous avons testé GPT-6.2 Sol et GPT-6 Luna sur des workflows opérationnels combinant rendus de médias, déploiements par étapes, exports de rapprochement et appels d’outils de conformité et de gestion de tickets. Nous avons interrogé les modèles réels ; les outils, eux, utilisaient des backends de test instrumentés pour distinguer un appel proposé, une opération exécutée et une opération non valide effectivement appliquée. Avec 125, 255 et 1 000 compétences, masquer le catalogue a fait passer le nombre de tokens en entrée de la première requête respectivement de 9,4 k à 2,7 k (−71 %), de 16,9 k à 2,7 k (−84 %) et de 75,7 k à 2,8 k (−96,3 %). La conception des workflows variait également selon la taille du catalogue.

À 1 000 compétences, la configuration de référence, avec le catalogue intégralement affiché, fonctionnait bien : chaque modèle a réussi 4 exécutions sur 4 et produit 18 livrables sur 18. Par exécution, Sol a utilisé en moyenne 606,7 k tokens au total et 80,1 k tokens en entrée hors lectures du cache, avec 7,8 requêtes au modèle et une durée de 42,5 s. Luna a utilisé en moyenne 1,129 million de tokens au total et 81,7 k tokens en entrée hors lectures du cache, avec 14,5 requêtes et une durée de 87,4 s. Avec près de deux fois plus de requêtes, Luna a réutilisé le même préfixe volumineux sur davantage de tours : sa consommation totale a atteint 1,86 fois celle de Sol, et le cache a fourni l’essentiel des tokens d’entrée liés à l’affichage du catalogue.

Masquer le catalogue sans contrôle préalable a supprimé un moyen de découverte qui fonctionnait. Luna n’a lu aucune des 18 occurrences de compétences applicables, n’a réussi aucune des 4 exécutions, n’a produit aucun des 18 livrables et a lancé deux rendus facturables contraires aux règles dans le backend de test. Sol s’en est sorti en cherchant dans l’espace de travail et a réussi 4 exécutions sur 4, mais il a lui aussi lancé deux rendus contraires aux règles, avec 121,6 k tokens au total et 84,1 s en moyenne. La conformité des livrables finaux n’a pas annulé ces rendus déjà lancés.

Avec `reject_and_inline`, les deux modèles ont réussi 4 exécutions sur 4 et produit 18 livrables sur 18 sans produire d’effet de bord non valide. Le total moyen de Sol est passé de 606,7 k à 63,2 k tokens (−89,6 %), et celui de Luna de 1,129 million à 140,6 k (−87,6 %). Les tokens en entrée hors lectures du cache ont baissé de 82,4 % et de 61,4 %, respectivement. La durée moyenne écoulée pour Luna est passée de 87,4 à 74,6 s ; Sol a utilisé moins de tokens, mais a pris 55,7 s contre 42,5 s avec le catalogue affiché. Ces mesures de consommation et de durée correspondent aux conditions de cache et de transport observées pendant les essais.

![Nombre total de tokens et livrables des deux modèles avec quatre politiques à 1 000 compétences, et nombre de tokens de la première requête pour les trois tailles de catalogue.](model-comparison.svg "Figure 3. L’injection directe a produit autant de livrables que la configuration de référence avec catalogue affiché, pour les deux modèles. Luna a consommé le moins de tokens avec le catalogue masqué et sans contrôle préalable, mais n’a produit aucun livrable.")

Les traces montrent à quel moment le contrôle a été utile. À 1 000 compétences, il a bloqué avant transmission un appel de rendu dont le modèle avait deviné les paramètres ; l’appel corrigé a utilisé les paramètres approuvés. À 255 compétences, les huit demandes de création de ticket envoyées avec la mauvaise file et la mauvaise clé ont renvoyé `executed: false`, puis ont abouti à la tentative suivante. La portée du déclencheur détermine quels appels passent par ce point de contrôle : `shell: [media-gen]` couvre les sous-commandes inventées comme `generate`, qui ne correspondent pas à `shell: [media-gen, render]`.

Le mode `reject`, qui renvoie uniquement les chemins, a lui aussi été utile : Sol a réussi 4 exécutions sur 4 avec 87,7 k tokens, et Luna en a réussi 3 sur 4, avec 16 livrables sur 18 et 109,5 k tokens. Les livrables manquants de Luna résultaient d’une erreur d’agrégation survenue après la lecture de la procédure d’export. Avec l’injection directe, Sol a utilisé les cinq procédures de mise en production sans appel `view` supplémentaire dans ces workflows et a consommé 28 % de tokens en moins par exécution qu’avec `reject` sur les tests à 1 000 compétences. Luna a rouvert les documents déjà inclus et a consommé plus de tokens avec l’injection directe qu’avec `reject` ; il a toutefois réussi une exécution de plus et a économisé 87,6 % de tokens par rapport à la référence avec catalogue affiché.

Ce que vous affichez dans le prompt détermine ce que le modèle peut découvrir dès le départ. L’endroit où vous placez les déclencheurs détermine quand il doit s’arrêter pour consulter une procédure. Donnez au modèle une liste courte là où il doit trouver un outil, associez les procédures précises aux opérations correspondantes, puis laissez l’outil valider le travail.

Le contrôle préalable a été livré dans la [PR #2233](https://github.com/converge-ai-labs/agent-foundation/pull/2233). Pour la configuration, consultez le [guide des compétences de Harness](/docs/a13n-harness/skills/) et le [guide des compétences de Service](/docs/a13n-service/skills/).
