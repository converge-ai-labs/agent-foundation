---
title: Service-API-Referenz
sidebarTitle: API-Referenz
description: Interaktive OpenAPI-3.1-Referenz mit allen HTTP-Endpunkten von Service, Anfragedaten, Antwortschemas und Webhook-Payloads.
---

Nutze diese Referenz, wenn du bereits weißt, welche Service-Ressource du abrufen oder ändern willst. Die Navigation gruppiert die Operationen nach API-Bereich. Auf jeder Seite findest du Parameter, Anfragedaten, Antworten und Beispielanfragen. Für deine erste Integration folgst du am besten der Anleitung [Eine Anwendung anbinden](../connect-application.md). Einzelne Felder kannst du anschließend hier nachschlagen.

1. Suche die Operation für deine Ressource und Aufgabe. Prüfe HTTP-Methode, Pfad, Pflichtparameter und Request-Body.
2. Beachte die [HTTP-Konventionen](../http.md) für Authentifizierung, Vorbedingungen bei Änderungen, Idempotenz, Paginierung und Fehler. Verwende Zugangsdaten mit Zugriff auf den Ziel-Workspace oder die Zielressource.
3. Passe das Beispiel an die URL deiner Instanz und deine Ressourcen-IDs an. Generierte Beispiele verwenden die URL des lokalen Schnellstarts: `http://127.0.0.1:8080`.
4. Lies das Antwortschema zusammen mit der passenden Anleitung. Unter [Agenten und Runs](../agents-and-runs.md) erfährst du zum Beispiel, wie du einen gestarteten Run verfolgst und mit wartenden oder wiederhergestellten Runs umgehst.

Wenn du einen Client generieren oder die API in ein anderes Tool importieren willst, verwende das OpenAPI-Dokument der Instanz, die du aufrufst. Ein Service-Prozess, der die API bereitstellt, veröffentlicht es unter `/api/v1/openapi.json`. Die herunterladbare [vollständige OpenAPI-JSON-Datei](/reference/service-openapi.json) und die Seiten zu den Operationen basieren auf dem mit dieser Dokumentation veröffentlichten Repository-Export. Die öffentliche Website folgt dem Branch `main`.
