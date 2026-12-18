---
title: Historique des tests de trafic sortant dans le cloud
sidebarTitle: Historique des tests egress
description: Résultats de référence des tests du proxy egress et du sandbox système d’Envd dans plusieurs environnements cloud en septembre 2026.
---

Cette page consigne les résultats d’une campagne de tests antérieure. Avant d’autoriser du travail sur un nouveau déploiement, appliquez les [prérequis et contrôles egress actuels](egress.md#verify-a-sandbox-image).

## Historique de validation des plateformes cloud

Cette campagne historique couvre les contrôles effectués au **22 septembre 2026** avec un même binaire Linux x86_64 sur cinq plateformes cloud. Les tests ont utilisé des identifiants générés ; les identifiants des fournisseurs sont restés hors des Sessions.

**Le tableau précède les changements d’identité native et de sudo introduits le 22 septembre 2026. Les tests n’ont pas été relancés sur cette implémentation.** Pour les nouveaux déploiements, suivez les [prérequis actuels du lanceur root](egress.md). Les anciens lancements sans root, les contrôles de lecture seule de l’arborescence système et les refus d’accès aux sockets nommées décrivent le binaire testé. Pour le comportement actuel, consultez [Fichiers, sockets et durée de vie](egress.md#files-sockets-and-lifetime). La campagne porte sur des tests directs du sandbox Envd dans chaque environnement cloud.

L’historique ne contient ni révision source complète ni empreinte d’image. Il ne suffit donc pas à reproduire le binaire testé. Pour répéter la campagne, consignez ensemble la révision, la somme de contrôle du binaire, l’empreinte de l’image et les caractéristiques de l’environnement d’exécution.

### Résultats cloud pour le binaire testé

| Plateforme ou environnement | Noyau observé           | Identité de lancement d’Envd | Résultat et couverture                                                                                                                                                  |
| --------------------------- | ----------------------- | ---------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| E2B                         | `6.1.158+`              | Compte par défaut, UID 1000  | Le scénario HTTPS complet et le cycle de vie de la Session contrôlée ont réussi.                                                                                        |
| Runloop                     | `6.18.32`               | Compte par défaut, UID 1000  | Le scénario HTTPS complet et le cycle de vie de la Session contrôlée ont réussi.                                                                                        |
| Vercel Sandbox              | `6.18.49`               | Root via `sudo`              | Le scénario HTTPS complet et le cycle de vie de la Session contrôlée ont réussi.                                                                                        |
| Daytona                     | `6.8.0-138-generic`     | Root via `sudo`              | Le scénario des en-têtes GitHub et le cycle de vie de la Session contrôlée ont réussi ; les sites d’écho externes étaient bloqués.                                      |
| Modal gVisor par défaut     | `4.19.0-gvisor` déclaré | Root                         | La Session ordinaire, son état opérationnel, le shell et la lecture-écriture de fichiers ont été vérifiés. La création d’une Session contrôlée a renvoyé `unsupported`. |
| Modal VM Sandbox            | `7.2.6`                 | Root                         | Le parcours Envd ordinaire, le scénario HTTPS complet, le cycle de vie de la Session contrôlée et l’écho TCP/UDP dans la VM ont réussi.                                 |

Le **scénario HTTPS complet** vérifiait la substitution des en-têtes Basic Auth, le masquage exact des secrets dans les réponses d’écho et l’absence de secrets dans les métadonnées de la Session. Le **cycle de vie de la Session contrôlée** vérifiait les mises à jour de politique, la relecture, les restrictions de fichiers et de sockets de ce binaire, la réutilisation des quotas et le nettoyage des descendants détachés par `setsid` après l’arrêt du courtier. Les deux environnements Modal ont aussi exécuté des vérifications de base du shell et des fichiers en Session ordinaire. Les autres plateformes ont exécuté le scénario contrôlé.

L’écho TCP/UDP a réussi avec `--local-network-fixture` dans un conteneur Linux local privilégié et dans une VM Modal. Les services d’écho se trouvaient dans l’environnement externe de test. La campagne ne couvre ni le TCP/UDP vers Internet, ni le TCP/UDP sur E2B, Runloop, Vercel ou Daytona, ni Sprites et les autres plateformes non citées.

### Restrictions réseau de Daytona

En dehors d’Envd, les requêtes directes ont atteint `api.github.com`, mais ont échoué vers `httpbin.org`, `httpbingo.org` et `example.com`. Une liste d’autorisation Envd reste soumise aux destinations autorisées par la plateforme sous-jacente.

Le scénario GitHub a reçu une réponse HTTP 415 pour une valeur `Accept` non prise en charge. En remplaçant la valeur témoin par `application/json`, le test a obtenu HTTP 200, puis a vérifié le masquage de cette valeur dans le `Content-Type` de la réponse. Le contrôle a donc validé la substitution et le masquage des en-têtes ; l’écho Basic Auth et du corps est resté bloqué.

### Choix de l’environnement Modal

L’environnement gVisor par défaut testé a rejeté `session.open` en mode contrôlé avec `unsupported` et `unshare: Operation not permitted`. Un appel distinct à `nft list ruleset` a renvoyé `Protocol not supported`. Le lancement en root n’a pas fourni les mécanismes manquants.

L’environnement VM Sandbox a réussi les tests avec ce réglage du SDK Modal :

```python
sandbox = modal.Sandbox.create(
    app=app,
    image=image,
    experimental_options={"vm_runtime": True},
)
```

Cette option du SDK Modal sélectionne la VM sous-jacente quand vous créez le sandbox directement. Pour une nouvelle image ou un nouveau binaire, appliquez les prérequis actuels et relancez la [vérification de l’image](egress.md#verify-a-sandbox-image).

### Préparation et limites des tests

Les tests ont installé les outils réseau et les certificats d’AC qui manquaient. Vercel utilisait un délai accepté par le compte ; Daytona omettait les réglages de ressources incompatibles avec son instantané par défaut. Le client Python Modal côté hôte utilisait des dépendances pour gérer les proxys et un bundle d’AC explicite. Ces ajustements concernaient le banc de test ; le code des fournisseurs en production est resté inchangé.

Tous les sandboxes temporaires ont été arrêtés. L’absence des instances natives des fournisseurs et l’arrêt des cinq instances Modal, y compris les essais de diagnostic, ont été confirmés. Si vous répétez la campagne, consignez ensemble la date, l’image, l’environnement, le noyau, l’identité de lancement et la couverture des scénarios. Indiquez aussi les changements de comportement encore à retester.
