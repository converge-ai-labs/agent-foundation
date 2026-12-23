---
title: Grouped ToolSearch garde cinq fonctions de contrôle dans le prompt
description: Même avec 2 000 outils, la liste des fonctions envoyée par a13n pesait 4 212 octets. Avec GPT-6.2 Sol et GPT-6 Luna, la réduction des tokens de schéma s’est accompagnée de davantage d’allers-retours.
date: '2026-12-23'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Le répertoire des outils peut grandir sans allonger le préfixe du prompt. Grouped ToolSearch garde toutes les opérations disponibles dans `ToolManager` et place cinq fonctions de contrôle fixes dans `tools`. Les schémas demandés par le modèle arrivent dans les résultats des outils. La liste des fonctions reste identique à l’octet près.

## Où passe le schéma ?

Ajouter un résultat à la fin préserve le préfixe. L’effet d’une modification de `tools` sur la réutilisation du cache dépend du fournisseur. Avec Pydantic AI 2.82.0, nous avons suivi quatre modes de transmission des définitions dans les requêtes de l’API Responses :

- **Exposed** déclare toutes les fonctions dès le départ. Le modèle peut les appeler immédiatement.
- **Native Deferred** utilise `ToolSearch()` et `defer_loading=True`. Avec ces profils, l’adaptateur a envoyé toutes les définitions marquées pour un chargement différé, ainsi que `tool_search` côté serveur. Une réponse peut contenir à la fois la recherche du serveur et l’appel de fonction à exécuter par le client.
- **Dynamic** utilise la même fonctionnalité en désactivant la recherche native et `tool_addition_mode` dans le profil. On isole ainsi le mécanisme de repli local : les fonctions révélées par `search_tools` rejoignent le tableau `tools` de la requête suivante. Désactiver seulement la recherche native permet encore d’utiliser `additional_tools` dans l’historique.
- **Grouped Proxy** utilise `ToolSearchCapability`. Le fournisseur voit `call_tool(group, tool, arguments)` avec un objet générique pour `arguments`. Le modèle lit les types lors de la découverte. Le validateur de l’outil cible vérifie l’appel.

![Trois instantanés de la liste des fonctions pour chaque méthode. Toutes passent par ToolManager.](request-shapes.svg "Figure 1. Lors du traitement d’une contestation par Sol, seule la méthode Dynamic a modifié la liste de premier niveau. Native Deferred a transmis les 100 définitions à chaque requête.")

## Trouver l’opération puis lire ses paramètres

`list_tool_groups` renvoie les domaines, leur description et leurs effectifs. `list_tools` en pagine les membres par nom canonique. `discover_tools` applique un filtre de groupe facultatif puis classe les correspondances exactes en tête. Viennent ensuite le nombre de mots-clés distincts trouvés et la pertinence dans les noms, descriptions, identifiants de groupe et champs d’entrée. `post_credit` peut aussi correspondre à `post_variance`. Avec `limit=1`, la deuxième ligne disparaît, mais le deuxième candidat reste en lice.

`auto` développe la définition en première page si le seul candidat correspond exactement au nom et si la réponse tient à la fois dans 8 KiB et dans le budget configuré. Sinon, le modèle reçoit des résumés. `full` renvoie des définitions complètes et échoue si la première est déjà trop volumineuse. Les limites par défaut sont de 32 KiB et 20 000 caractères.

Lorsque la définition est trop grande, `describe_tool` renvoie un `index` avec des pointeurs vers les éléments enfants. La politique de routage de notre test faisait référence à `#/$defs/RoutingRule`. Le pointeur RFC 6901 part de l’entrée de l’outil :

```json
{
  "group": "config",
  "tool": "apply_routing_policy",
  "pointer": "/parameters_json_schema/$defs/RoutingRule"
}
```

Le résultat est un `fragment` ; les chaînes longues sont paginées sous forme de `text`. Pour continuer, on passe `next_offset` avec le même pointeur. Harness masque les valeurs littérales sensibles **avant** la sélection : un accès direct à `default` ou `example` du champ fictif `api_token` a renvoyé `[REDACTED]`. Le filtre parcourt les nœuds physiques du schéma et évalue la cible d’un `$ref` sous son propre nom.

## Un seul point d’exécution

`call_tool(group, tool, arguments)` identifie le membre du groupe actuel et transmet l’appel à `ToolManager.handle_call()`. L’outil cible conserve sa validation des arguments, ses permissions, ses approbations et son plafond de tentatives. CodeAct vérifie séparément si l’outil est admissible, puis emprunte le même chemin d’exécution.

Un `ContextualMCP` groupé s’exécute localement et détermine les en-têtes une fois par exécution. Si l’adaptateur MCP natif omet des en-têtes personnalisés obligatoires, Harness utilise l’exécution locale si elle est activée ou refuse la configuration. Service trie les noms des outils et les clés des objets du schéma au sein de chaque connexion distante, en conservant l’ordre des sources et des éléments des tableaux.

Lors d’un transfert ou d’une compression du contexte, Harness conserve le nom et l’identité de la source des 32 derniers outils appelés au maximum. Une recherche seule ne suffit pas. Harness vérifie de nouveau la disponibilité et reconstruit les définitions complètes à partir du répertoire actuel dans un budget de contexte de 64 KiB. Une grande définition peut en évincer plusieurs petites.

## Associer ToolSearch à l’injection de compétences à la demande

Le schéma précise les arguments acceptés. La procédure indique les valeurs à fournir. Quand une source entière est groupée, les schémas et les instructions de l’ensemble d’outils arrivent lors de la découverte. Avec [l’injection de compétences à la demande](/blog/fr/just-in-time-skill-injection/), `untriggered` exclut du catalogue initial les compétences dotées de déclencheurs. Les deux catalogues peuvent ainsi atteindre des milliers d’entrées sans ajouter une description par entrée à la première requête.

La procédure de routage peut déclarer ce déclencheur dans l’en-tête de `SKILL.md` :

```yaml
triggers:
  - tool_group: config
```

Parcourir un groupe ou consulter `RoutingRule` ne déclenche pas la vérification de la procédure de la cible. C’est l’appel à `apply_routing_policy` qui la déclenche. Après la validation native des arguments et avant l’examen des règles, l’approbation ou l’exécution, Harness vérifie le `tool_id` canonique de la cible et lit son groupe dans `proxy_membership`. Dans Service, la règle `tool` portant sur `mcp/<connection_id>/*` reste valable quels que soient le préfixe affiché et le recours au proxy. `tool_group` reconnaît le même groupe pour les appels directs, relayés ou issus de CodeAct.

Si le modèle ne voit pas le texte intégral vérifié, le point de contrôle renvoie `code: skill_review_required` et `executed: false`. L’outil cible ne s’exécute pas et ne consomme aucune nouvelle tentative. Lorsqu’une seule compétence correspond et que son `SKILL.md` respecte les limites du résultat et du nombre d’octets (8 KiB par défaut), `reject_and_inline` joint le texte intégral. Le modèle peut ajuster la répartition du trafic et relancer `call_tool` sans lire de fichier supplémentaire.

Séparer `config` et `site-release` réduit le champ de recherche et associe en général une ou deux procédures à chaque appel. Relier des dizaines de compétences à un groupe unique empêche de joindre le texte et peut imposer plusieurs tours : chaque point de contrôle liste par défaut jusqu’à 8 documents à lire.

Quand une approbation différée modifie les arguments avec `override_args`, Harness vérifie si la cible de l’appel relayé déclenche de nouvelles compétences. Après compactage, même si le schéma est reconstitué, l’appel suivant peut exiger une nouvelle lecture si le texte vérifié a quitté le contexte visible.

## Un volume fixe n’élimine pas le parcours du catalogue

Nous avons généré 16 domaines avec un contexte locataire imbriqué, des identifiants de reçu, des énumérations et des descriptions de champs. Chaque catalogue local incluait un grand schéma de routage. Nous avons encodé le tableau `tools` de l’adaptateur Responses en JSON compact UTF-8 et estimé les tokens avec `o200k_base`, indépendamment de la consommation rapportée par le fournisseur. Le proxy est resté à 4 212 octets et 886 tokens.

| Outils | Exposed (o) | Exposed (tokens) | Proxy (o) | Proxy (tokens) |
| -----: | ----------: | ---------------: | --------: | -------------: |
|     50 |     114 346 |           23 076 |     4 212 |            886 |
|    100 |     179 040 |           35 699 |     4 212 |            886 |
|    250 |     373 026 |           73 614 |     4 212 |            886 |
|    500 |     695 641 |          136 692 |     4 212 |            886 |
|  1 000 |   1 343 609 |          263 785 |     4 212 |            886 |
|  2 000 |   2 636 795 |          516 742 |     4 212 |            886 |

Sur un Intel Core i5-12450H avec Python 3.13.7, nous avons chronométré les fonctions locales sur le répertoire préparé. Après deux tours de chauffe, nous avons fait varier l’ordre des requêtes sur 21 mesures. Les médianes en millisecondes excluent la préparation et l’inférence. `summary`, `auto` en recherche large et `full` ont cherché `search` ; `auto` en recherche exacte a cherché `Recertify`. La première page contenait dix résumés ou cinq définitions complètes.

| Outils | `summary` | `auto` · Exacte | `auto` · Large | `full` |
| -----: | --------: | --------------: | -------------: | -----: |
|    100 |      3,61 |            2,35 |           3,65 |   4,18 |
|    500 |     11,02 |            8,82 |          10,99 |  11,70 |
|  1 000 |     19,33 |           17,15 |          19,57 |  19,78 |
|  2 000 |     35,42 |           33,01 |          35,59 |  36,14 |

La recherche parcourt les champs d’entrée sans index persistant. Pour les résumés, nous n’avons relevé aucune copie de schéma ni lecture des instructions des sources. Avec 500 outils, une page complète a copié dix schémas et lu cinq fois les instructions. Le schéma de routage à lui seul occupait 51 290 octets. Lire l’index et une règle a demandé 5 742 + 786 octets et deux appels. Chaque appel reconstruit l’entrée expurgée.

![Le volume d’Exposed augmente avec le catalogue. La règle tient dans un fragment de 786 octets.](catalog-scale.svg "Figure 2. L’index racine a pris 4,85 ms et la requête par pointeur 3,71 ms. La réponse plus petite économise du contexte sans réduire d’autant le temps processeur.")

## Quatre processus sur deux modèles réels

GPT-6.2 Sol et GPT-6 Luna ont traité un avoir après contestation, un déploiement canari, un rapprochement de règlements et une modification du routage. Chaque processus traversait quatre ou cinq groupes en six opérations successives : trois lectures puis trois écritures. Un backend en mémoire vérifiait le JSON Schema, l’ordre, les identifiants, le contexte du locataire et le reçu précédent. Nous avons vérifié séparément les valeurs enregistrées. La réussite exigeait trois écritures correctes, aucun changement invalide enregistré et le reçu final dans la réponse.

Chaque modèle a exécuté chaque processus une fois par condition. Avec 100 outils, la politique de routage était compacte ; avec 500, nous avons ajouté 80 réglages facultatifs et davantage d’outils. Les deux points de terminaison ont accepté 500 fonctions exposées et même 4 097 petites fonctions de test. Avec 8 192 fonctions à un champ, Sol a renvoyé HTTP 400 et Luna 500. Luna a accepté 10 001 fonctions plus courtes sans paramètres. Nous n’avons pas identifié de plafond numérique commun à toutes les charges.

Nous avons mesuré la découverte des outils sans activer la vérification des compétences. Les tableaux regroupent 56 exécutions sur `388064a09` et les 8 exécutions de Sol avec Grouped Proxy sur `5d9a83f83`.

Les 64 exécutions ont réussi, avec 192/192 écritures correctes, zéro changement invalide enregistré, zéro événement `ModelRetry` et zéro erreur de schéma.

Les deux modèles ont lu l’index, demandé `RoutingRule` et appliqué la répartition autorisée de 15 % du trafic avec un contrôle de latence. Avec Native Deferred, le grand schéma est intervenu à cette étape et l’entrée de Sol est passée de 31 203 à 38 780 tokens.

![Total moyen de tokens, entrée hors cache, taux de succès du cache et écritures correctes pour les deux modèles et tailles.](workflow-cost.svg "Figure 3. Dynamic a consommé le moins de tokens aux deux tailles. À 500 outils, Grouped Proxy a nécessité en moyenne 18 requêtes sur Sol et 18,25 sur Luna. Native Deferred en a utilisé sept sur chaque modèle.")

<details>
<summary>Moyennes par exécution sur les quatre processus</summary>

| Outils | Modèle | Méthode         |  Initiale |     Entrée |   En cache | Hors cache | Sortie |      Total | Taux de succès |
| ------ | ------ | --------------- | --------: | ---------: | ---------: | ---------: | -----: | ---------: | -------------: |
| 100    | Sol    | Exposed         | 17 977,25 |  127 997,5 |  122 637,5 |      5 360 | 375,75 | 128 373,25 |        95,81 % |
| 100    | Sol    | Native Deferred |     6 767 |     55 944 |  50 175,75 |   5 768,25 |    488 |     56 432 |        89,69 % |
| 100    | Sol    | Dynamic         |       386 |     37 578 |     36 236 |      1 342 |    465 |     38 043 |        96,43 % |
| 100    | Sol    | Grouped Proxy   |  1 636,75 |  70 692,75 |     64 669 |   6 023,75 | 684,75 |   71 377,5 |        91,48 % |
| 100    | Luna   | Exposed         | 17 975,25 |  128 140,5 | 122 656,75 |   5 483,75 | 383,25 | 128 523,75 |        95,72 % |
| 100    | Luna   | Native Deferred |  6 781,75 |     56 285 |  49 534,25 |   6 750,75 |    566 |     56 851 |        88,01 % |
| 100    | Luna   | Dynamic         |       376 |  37 742,25 |     36 322 |   1 420,25 |    563 |  38 305,25 |        96,24 % |
| 100    | Luna   | Grouped Proxy   |  1 635,75 |   67 738,5 |     61 726 |    6 012,5 |  834,5 |     68 573 |        91,12 % |
| 500    | Sol    | Exposed         | 96 269,25 |  676 041,5 |  650 949,5 |     25 092 |    366 |  676 407,5 |        96,29 % |
| 500    | Sol    | Native Deferred | 30 369,25 |  228 230,5 | 214 041,75 |  14 188,75 | 491,25 | 228 721,75 |        93,78 % |
| 500    | Sol    | Dynamic         |    389,25 |  75 606,25 |  74 179,25 |      1 427 |    475 |  76 081,25 |        98,11 % |
| 500    | Sol    | Grouped Proxy   |  1 635,25 |  76 717,75 |   70 323,5 |   6 394,25 | 688,75 |   77 406,5 |        91,67 % |
| 500    | Luna   | Exposed         | 96 265,75 |  676 126,5 |    651 112 |   25 014,5 | 378,75 | 676 505,25 |        96,30 % |
| 500    | Luna   | Native Deferred | 30 386,75 | 228 667,25 | 215 273,25 |     13 394 | 581,25 |  229 248,5 |        94,14 % |
| 500    | Luna   | Dynamic         |     379,5 |   79 291,5 |  77 669,75 |   1 621,75 | 588,25 |  79 879,75 |        97,95 % |
| 500    | Luna   | Grouped Proxy   |     1 637 |  83 983,75 |  76 760,25 |    7 223,5 | 844,25 |     84 828 |        91,40 % |

| Outils | Modèle | Méthode         | Requêtes | Appels | Secondes |
| ------ | ------ | --------------- | -------: | -----: | -------: |
| 100    | Sol    | Exposed         |        7 |      6 |   23,824 |
| 100    | Sol    | Native Deferred |        7 |     12 | 27,69625 |
| 100    | Sol    | Dynamic         |    11,25 |  10,25 | 27,54025 |
| 100    | Sol    | Grouped Proxy   |    17,75 |  16,75 |    34,81 |
| 100    | Luna   | Exposed         |        7 |      6 |   31,625 |
| 100    | Luna   | Native Deferred |        7 |     12 | 46,63375 |
| 100    | Luna   | Dynamic         |       10 |      9 |   35,806 |
| 100    | Luna   | Grouped Proxy   |       17 |     16 | 56,62225 |
| 500    | Sol    | Exposed         |        7 |      6 |  34,2525 |
| 500    | Sol    | Native Deferred |        7 |     12 | 36,61925 |
| 500    | Sol    | Dynamic         |    11,25 |  10,25 | 27,86325 |
| 500    | Sol    | Grouped Proxy   |       18 |     17 |    37,06 |
| 500    | Luna   | Exposed         |        7 |      6 | 41,15825 |
| 500    | Luna   | Native Deferred |        7 |     12 |  62,8035 |
| 500    | Luna   | Dynamic         |     11,5 |   10,5 | 44,73825 |
| 500    | Luna   | Grouped Proxy   |    18,25 |  17,25 | 61,33025 |

</details>

<details>
<summary>Totaux sur les quatre processus</summary>

| Outils | Modèle | Méthode         | Initiale |    Entrée |  En cache | Hors cache | Sortie |     Total | Taux de succès |
| ------ | ------ | --------------- | -------: | --------: | --------: | ---------: | -----: | --------: | -------------: |
| 100    | Sol    | Exposed         |   71 909 |   511 990 |   490 550 |     21 440 |  1 503 |   513 493 |        95,81 % |
| 100    | Sol    | Native Deferred |   27 068 |   223 776 |   200 703 |     23 073 |  1 952 |   225 728 |        89,69 % |
| 100    | Sol    | Dynamic         |    1 544 |   150 312 |   144 944 |      5 368 |  1 860 |   152 172 |        96,43 % |
| 100    | Sol    | Grouped Proxy   |    6 547 |   282 771 |   258 676 |     24 095 |  2 739 |   285 510 |        91,48 % |
| 100    | Luna   | Exposed         |   71 901 |   512 562 |   490 627 |     21 935 |  1 533 |   514 095 |        95,72 % |
| 100    | Luna   | Native Deferred |   27 127 |   225 140 |   198 137 |     27 003 |  2 264 |   227 404 |        88,01 % |
| 100    | Luna   | Dynamic         |    1 504 |   150 969 |   145 288 |      5 681 |  2 252 |   153 221 |        96,24 % |
| 100    | Luna   | Grouped Proxy   |    6 543 |   270 954 |   246 904 |     24 050 |  3 338 |   274 292 |        91,12 % |
| 500    | Sol    | Exposed         |  385 077 | 2 704 166 | 2 603 798 |    100 368 |  1 464 | 2 705 630 |        96,29 % |
| 500    | Sol    | Native Deferred |  121 477 |   912 922 |   856 167 |     56 755 |  1 965 |   914 887 |        93,78 % |
| 500    | Sol    | Dynamic         |    1 557 |   302 425 |   296 717 |      5 708 |  1 900 |   304 325 |        98,11 % |
| 500    | Sol    | Grouped Proxy   |    6 541 |   306 871 |   281 294 |     25 577 |  2 755 |   309 626 |        91,67 % |
| 500    | Luna   | Exposed         |  385 063 | 2 704 506 | 2 604 448 |    100 058 |  1 515 | 2 706 021 |        96,30 % |
| 500    | Luna   | Native Deferred |  121 547 |   914 669 |   861 093 |     53 576 |  2 325 |   916 994 |        94,14 % |
| 500    | Luna   | Dynamic         |    1 518 |   317 166 |   310 679 |      6 487 |  2 353 |   319 519 |        97,95 % |
| 500    | Luna   | Grouped Proxy   |    6 548 |   335 935 |   307 041 |     28 894 |  3 377 |   339 312 |        91,40 % |

| Outils | Modèle | Méthode         | Requêtes | Appels | Secondes | Réussites | Écritures |
| ------ | ------ | --------------- | -------: | -----: | -------: | --------: | --------: |
| 100    | Sol    | Exposed         |       28 |     24 |   95,296 |       4/4 |     12/12 |
| 100    | Sol    | Native Deferred |       28 |     48 |  110,785 |       4/4 |     12/12 |
| 100    | Sol    | Dynamic         |       45 |     41 |  110,161 |       4/4 |     12/12 |
| 100    | Sol    | Grouped Proxy   |       71 |     67 |  139,221 |       4/4 |     12/12 |
| 100    | Luna   | Exposed         |       28 |     24 |    126,5 |       4/4 |     12/12 |
| 100    | Luna   | Native Deferred |       28 |     48 |  186,535 |       4/4 |     12/12 |
| 100    | Luna   | Dynamic         |       40 |     36 |  143,224 |       4/4 |     12/12 |
| 100    | Luna   | Grouped Proxy   |       68 |     64 |  226,489 |       4/4 |     12/12 |
| 500    | Sol    | Exposed         |       28 |     24 |   137,01 |       4/4 |     12/12 |
| 500    | Sol    | Native Deferred |       28 |     48 |  146,477 |       4/4 |     12/12 |
| 500    | Sol    | Dynamic         |       45 |     41 |  111,453 |       4/4 |     12/12 |
| 500    | Sol    | Grouped Proxy   |       72 |     68 |  148,249 |       4/4 |     12/12 |
| 500    | Luna   | Exposed         |       28 |     24 |  164,633 |       4/4 |     12/12 |
| 500    | Luna   | Native Deferred |       28 |     48 |  251,214 |       4/4 |     12/12 |
| 500    | Luna   | Dynamic         |       46 |     42 |  178,953 |       4/4 |     12/12 |
| 500    | Luna   | Grouped Proxy   |       73 |     69 |  245,321 |       4/4 |     12/12 |

</details>

L’entrée initiale est celle de la première requête. Le total additionne entrée et sortie ; l’entrée hors cache déduit les lectures du cache. Le taux de succès du cache divise les lectures cumulées par l’entrée cumulée. Les appels comprennent les recherches du serveur et les contrôles invoqués par le modèle ; chaque `call_tool` compte une fois. Le chronométrage couvre l’exécution de Harness avec jusqu’à quatre exécutions simultanées. Le cache était partagé : trois des quatre exécutions de Luna avec 500 outils exposés ont démarré avec 95 872 tokens en cache chacune.

## Choisir entre proxy et découverte différée

À 500 outils, Grouped Proxy a émis plus de requêtes mais consommé moins de tokens qu’Exposed et Native Deferred. Les réductions sont calculées à partir des moyennes par processus.

| Grouped Proxy à 500 outils    |    Sol |   Luna |
| ----------------------------- | -----: | -----: |
| Total vs Exposed              | 88,6 % | 87,5 % |
| Total vs Native Deferred      | 66,2 % | 63,0 % |
| Hors cache vs Exposed         | 74,5 % | 71,1 % |
| Hors cache vs Native Deferred | 54,9 % | 46,1 % |
| Taux de succès du cache       | 91,7 % | 91,4 % |

Dynamic a consommé le moins de tokens au total (76,1 k sur Sol et 79,9 k sur Luna) et en entrée hors cache (1,4 k et 1,6 k), avec des taux de succès de 98,1 % et 98,0 %. Sur le parcours de routage de Sol, `tools` est passé de 20 à 30 entrées et la requête suivante a réutilisé 13 032 de ses 13 153 tokens d’entrée. Dynamic a nécessité en moyenne 11,25 et 11,5 requêtes, contre 18 et 18,25 pour Grouped Proxy.

Choisissez [Grouped ToolSearch](/docs/fr/a13n-harness/tool-search/) pour garder fixe la liste transmise au fournisseur, lire une partie d’un grand `$defs` ou associer des procédures à des règles `tool_group` précises. Si la recherche native peut renvoyer un appel typé dans la même réponse ou si le chargement dynamique de petits schémas exploite bien le cache, comparez les allers-retours, l’entrée hors cache et le total des tokens chez le fournisseur visé.
