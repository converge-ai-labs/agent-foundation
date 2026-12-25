---
title: 'Live Computer Use dans a13n : outils atomiques, CodeAct et DSL'
description: Nous avons retiré computer_batch de Live Computer Use et comparé les outils atomiques associés à CodeAct à un DSL à une commande par ligne sur 72 sessions avec trois modèles temps réel.
date: '2026-12-25'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Dans Agent Foundation (a13n), `a13n-envd` capture l’écran et transmet les entrées natives. `a13n-harness` gère le flux en temps réel et contrôle l’accès des outils au bureau. `a13n-harness-ui` assure les interactions locales et `a13n-service` exécute les sessions hébergées.[^live-arch]

Après la mise en service de Live Computer Use, une question restait ouverte : comment un modèle multimodal temps réel devait-il exprimer ses actions sur le bureau ? Nous avons d’abord créé `computer_batch`, puis nous l’avons supprimé. Nous avons gardé les outils atomiques et le moteur CodeAct existant. Pour savoir si un langage de commandes ligne par ligne justifiait un second mécanisme, nous avons comparé les deux solutions sur les mêmes tâches.

## Le contrôle du bureau

Le système comporte trois couches :

- **Capture et entrées (`a13n-envd`).** `computer.open_screen_stream` transmet les images au format binaire `ESF1`. Avant l’encodage, un échantillonnage sur une grille de 64×36 permet de sauter les images inchangées. Après cinq secondes sans changement, une image est renvoyée. Le producteur ne conserve qu’une image encodée à la fois et saute les échéances dépassées quand le consommateur prend du retard. Les entrées se limitent à `click`, `move`, `drag`, `scroll`, `type_text` et `press_keys`. S’y ajoutent `zoom`, la lecture et l’écriture du presse-papiers et l’arbre d’accessibilité natif (AX sous macOS, UIA sous Windows, AT-SPI sous Linux).
- **Contrôle partagé (`a13n-harness`).** La personne et le modèle peuvent agir sur le même bureau. En mode `Guide`, le modèle peut observer et tracer des annotations temporaires sur l’hôte avec `overlay_set`. En mode `Control`, chaque opération qui modifie le bureau fige `(share_epoch, control_epoch, mount_execution, geometry)` à la validation et vérifie ces valeurs juste avant l’envoi. Un mouvement de souris de l’utilisateur, un changement de cible, deux pressions sur `Esc` ou une interruption vocale font avancer le compteur d’époque. `LiveControlGate` annule les actions en attente sans les rejouer. Les coordonnées `normalized_1000` sont des entiers de 0 à 1000. Avec `observation_id="live"`, la conversion utilise les dimensions de l’image courante au moment où elles deviennent nécessaires.
- **Exécution (outils atomiques et CodeAct intégré).** Le modèle appelle directement un outil pour une action isolée. Pour enchaîner les actions, boucler, décider selon le contenu du presse-papiers ou filtrer l’arbre avant un clic, il utilise `run_code` de `CodeActCapability`.

![Le flux d’images va d’envd au modèle. Les appels directs et ceux de CodeAct passent par le même contrôle.](control-boundary.svg "Figure 1. Guide permet d’observer et d’annoter. Control vérifie chaque entrée avant l’envoi. Une interruption annule les actions en attente.")

C’est aussi le principe de Browser Use. Les déclarations natives des outils contiennent les schémas d’arguments. Un environnement Python restreint permet de composer les appels. Avec la valeur par défaut de `CodeActConfig`, `catalog_argument_schemas=False`, le catalogue des instructions ne contient que les noms des fonctions, soit environ 1 Ko.

## Pourquoi nous avons supprimé `computer_batch` et écarté le DSL

Pour limiter les allers-retours entre les clics et les frappes, `computer_batch` acceptait une à huit étapes, chacune représentée par une union discriminée de six types d’actions. Trois problèmes sont apparus.

- **Schéma et validation.** Les six types donnaient une valeur par défaut à `kind`. Gemini Live l’omettait donc dans `required`. Quand le modèle ne le fournissait pas, il obtenait `union_tag_not_found`.[^pr-2547] Sans `extra="forbid"` sur les étapes et les coordonnées, `mouse_button: "right"` était ignoré et produisait un clic gauche.[^pr-2557] Seul `computer_press_keys` documentait les noms en minuscules comme `enter`, `control` et `meta`. Le lot n’indiquait pas comment corriger `Return` ou `Enter`.[^pr-2569]
- **Deux mécanismes pour une séquence.** Même après correction, `computer_batch` et `run_code` coexistaient. Dès la neuvième étape, ou pour choisir une action après lecture du presse-papiers ou de l’arbre, il fallait CodeAct.
- **Maintenance dans plusieurs composants.** Le contrat figurait aussi dans les instructions de Harness UI, le catalogue d’outils de Service et les paramètres enregistrés.

La [PR #2570](https://github.com/converge-ai-labs/agent-foundation/pull/2570) a retiré `computer_batch` et les six modèles `*Step`. Service ignore l’ancienne clé `computer.tools.batch` uniquement à la lecture de configurations de confiance déjà enregistrées. Dans une nouvelle requête, il la refuse comme outil inconnu.

Un langage spécialisé (DSL) de type `commands: list[str]` conviendrait-il mieux aux suites fixes ? Nous avons étudié une reconstitution du protocole de Skydive et les implémentations libres `freefall` et `MiniSkydive`. Faute d’environnement Python généraliste isolé, `freefall` regroupe les actions avec `act(lines)`. Harness dispose déjà d’un tel environnement. Un autre langage demanderait un analyseur, des règles pour les alias et des messages d’erreur spécifiques. Les lectures et les branchements exigeraient toujours un autre mécanisme. Nous avons donc mesuré si les modèles produisaient ce DSL avec plus de fiabilité que du Python dans `run_code`.

## Le protocole core12 et ses 72 sessions

La suite, rejouable hors ligne, se trouve dans `dev/harness/live_computer_bench/` sur la branche distincte [`bench/live-computer-formats`](https://github.com/converge-ai-labs/agent-foundation/tree/bench/live-computer-formats/dev/harness/live_computer_bench).

- **Quatre bureaux synthétiques de 1280×720.** Chrome sans interface a produit des PNG fixes et les limites en pixels des cibles à partir du DOM. Les scènes comprennent un tableau SaaS avec des cases de 16×16 et des boutons de relance similaires, un IDE sombre avec six noms de fichiers proches, un kanban à trois colonnes avec des cartes similaires et une zone de défilement, et un formulaire d’approbation translucide.
- **Douze tâches (`core12`), trois par niveau.**
  - **L1 :** clic droit sur le bon fichier, glisser de 350 ms, saisie exacte de guillemets, barres obliques inverses, retours à la ligne et caractères chinois.
  - **L2 :** séquences explicites de quatre et huit étapes et objectif à atteindre sur le kanban.
  - **L3 :** sélection des cinq lignes `Failed` et du bon bouton de relance, saisie d’un formulaire en dix étapes et modification de plusieurs champs.
  - **L4 :** décision d’approbation selon le presse-papiers, recherche dans l’arbre avant le clic et annotation de deux zones avec `overlay_set` avant la saisie.
- **Évaluation à l’envoi.** L’image reste fixe. Le vérificateur examine l’ordre des actions natives transmises, les intervalles semi-ouverts des zones en pixels, les touches et le texte exact. Il relève les écarts en pixels, les noms des arguments divergents et les actions en trop ou dans le désordre. La réponse en langage naturel n’intervient pas.

Les deux variantes partent de `a54dd07dc`, qui intègre la PR #2570 :

- **`atomic_codeact`** reprend la configuration de production : outils atomiques et CodeAct intégré avec `catalog_argument_schemas=False`, sans `computer_batch`.
- **`dsl_batch_v2`** remplace les six outils de saisie par `computer_batch(observation_id, commands: list[str])`. Au-delà de 12 commandes, le lot entier est rejeté (`none ran`). `type <literal>` préserve tout ce qui suit la première espace. L’analyseur accepte `click(x, y)`, `double X Y`, `right_click X Y`, `press ctrl+shift+p` et les alias usuels. Tout le lot est validé avant l’envoi via le même `LiveControlGate`.

Une réussite au premier tour suppose de terminer dès le premier échange sans erreur d’outil, même si plusieurs appels s’enchaînent. La réussite finale tient compte de toute la séquence. Nous comptons les appels de travail de premier niveau, hors appels internes à CodeAct. La latence E2E court de l’ouverture de la session à la fin de l’échange.

Nous avons exécuté **72 sessions réelles**, 24 par modèle, une par tâche et par variante. Nous n’avons relancé aucune session et avons gardé trois `RealtimeError` au démarrage dans le dénominateur.

| Modèle                  | Variante         | L1 / L2 / L3 / L4     | Premier tour | Réussites finales | P50 E2E |
| ----------------------- | ---------------- | --------------------- | -----------: | ----------------: | ------: |
| `gemini-4-live` (`low`) | `atomic_codeact` | 2/3 · 3/3 · 3/3 · 2/3 |        83.3% |             10/12 |  16.74s |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   | 3/3 · 3/3 · 2/3 · 3/3 |        83.3% |             11/12 |  14.38s |
| `gemini-3.8-live`       | `atomic_codeact` | 2/3 · 2/3 · 2/3 · 1/3 |        58.3% |              7/12 |   9.76s |
| `gemini-3.8-live`       | `dsl_batch_v2`   | 1/3 · 3/3 · 2/3 · 2/3 |        33.3% |              8/12 |   5.82s |
| `gpt-realtime-2.1`      | `atomic_codeact` | 1/3 · 0/3 · 0/3 · 0/3 |         8.3% |              1/12 |   9.75s |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   | 1/3 · 0/3 · 0/3 · 0/3 |         0.0% |              1/12 |   9.21s |

Les jetons en cache figurent à part, sans être ajoutés aux entrées. Les parenthèses après la sortie indiquent combien de sessions ont fourni les mesures ; un tiret indique une donnée absente.

| Modèle                  | Variante         | Usage de CodeAct | Appels de travail moyens | Jetons observés en entrée (cache) / sortie |
| ----------------------- | ---------------- | ---------------: | -----------------------: | -----------------------------------------: |
| `gemini-4-live` (`low`) | `atomic_codeact` |              75% |                     1.17 |                416,326 (—) / 6,307 (11/12) |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   |               0% |                     1.42 |                342,287 (—) / 4,781 (12/12) |
| `gemini-3.8-live`       | `atomic_codeact` |              50% |                     2.50 |                 917,999 (219,136) / 23,514 |
| `gemini-3.8-live`       | `dsl_batch_v2`   |               0% |                     2.42 |                 761,505 (217,088) / 19,438 |
| `gpt-realtime-2.1`      | `atomic_codeact` |              25% |                     3.58 |          455,740 (373,682) / 8,774 (10/12) |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   |               0% |                     1.58 |                  228,101 (154,047) / 7,653 |

![Réussites finales, taux de réussite au premier tour, latence médiane et jetons d’entrée observés pour les trois modèles.](core12-results.svg "Figure 2. Avec le DSL, chaque Gemini réussit une tâche de plus au total. Au premier tour, les variantes sont à égalité sur Gemini 4 ; les outils atomiques avec CodeAct gagnent trois tâches sur Gemini 3.8.")

- **Les résultats finaux sont proches. Les outils atomiques avec CodeAct réussissent plus souvent au premier tour.** `atomic_codeact` atteint 18/36 (18/33, soit 54,5 %, hors échecs au démarrage) et `dsl_batch_v2` 20/36 (55,6 %). Sur 36 paires, les deux réussissent 16 fois et échouent ensemble 14 fois. La première variante réussit seule deux fois et le DSL quatre. Au premier tour, les scores sont de 18/36 (50,0 %) et 14/36 (38,9 %). Sur six erreurs `dsl_validation`, cinq viennent de `gemini-3.8-live`. Les corrections ont comblé l’écart. Sur 33 démarrages réussis côté atomique, nous avons relevé une erreur `codeact_runtime`.
- **`gemini-4-live` choisit selon la tâche.** Il appelle les outils directement pour les sessions L1 qui démarrent et passe toujours par `run_code` de L2 à L4. Il réussit les six tâches L2 et L3 sans erreur ni correction et 10 des 11 sessions démarrées. Il effectue en moyenne 1,17 appel contre 1,42 avec le DSL.
- **Le DSL réduit le contexte et la latence.** Pour Gemini, les déclarations passent de 22,7 Ko à 13,1 Ko. Le total des entrées observées baisse de 17,8 % sur Gemini 4 (11 sessions renseignées contre 12) et de 17,0 % sur Gemini 3.8. La latence médiane diminue respectivement de 2,4 et 3,9 secondes. Le gain ne justifiait pas de maintenir un second langage en parallèle de CodeAct.

Les trois erreurs de démarrage (deux chez OpenAI et une sur Gemini 4) concernent les 20 outils de `atomic_codeact`, contre aucune avec les 11 du DSL. Trois cas ne suffisent pas à incriminer le nombre d’outils. Les délais de négociation et les reconnexions restent à surveiller.

## Les limites des modèles et du protocole

1. **Localisation à haute résolution.** `gpt-realtime-2.1` obtient 1/12 dans chaque variante. Seule `l1_extreme_literal`, sans coordonnées, réussit. On compte 15 erreurs `point_miss`. Dans la recherche en quatre étapes, le premier clic manque la cible de 116 px et de 58 px respectivement. Certaines applications utilisent des références d’accessibilité ou un modèle de localisation distinct.
2. **Flux d’entrées, de sorties et de commandes.** Les API Realtime et Live testées utilisent des échanges `function_call` par tours. Skydive envoie `computer.commands` sur un canal de données WebRTC. Chaque commande porte l’horodatage de capture de l’image. Les états `begin`, `delta`, `ready` et `cancel` permettent de prévisualiser la commande en cours de génération et de retirer cet aperçu en cas d’interruption.
3. **Planification et reprise.** Les interfaces denses, les séquences de dix étapes et la reconstitution de l’état entre outils restent difficiles. Dans les deux variantes, `gemini-3.8-live` a cliqué une fois de trop après avoir sélectionné les cinq lignes en échec et lancé la relance. Pour l’accessibilité, il a sauté `find` et cliqué directement.

Ces problèmes demandent de concevoir ensemble l’entraînement des modèles et les protocoles de flux. Avec les API Live actuelles, nous gardons les outils atomiques et le moteur CodeAct existant.

[^live-arch]: `a13n-envd` [PR #2313](https://github.com/converge-ai-labs/agent-foundation/pull/2313) · Harness Live Desktop [PR #2321](https://github.com/converge-ai-labs/agent-foundation/pull/2321) · Harness UI `/computer` [PR #2323](https://github.com/converge-ai-labs/agent-foundation/pull/2323) · Service / Console [PR #2325](https://github.com/converge-ai-labs/agent-foundation/pull/2325) · [Issue #2391](https://github.com/converge-ai-labs/agent-foundation/issues/2391).

[^pr-2547]: Discriminant obligatoire pour les étapes : [PR #2547](https://github.com/converge-ai-labs/agent-foundation/pull/2547).

[^pr-2557]: Validation stricte des étapes et coordonnées : la [PR #2557](https://github.com/converge-ai-labs/agent-foundation/pull/2557) a remplacé la [PR #2552](https://github.com/converge-ai-labs/agent-foundation/pull/2552).

[^pr-2569]: Noms de touches en minuscules dans le schéma et les instructions : [PR #2569](https://github.com/converge-ai-labs/agent-foundation/pull/2569).
