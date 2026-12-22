---
title: API Realtime (alpha)
description: Lancez une conversation vocale native dans Service avec OpenAI, Azure OpenAI, Gemini Live ou xAI via WebRTC ou WebSocket PCM.
---

L’API Realtime de Service connecte un client à un agent doté d’un modèle temps réel natif. L’audio et le texte s’intègrent à la même conversation, avec les outils de l’agent et son historique. L’API est en **alpha** : prévoyez que de nouveaux champs et types d’événements puissent être ajoutés.

## Démarrer une conversation

Choisissez comme modèle principal de l’agent un [modèle](models.md) doté d’une API d’appel en temps réel. Depuis votre backend, utilisez une [clé API d’espace de travail](connect-application.md) disposant de la permission `run`. Récupérez les capacités, puis demandez un ticket à usage unique :

```bash
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime?agent_id=$AGENT_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"

curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime/sessions" \
  -H "Authorization: Bearer $A13N_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"agent_id\":\"$AGENT_ID\",\"transport\":\"websocket\"}"
```

Vérifiez `can_start` et `transports` avant de créer un ticket. La réponse de disponibilité indique aussi les fréquences d’échantillonnage PCM, la durée maximale configurée et la possibilité d’interrompre manuellement le modèle. Pour savoir quelles pièces jointes image accepte le modèle choisi, consultez `accepts_images`, `supported_image_types` et `max_images_per_input`.

Transmettez au client média uniquement la réponse contenant le ticket. Utilisez le ticket avant son expiration (`expires_in`, soit 30 secondes) en vous connectant à `websocket_path` sur l’origine de Service. Proposez le sous-protocole et le ticket dans cet ordre :

```js
const endpoint = new URL(ticket.websocket_path, serviceOrigin);
endpoint.protocol = endpoint.protocol === "https:" ? "wss:" : "ws:";
const socket = new WebSocket(endpoint, [ticket.subprotocol, ticket.ticket]);
socket.binaryType = "arraybuffer";
socket.onmessage = ({ data }) => {
  if (typeof data !== "string") return; // Play PCM at audio_output_hz.
  const event = JSON.parse(data);
  if (event.type === "ready") {
    socket.send(JSON.stringify({ type: "text", text: "What can you do?" }));
  }
};
```

La réponse contenant le ticket fournit `session_id`, `thread_id` et `run_id`. La trame `accepted` confirme la création de l’exécution. Attendez `ready` avant d’envoyer du texte ou des médias ; la connexion ouverte avec le ticket ne nécessite aucune trame de démarrage distincte. Pour raccrocher, envoyez `{"type":"stop"}` et coupez immédiatement la capture et la lecture locales. `sealed` confirme l’état final de l’exécution. Si la connexion se ferme avant, interrogez `GET /api/v1/runs/{run_id}` avant de vous reconnecter.

## Poursuivre une conversation ou créer une branche

Indiquez `agent_id` dans la demande de ticket et choisissez le point de départ de l’appel :

| Objectif                                        | Champs de la demande de ticket                                                                                                                                                                                                                            |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Démarrer une nouvelle conversation              | Omettez `thread_id` et `fork_run_id`. Utilisez `draft` pour le texte initial, `memory` pour les paramètres de mémoire de la session, et `memories` et `environments` pour les montages initiaux du fil.                                                   |
| Poursuivre la conversation                      | Transmettez le `thread_id` existant pour poursuivre à partir de l’historique enregistré lorsque le fil est ouvert et inactif. Indiquez cet identifiant dans la requête de disponibilité.                                                                  |
| Créer une branche à partir d’un appel précédent | Indiquez l’identifiant de l’exécution temps réel clôturée dans `fork_run_id` et son `agent_id` d’origine. La branche ouvre un nouveau fil dans la même session et hérite de l’historique, de la révision de l’agent et des options de l’exécution source. |

Quand le fil est inactif, vous pouvez passer d’une exécution textuelle classique à un appel temps réel, et inversement. Pour l’appel, choisissez une révision dont le modèle principal est compatible temps réel ou renseignez `options.overrides.model` avec la clé du modèle temps réel dans la demande de ticket. Si vous remplacez le modèle, transmettez la même clé dans `model` lors de la requête de disponibilité. Choisissez un modèle non temps réel pour revenir à une [exécution textuelle classique](agents-and-runs.md#submit-a-message). Avec WebSocket, utilisez `audio: false` pour envoyer du texte ou des images prises en charge et recevoir des réponses vocales. WebRTC exige une entrée audio.

## Joindre des images à un appel vocal

Joignez des images avant ou pendant l’appel, avec ou sans texte. Console propose les pièces jointes si le modèle sélectionné les prend en charge :

- OpenAI Realtime et Azure OpenAI Realtime : jusqu’à quatre images JPEG ou PNG par message.
- Gemini Live : un JPEG par message, car un message textuel ne peut prendre en compte que l’image la plus récente.
- NexusHub Live — une image JPEG par message.
- OpenAI GPT-Live et Grok Voice : aucune pièce jointe. L’adaptateur GPT-Live ne transmet pas ensemble la question saisie et l’image au backend de vision.

Chaque image peut faire jusqu’à 4 MiB. Les limites de téléversement du déploiement s’appliquent également.

Les clients API lisent `accepts_images`, `supported_image_types` et `max_images_per_input` dans `GET /api/v1/realtime`. Téléversez chaque fichier avec `POST /api/v1/uploads`, puis enregistrez-le comme ressource via `POST /api/v1/assets`. Indiquez les identifiants des ressources dans `draft_asset_ids` lors de la demande de ticket pour les joindre au brouillon initial. Pendant l’appel, envoyez `{"type":"input","text":"What do you see?","asset_ids":["ast_…"],"respond":true}` via le WebSocket. Omettez `text` pour envoyer uniquement des images. `respond` vaut `true` par défaut ; passez-le à `false` pour fournir une entrée sans demander de réponse. Les champs texte acceptent jusqu’à 8 192 caractères. Une trame `invalid_argument` avec `recoverable: true` signale une entrée rejetée que vous pouvez corriger sans vous reconnecter.

## Choisir un fournisseur et un transport

| API du modèle     | Fournisseur           | Transports audio      | PCM en entrée / sortie | Vérification dans Service                    |
| ----------------- | --------------------- | --------------------- | ---------------------- | -------------------------------------------- |
| `openai.realtime` | OpenAI Realtime       | WebRTC, WebSocket PCM | 24 / 24 kHz            | Adaptateur amont et tests déterministes      |
| `openai.live`     | OpenAI GPT-Live       | WebRTC, WebSocket PCM | 24 / 24 kHz            | Adaptateur amont et tests déterministes      |
| `nexushub.live`   | NexusHub GPT-Live 1.2 | WebSocket PCM         | 24 / 24 kHz            | Boucle WebRTC locale avec passerelle simulée |
| `azure.realtime`  | Azure OpenAI Realtime | WebRTC, WebSocket PCM | 24 / 24 kHz            | Adaptateur amont et tests déterministes      |
| `google.realtime` | Google Gemini Live    | WebSocket PCM         | 16 / 24 kHz            | Adaptateur amont et tests déterministes      |
| `xai.realtime`    | xAI Grok Voice        | WebSocket PCM         | 24 / 24 kHz            | Adaptateur amont et tests déterministes      |

Le tableau présente les vérifications réalisées avec des transports et des adaptateurs simulés. Testez le modèle et les transports prévus pour votre déploiement en appelant les fournisseurs avec vos propres identifiants.

- **WebSocket PCM :** envoyez et recevez des trames binaires en PCM mono signé sur 16 bits, dans l’ordre little-endian. Chaque trame d’entrée doit contenir des échantillons entiers et faire au plus 16 KiB. Rééchantillonnez la capture à la fréquence `ready.audio_input_hz` et lisez la sortie à la fréquence `ready.audio_output_hz`. L’ancien alias `ready.audio_hz` désigne toujours la sortie. Consultez `ready.supports_interruption` pour déterminer s’il faut proposer une interruption manuelle.
- **WebRTC :** créez une `RTCPeerConnection` audio uniquement. Le champ `ice_servers` du ticket peut fournir la configuration STUN ou TURN. Dans la configuration du navigateur, omettez les champs facultatifs de nom d’utilisateur et de secret lorsqu’ils sont vides. Envoyez le SDP local sous la forme `{"type":"offer","sdp":"…"}` dans les 10 secondes suivant l’acceptation du WebSocket (jusqu’à 32 768 caractères), puis appliquez `answer.sdp`. Attendez `ready` et l’établissement de la connexion entre pairs avant de démarrer l’audio. Le navigateur négocie son format média indépendamment des fréquences PCM indiquées par Service.

Les restrictions suivantes concernent les connexions directes. NexusHub Live se configure séparément. Les identifiants du fournisseur restent dans Service. Utilisez les endpoints officiels : `api.openai.com`, `api.x.ai`, `generativelanguage.googleapis.com` ou le `resource_endpoint` Azure OpenAI sur `*.openai.azure.com`. Utilisez la clé API du fournisseur, avec l’authentification Bearer par défaut pour OpenAI. Les appels temps réel ne prennent pas en charge les passerelles personnalisées, les en-têtes supplémentaires ni les en-têtes d’affinité de session. Laissez `base_url` non renseigné pour Azure (utilisez `resource_endpoint`) et Gemini (utilisez l’endpoint par défaut).

### NexusHub Live

NexusHub doit proposer `POST /v1/live/tasks` avec `gpt-live.v1` et `POST /v1/chat/completions`. Le même jeton doit autoriser les deux appels. Sur Control et Worker, définissez `providers.nexushub_live_base_url = "https://gateway.example.com/v1"` en remplaçant le domaine par celui de votre passerelle. Sans ce paramètre, l’intégration reste désactivée. Autorisez Worker à joindre la passerelle HTTPS, le service de signalisation WSS indiqué sur le ticket et le pair WebRTC distant en UDP.

Dans **Modèles → Ajouter un modèle**, sélectionnez un fournisseur compatible de type `openai` avec exactement la même URL de base. Choisissez l’authentification Bearer et saisissez le jeton NexusHub dans le champ de clé API, sans en-têtes supplémentaires ni affinité de session. Choisissez **NexusHub GPT-Live 1.2** (`nexushub.live`). Saisissez la clé de capacité Live suivie de `+` et du nom d’un modèle Chat Completions capable d’analyser des images et d’appeler des fonctions, par exemple `live-ability+vision-planner`. Affectez le modèle enregistré à l’agent. Vérifiez `can_start` et la durée maximale avant d’émettre le ticket. La limite est de 270 secondes ou celle du déploiement si elle est inférieure.

Utilisez WebSocket PCM pour capter et lire le son simultanément. Pour partager l’écran, envoyez une série de messages `{"type":"input","asset_ids":["ast_…"],"respond":false}` en référençant une ressource JPEG existante par message. Worker transmet la dernière image sur une piste vidéo WebRTC en émission seule. Chaque transfert augmente le stockage et la latence. Avec un bureau Computer connecté, Worker peut transmettre les images directement sans déclencher de réponse. Le client et Service ne négocient aucune piste vidéo brute.

GPT-Live attribue un ID à chaque tâche déléguée. Worker transmet la transcription récente, la dernière image JPEG disponible, les instructions de l’agent et les définitions des outils à un second modèle sur la même passerelle. Ce modèle peut proposer un appel d’outil par tâche. L’agent valide les arguments, gère les approbations et exécute l’outil. La session vocale reçoit le résultat sous forme de texte. Les deux modèles peuvent entraîner des frais. Vérifiez que votre politique de données autorise le partage de l’écran et de la conversation avec les deux modèles.

## Gérer les sous-titres, les approbations et les interruptions vocales

- **Sous-titres :** utilisez les trames `transcript` pour mettre à jour les sous-titres selon `message_id` et `role` (`user` ou `assistant`). Remplacez le texte courant par `text` ; `final: true` indique que la transcription est terminée. Après l’appel, lisez la transcription enregistrée dans les [éléments d’affichage de l’exécution](stream-and-read-results.md#results).
- **Approbation des outils :** affichez `name` et `arguments` (une chaîne) de l’outil à partir de `approval_required`. Renvoyez `{"type":"approval","call_id":"…","approve":true}` ou définissez `approve` à `false`. Fermez la demande après l’envoi de la décision ou à la réception de `approval_expired` pour ce `call_id`. Fermez toutes les demandes quand la connexion se termine, puis consultez le résultat enregistré de l’outil pour vérifier ce qui a été exécuté.
- **Interruption en PCM :** suivez la position en octets de chaque trame binaire de sortie en partant de zéro, même pour les trames écartées localement. Après une discontinuité dans la sortie, `playback_position.offset` indique la position de début de la prochaine trame. En cas d’interruption, arrêtez la lecture et videz la file d’attente audio, puis envoyez `{"type":"interrupt","played_bytes":6000}` si, par exemple, l’appareil a lu 1 200 octets de la trame qui commence à la position 4 800. Attendez `interrupted` avant de lire de nouveau l’audio. Les modèles qui prennent en charge la troncature utilisent la position pour conserver la partie déjà lue.
- **Interruption en WebRTC :** coupez le son de la lecture locale et envoyez `{"type":"interrupt"}`. Rétablissez le son sur `playback_start` pour une nouvelle prise de parole, ou sur `playback_end` si le fournisseur poursuit la réponse interrompue (par exemple GPT-Live). La trame `interrupted` confirme la prise en compte de l’interruption. Les clients peuvent réagir à `barge_in`, émis par le serveur lorsqu’il détecte un début de parole ou reçoit une interruption du fournisseur, et utiliser `ready.supports_interruption` pour décider d’afficher ou non un bouton d’interruption manuelle.

## Gérer les limites et les erreurs

La réponse contenant le ticket indique la durée maximale effective dans `max_duration_seconds`. Omettez ce champ de la requête pour utiliser la limite du serveur (30 minutes par défaut), ou demandez une durée comprise entre 30 secondes et cette limite. Le compte à rebours commence à l’ouverture de la connexion au fournisseur. Si la limite dépasse 60 secondes, Service envoie un seul `limit_warning` avec `remaining_seconds: 60`. Par défaut, Service autorise cinq minutes d’inactivité conversationnelle. La parole, les messages texte, le travail des outils et les décisions d’approbation comptent comme de l’activité. Le délai d’inactivité est suspendu pendant qu’un outil travaille au premier plan ou qu’une demande d’approbation est en attente. Pour désactiver l’expiration pour inactivité, définissez `worker.realtime_idle_seconds` à `0`. Le cas échéant, fixez `options.max_usage.requests` pour plafonner le nombre de requêtes au modèle.

`ending` demande au client d’arrêter la capture et la lecture pendant que Service enregistre l’exécution. Examinez `sealed.status`, `sealed.reason` s’il est présent, et `code` dans les trames d’erreur. Pendant un déploiement, surveillez également les trames `draining` avec `code: "worker_draining"` :

| Code ou motif                                  | Action du client                                                                                                             |
| ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `duration_limit`, `idle_timeout`               | L’exécution s’est terminée à l’état `completed`. Lancez un nouvel appel sur le même fil pour poursuivre.                     |
| `usage_limit_exceeded`, `authority_revoked`    | Attendez que le budget ou les droits d’accès changent avant de recommencer.                                                  |
| `invalid_argument`                             | Corrigez la requête ou la trame. Si la trame d’erreur contient `recoverable: true`, corrigez l’entrée sur la même connexion. |
| `realtime_transport_failed`, `worker_draining` | Vérifiez l’exécution et le fil, puis demandez un nouveau ticket en appliquant un délai progressif entre les tentatives.      |
| `realtime_unavailable`                         | Vérifiez à nouveau la disponibilité, ainsi que l’état de préparation de Service ou du fournisseur.                           |
