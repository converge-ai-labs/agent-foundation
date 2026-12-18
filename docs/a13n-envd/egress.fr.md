---
title: Trafic sortant des sessions
description: Limitez les destinations réseau de chaque session Envd à une liste de domaines autorisés et renouvelez les identifiants HTTPS injectés par le proxy egress local, sans exposer les secrets.
---

Le contrôle du trafic sortant permet à une session Linux de joindre les hôtes distants autorisés. Les commandes ne reçoivent que des valeurs sentinelles opaques. Le proxy egress d’Envd, qui s’exécute hors du worker, vérifie les destinations, remplace les sentinelles par les secrets réels dans les en-têtes des requêtes HTTPS autorisées sur le port `443`, puis masque les valeurs exactes des secrets dans les réponses.

Activez le contrôle du trafic sortant du daemon (`A13N_ENVD_EGRESS_MODE=controlled`, `--egress-mode controlled` ou configuration JSON) dans un environnement Linux 6.1.2 ou ultérieur. Il vous faut les privilèges root pour gérer les espaces de noms, ainsi que `seccomp`, `pidfds`, `/usr/bin/unshare`, `/usr/sbin/ip`, `/usr/sbin/nft` et `/usr/bin/ldd` (préinstallés dans l’[image de sandbox](sandbox.md)) :

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "egress": {"mode": "controlled"}
}
```

## Ouvrir une session à trafic contrôlé et injecter des identifiants

Indiquez `egress_mode: "controlled"` et une politique `egress` explicite dans `session.open` :

```json
{
  "expected_device_id": "device-example",
  "expected_generation": 123,
  "required_methods": [],
  "configuration": {
    "working_directory": "/workspace",
    "egress_mode": "controlled",
    "egress": {
      "destinations": {"mode": "allowlist", "hosts": ["api.github.com"]},
      "secrets": [
        {
          "env": "GH_TOKEN",
          "value": "<real token supplied by the trusted caller>",
          "inject_hosts": ["api.github.com"]
        }
      ]
    }
  }
}
```

Les commandes reçoivent une valeur sentinelle dans `$GH_TOKEN` (`{"env": "GH_TOKEN", "sentinel": "a13n_...", "inject_hosts": ["api.github.com"]}`). Le noyau achemine tout le trafic vers le proxy egress sans dépendre des variables `HTTP_PROXY` :

```bash
curl https://api.github.com/user -H "Authorization: Bearer $GH_TOKEN"
# Avec sudo, conservez au besoin les variables du bundle de certificats CA de la session :
sudo --preserve-env=SSL_CERT_FILE,CURL_CA_BUNDLE curl https://api.github.com/
```

```mermaid
flowchart TB
    Caller["Appelant de confiance"] -->|"session.open avec les valeurs des secrets"| Envd["Envd"]
    subgraph Session["Session à trafic contrôlé"]
        Command["Commande : GH_TOKEN contient la sentinelle"]
    end
    Envd --> Command
    Command -->|"Trafic acheminé par le noyau"| Broker["Proxy egress Envd"]
    Broker -->|"Hôte autorisé : secret réel dans l’en-tête HTTPS"| Upstream["api.github.com"]
    Broker -->|"Adresse absente de la liste ou non publique"| Refused["Refus"]
```

Envd configure `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, `CURL_CA_BUNDLE` et `NODE_EXTRA_CA_CERTS` pour qu’elles pointent vers un bundle contenant les certificats CA du système et de la session. Le proxy prend en charge HTTP/1.1 sur les connexions HTTPS interceptées (port `443`). Sur le port `80`, il refuse les en-têtes contenant une sentinelle et n’injecte aucun secret.

## Règles de destination et rotation à chaud

| Politique `destinations`                             | Comportement du trafic sortant                                                                                                                                                                                   |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `{"mode": "public"}`                                 | Autorise les noms d’hôte DNS publics (`inject_hosts` continue de limiter les destinations où les secrets sont injectés)                                                                                          |
| `{"mode": "allowlist", "hosts": []}`                 | Bloque tout accès au réseau externe                                                                                                                                                                              |
| `{"mode": "allowlist", "hosts": ["api.github.com"]}` | Autorise uniquement les noms d’hôte DNS exacts ou les adresses IP publiques figurant dans la liste. Les jokers sont exclus et les adresses privées, de bouclage ou des services de métadonnées restent bloquées. |

Utilisez `egress.update` pour renouveler les secrets ou modifier la liste des hôtes autorisés de façon atomique, sans redémarrer la session. Lors d’une rotation, la valeur sentinelle reste la même : les processus en cours utilisent le nouvel identifiant dès leur prochaine requête HTTPS.

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "eip_session": "session-example",
  "method": "egress.update",
  "params": {
    "expected_revision": 1,
    "destinations": {"mode": "allowlist", "hosts": ["api.github.com", "example.com"]},
    "set_secrets": [
      {"env": "GH_TOKEN", "value": "<replacement token>", "inject_hosts": ["api.github.com"]}
    ],
    "remove_secrets": []
  }
}
```

## Fichiers, sockets et durée de vie

Les commandes et les opérations sur les fichiers s’exécutent dans un même worker dédié. Avant de le cloner, Envd masque la configuration du daemon, les identifiants de transport et l’état du proxy egress. Les deux modes, `sandbox.mode: disabled` (avec `sudo` natif) et `sandbox.mode: restricted`, empêchent de sortir des espaces de noms ou de contourner l’isolation des montages. Ils bloquent aussi les sockets de paquets bruts, les capacités d’administration réseau et les contournements via `io_uring`. Utilisez le contrôle du trafic sortant dans des sandboxes jetables, sans daemon tiers privilégié ni socket de Docker ou de proxy monté. La fermeture ou l’expiration de la session coupe le réseau du worker et efface les secrets conservés en mémoire.

## Vérifier une image de sandbox

Validez vos images de sandbox Linux personnalisées dans un conteneur jetable avec les suites de tests d’intégration EIP du dépôt. Pour consulter les résultats des tests effectués chez différents fournisseurs, voir l’[historique des validations dans le cloud](egress-validation.md) :

```bash
python3 crates/a13n-envd/tests/egress_linux.py /path/to/a13n-envd
python3 crates/a13n-envd/tests/execution_linux.py /path/to/a13n-envd --controlled
```
