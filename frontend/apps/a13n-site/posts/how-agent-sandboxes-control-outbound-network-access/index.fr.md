---
title: Comment les sandboxes d’agents contrôlent le trafic sortant
description: Suivez un envoi de fichier en HTTPS via envd pour voir comment un espace de noms réseau Linux, le DNS de session et un proxy en Rust font respecter la liste des domaines autorisés d’un sandbox.
date: '2026-11-27'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Dans l’[article précédent](/blog/fr/how-an-execution-environment-runs-a-command/), envd a lancé `python analyze.py` dans un environnement d’exécution. Python a lu les données de vente, additionné les montants par mois et enregistré le graphique dans `/workspace/chart.png`. Toutes ces opérations pouvaient se faire hors ligne.

L’utilisateur demande maintenant à l’agent d’envoyer le graphique au service de reporting de l’entreprise. Supposons que son nom d’hôte public soit `reports.example.com`. Lorsque Python tente de s’y connecter en HTTPS, qui décide si la connexion est autorisée ?

## Pourquoi restreindre le trafic sortant d’un sandbox ?

Le graphique contient un total par mois. Le script qui l’a produit peut lire chaque vente. Une erreur dans le code d’envoi ou une bibliothèque tierce qui contacte un autre service pourrait transmettre des données confidentielles à une destination que l’utilisateur n’a jamais autorisée.

Avant de lancer Python, Harness peut vérifier si l’agent a le droit d’exécuter la commande. Une fois lancé, le processus établit ses propres connexions réseau. La ligne de commande `python analyze.py` nous renseigne peu sur les services que le script contactera. Une **politique de trafic sortant** permet à l’application de définir les destinations que les processus de l’environnement peuvent joindre.

Pour cette tâche, l’application peut autoriser l’accès au seul service de reporting. L’envoi ne peut alors se faire que vers ce service. Le script doit toujours choisir le bon fichier.

## Quelles politiques de trafic sortant envd prend-il en charge ?

Si vous cherchez où exécuter un sandbox, commencez par les [environnements d’exécution](/docs/environments/). La [documentation d’Envd](/docs/a13n-envd/) explique comment le runtime se connecte au sandbox qui applique la politique réseau.

Lorsqu’elle ouvre une session d’exécution, l’application choisit un mode réseau dans les limites du déploiement. Ce choix s’applique aux scripts et à leurs processus enfants pendant toute la session.

| Mode         | Accès réseau                                                    | Quand l’utiliser                                                                                |
| ------------ | --------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `deny`       | La session n’a aucune route vers les destinations externes.     | Générer le graphique en local.                                                                  |
| `controlled` | envd vérifie les destinations selon la politique de la session. | Envoyer le graphique à un service autorisé.                                                     |
| `inherit`    | La session hérite de l’accès réseau de son environnement.       | Conserver les restrictions du déploiement, par exemple les règles `allow_out` d’un sandbox E2B. |

En mode `controlled`, vous pouvez définir les destinations de deux façons. Supposons que le service de reporting et le site de documentation disposent tous deux de noms d’hôte publics :

- **`public`** autorise le script à joindre par leur nom les deux sites et d’autres services publics, sans avoir à les répertorier à l’avance. Toutes les adresses renvoyées pour un nom d’hôte doivent être publiques.
- **`allowlist`** n’autorise que les destinations de la liste. Si elle ne contient que `reports.example.com`, l’envoi du graphique est autorisé et la connexion au site de documentation est refusée. Les noms d’hôte doivent correspondre exactement, sans caractères génériques, et la même vérification des adresses publiques s’applique.

Un script qui se connecte directement à une adresse IP numérique a besoin d’une entrée explicite pour cette IP publique dans la liste d’autorisation. Pour l’envoi du graphique, le nom d’hôte du service de reporting suffit.

## Comment envd contrôle-t-il les connexions d’un processus dans le sandbox ?

Le script utilise une bibliothèque HTTP pour Python. Le code d’envoi ne fait aucun appel à envd. Comment la politique s’applique-t-elle ?

Sur les déploiements Linux qui prennent en charge le contrôle du trafic sortant, envd exécute les processus de la session dans un **espace de noms réseau** privé. Pour cet envoi en HTTPS, des règles **nftables** dans cet espace de noms redirigent la connexion TCP sortante vers un point d’écoute local. Le broker d’envd, un proxy en Rust sur la même machine, accepte la connexion et peut ouvrir une connexion en amont vers une destination autorisée.

![Python et nftables s’exécutent dans l’espace de noms réseau de la session. Le broker d’envd s’exécute sur le même hôte que le sandbox et se connecte au service de reporting externe.](connection-path.svg "Figure 1. Un envoi en HTTPS franchit la frontière réseau de la session pour atteindre le broker.")

Les mêmes règles s’appliquent si le script change de bibliothèque HTTP ou lance un processus enfant pour effectuer l’envoi. Le proxy accepte toutefois une connexion TCP qui vise une adresse IP, alors que la liste d’autorisation indique un domaine. Comment le proxy retrouve-t-il le nom demandé par le script ?

## Pourquoi exécuter un serveur DNS pour la session ?

La personne qui configure l’envoi connaît le service de reporting sous le nom `reports.example.com`. Ce nom peut rester le même si le service change d’adresse IP. À l’inverse, deux sites peuvent partager une adresse IP publique : l’adresse seule ne suffit donc pas au proxy pour déterminer quel site l’utilisateur a autorisé.

envd fournit son propre service DNS aux sessions dont le trafic sortant est contrôlé. Lorsque Python cherche à résoudre le nom d’hôte du service de reporting, le DNS de session vérifie d’abord si le nom est autorisé. Si c’est le cas, le DNS attribue une adresse **interne à la session**, mémorise le nom d’hôte associé et renvoie l’adresse à Python. Si le nom ne figure pas dans la liste d’autorisation, la résolution est refusée à ce stade.

![Le service DNS vérifie reports.example.com et lui attribue une adresse interne à la session.](session-dns.svg "Figure 2. Le DNS de session conserve le lien entre le nom d’hôte et l’adresse qu’il fournit à Python.")

Python se connecte ensuite à l’adresse reçue. Le broker peut retrouver le nom d’hôte demandé grâce à cette correspondance. Lorsqu’il est prêt à ouvrir la connexion en amont, il résout l’adresse publique réelle du service de reporting.

## Comment le proxy en Rust fait-il respecter la liste des domaines autorisés ?

Suivez l’envoi à travers trois vérifications :

1. **Quelle était la destination initiale de la connexion TCP ?** Lorsque le broker accepte la connexion redirigée, il lit l’adresse IP et le port de destination d’origine grâce à l’option de socket Linux `SO_ORIGINAL_DST`. Pour cet envoi, le port est 443. Le broker utilise l’adresse IP pour retrouver `reports.example.com` dans la table de correspondance du DNS de session, puis vérifie le nom d’hôte dans la liste d’autorisation en vigueur.
2. **La requête HTTP indique-t-elle le même site ?** Après la négociation TLS avec le script, le broker lit l’en-tête HTTP `Host`. Il compare cet en-tête au nom retrouvé à partir de l’adresse IP de destination d’origine. Ici, `Host: reports.example.com` et `Host: reports.example.com:443` correspondent tous deux à ce nom. Une requête qui indique un autre site est rejetée.
3. **Vers quelles adresses le nom d’hôte pointe-t-il maintenant ?** Le broker résout lui-même le nom d’hôte. Si une réponse contient une adresse non publique, il refuse la connexion. Sinon, il se connecte à une adresse validée, vérifie le certificat TLS du service de reporting et transmet le fichier.

![Le broker compare le nom d’hôte retrouvé à partir de la destination TCP à l’en-tête HTTP Host avant d’ouvrir une connexion en amont.](broker-checks.svg "Figure 3. La table de correspondance du DNS de session et la requête HTTP fournissent deux sources indépendantes pour le nom d’hôte.")

## L’application peut-elle révoquer l’accès pendant un envoi ?

Supposons que l’utilisateur annule le partage alors que l’envoi est en cours. L’application peut retirer le nom d’hôte du service de reporting de la liste d’autorisation de la session. envd refusera les nouvelles connexions à cette destination et fermera les connexions existantes concernées par le changement. Python peut continuer à travailler sur le rapport en local. Les octets déjà reçus par le service de reporting y restent.

L’autorisation s’adapte à la tâche : le graphique peut être généré hors ligne, l’application peut autoriser l’accès à un seul site pour l’envoi, puis révoquer cet accès à la fin du partage.
