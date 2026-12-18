---
title: 'Architecture de Service : exécution distribuée, contrôle par bail et état durable'
sidebarTitle: Architecture détaillée
description: Explorez la machine à états accept/claim/execute/seal, les points de contrôle S3 protégés par bail, le nettoyage via la boîte d’envoi, les flux SSE provisoires sur Redis et la comptabilisation de l’usage par écarts.
---

Cette page explique comment `a13n-service` répartit l’exécution d’agents entre des réplicas `control` sans état et des réplicas `worker` qui acquièrent des baux. Cette architecture permet de changer d’échelle horizontalement tout en isolant les locataires, en assurant la reprise après incident et en gardant les transactions de base de données courtes. Pour les commandes d’exploitation et l’utilisation de l’API, consultez [Exploiter Service](operations.md) et [Agents, conversations et exécutions](agents-and-runs.md).

## Machine à états en quatre étapes (`accept` → `claim` → `execute` → `seal`)

Service exécute les tours d’agents sur des réplicas `worker` sous bail, en dehors des gestionnaires de requêtes HTTP. Les sessions et transactions PostgreSQL se limitent à quatre transitions atomiques de courte durée. L’inférence du modèle, l’attente des outils, le transfert d’objets et les flux SSE restent hors des transactions :

```mermaid
sequenceDiagram
    participant Client
    participant Control as Réplica control
    participant PG as PostgreSQL (source de référence)
    participant Redis as Redis (réveil et SSE)
    participant Worker as Réplica worker
    participant S3 as Stockage objet (zstd)

    Client->>Control: POST /api/v1/threads/{id}/inbox (Idempotency-Key)
    Control->>PG: 1. ACCEPT : ajoute l’entrée et fige l’exécution (révision, montages, politique)
    Control->>Redis: Publie un signal de réveil pour les workers
    Control-->>Client: 201 {thread, entry, run}
    Worker->>PG: 2. CLAIM : acquiert le bail de la tentative (renouvellement périodique et jeton)
    loop 3. EXECUTE (hors transaction)
        Worker->>Redis: Publie les trames AG-UI provisoires
        Worker->>S3: Écrit l’état, la fin du flux et les pages d’affichage immuables au format zstd
        Worker->>PG: Transaction courte sous bail : met à jour le pointeur et planifie le nettoyage
    end
    Worker->>PG: 4. SEAL : fige l’état final, la sortie et usage_at_seal, prépare les webhooks
```

1. **Accepter (`accept`) :** vérifie le droit `run` de l’appelant et l’idempotence sur `(workspace_id, principal_id, request_key)`, puis insère la ligne dans `inbox_entries` (`message`, `child_result`, `child_message`, `tool_result`, `browser_handback` ou `desktop_handback`). Si le fil peut démarrer une exécution, Service fige `agent_revision_id`, `app_activation`, la politique `execution`, `RunConfiguration` et `RequestContext` sur la nouvelle ligne de `runs`.
2. **Acquérir un bail (`claim`) :** un réplica `worker` prend en charge une exécution admissible en créant une ligne `Attempt` numérotée dont le bail est renouvelable. Il libère immédiatement la connexion à la base, avant de construire `ExecutableAgent`.
3. **Exécuter (`execute`) :** le worker pilote Harness en mémoire, diffuse les événements provisoires vers Redis et écrit les points de contrôle compressés avec zstd dans S3, sous des clés aléatoires uniques par tentative. Il met à jour les pointeurs dans des transactions PostgreSQL de quelques millisecondes qui vérifient qu’il détient toujours le bail de la tentative active.
4. **Sceller (`seal`) :** enregistre le résultat final immuable (`completed`, `waiting`, `failed` ou `cancelled`), marque les entrées intégrées comme `consumed` (`incorporated_checkpoint_seq`), fige `usage_at_seal` et prépare les webhooks de cycle de vie dans la boîte d’envoi transactionnelle.

## Exécution logique, tentatives et exclusion des workers obsolètes

La séparation entre une **exécution** (`Run`) et ses **tentatives** physiques (`Attempt`) permet une reprise après incident tout en évitant que deux workers modifient le même état :

- **Arrêt ou préemption d’un worker :** si un worker s’arrête et que le bail expire, un balayage rend l’exécution à nouveau disponible (`attempts < max_attempts`). Un autre worker acquiert la tentative N+1, télécharge le dernier `runs.checkpoint` validé depuis S3 et retransmet les entrées attribuées ou les décisions `resume` qui ne figurent pas encore dans `incorporated_checkpoint_seq`. L’exécution se poursuit avec le **même** `run_id` et la révision d’agent épinglée à l’origine.
- **Contrôle du bail avant transfert et avant mise à jour du pointeur :** une tentative diffère l’envoi d’un point de contrôle vers S3 s’il reste moins de `objects.timeout` secondes sur son bail local. Même si un délai réseau retarde l’envoi d’un worker remplacé, les clés S3 sont à écriture unique (`orgs/{org}/runs/{run}/state/{attempt}/{128-bit-random}`), de sorte que les deux workers utilisent des clés distinctes. PostgreSQL refuse ensuite la mise à jour du pointeur par l’ancien worker, car `runs.current_attempt_id` désigne déjà la tentative suivante.

## Références aux objets et pool dédié au nettoyage

Service utilise des `PUT` S3 sans condition, sans table distincte pour tenir un catalogue mutable des objets. Un objet est accessible si, et seulement si, le `checkpoint` ou le `tail` validé d’une exécution, son catalogue de `pages` d’affichage ou une ligne de `compactions` le référence :

| Préfixe d’objet                                             | Contenu                                                                                            | Déclenchement du nettoyage                                                                                                               |
| ----------------------------------------------------------- | -------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `orgs/{org}/runs/{run}/state/{attempt}/{random}`            | `HarnessState` compressé, sans `a13n.usage`                                                        | Lors de la mise à jour des pointeurs, les anciennes clés d’état et de fin de flux sont ajoutées à la boîte d’envoi `checkpoint_cleanup`. |
| `orgs/{org}/runs/{run}/tail/{attempt}/{random}` et `pages/` | Fin du flux d’affichage en direct et pages scellées de la transcription AG-UI                      | Les clés des tentatives remplacées ou orphelines sont balayées lors d’une reprise par un autre worker et à la clôture de l’exécution.    |
| `orgs/{org}/runs/{run}/contents/` et `subagents/`           | Gros éléments binaires externalisés et points de contrôle des sous-agents intégrés qui ont terminé | L’ensemble figé des objets conservés avec l’exécution scellée inclut ces objets pour permettre les branches et reprises ultérieures.     |
| `compactions/{workspace}/{hash}/{kind}.json`                | Entrées complètes du compactage en arrière-plan et résumés produits                                | Nettoyage par `checkpoint_cleanup` une fois `disposition` stabilisé et les baux expirés.                                                 |

Dans les déploiements S3, les réplicas `control` et `all` utilisent un pool dédié au nettoyage (`objects.cleanup_max_pool_connections`, `4` par défaut), distinct des connexions de lecture au premier plan (`objects.max_pool_connections`, `32` par défaut). Le balayage par préfixe laisse ainsi aux lectures de l’API leur capacité propre.

## Observation sur deux plans, écarts d’usage et recherche plein texte

Service distingue les **données immuables de la base**, protégées par des triggers PostgreSQL `BEFORE UPDATE/DELETE` sur `audit_events`, `agent_revisions`, `skill_revisions`, `uploads`, `usage_records` et les lignes scellées de `runs`, des **projections dérivées en temps réel** :

- **Flux de session provisoires dans Redis et pages d’affichage de référence :** `GET /api/v1/sessions/{id}/stream` suit les flux Redis et diffuse les tokens en direct depuis n’importe quel réplica `control`. À la reconnexion, les clients et la vue Debug de Console lisent les pages d’affichage validées et les pointeurs de fin de flux dans PostgreSQL et S3. Ces vues se resynchronisent même si Redis redémarre.
- **Réservations `model_dispatches` et écarts `usage_records` :** avant chaque appel au modèle, le worker enregistre dans une transaction courte une réservation `model_dispatches(call_id, ...)` imputée à `max_usage.requests`. Les écarts d’usage sont intégrés de façon monotone, avec un seul rédacteur par périmètre (`after_sequence <= stored_sequence`) et un `price_snapshot` figé à l’envoi de l’appel. Une tentative dont le bail a expiré peut encore signaler un usage tardif, sans pouvoir modifier les points de contrôle.
- **Recherche des exécutions avec Jieba et `tsvector`, sans extension :** le filtre `text_query` sur `/sessions`, `/threads` et `/runs` utilise une colonne PostgreSQL `tsvector` avec index GIN (`runs.search_vector`). Python la remplit hors des sessions de base de données avec une version épinglée du tokenizer déterministe `jieba`. Il découpe les identifiants camelCase et snake_case, conserve le début et la fin des textes dans des extraits limités à 8 Kio pour l’utilisateur et à 16 Kio pour l’assistant, puis maintient le vecteur sous 512 Kio en retirant les tours intermédiaires dans l’ordre d’arrivée. Aucune extension PostgreSQL en C n’est requise.
