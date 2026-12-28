---
title: Agent Skills bei Bedarf laden
description: a13n hält mit Triggern in SKILL.md einen Tool-Aufruf zur Prüfung an. In Workflowtests mit einem Katalog von 1.000 Skills sank die Gesamtzahl der Token durch Inline-Bereitstellung um 88–90 %.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Der Skill-Katalog eines Agenten sollte wachsen können, ohne dass sein Prompt mitwächst. a13n bindet Skills an einen Run, stellt für die Modellanweisungen einen separaten Katalog zusammen und liefert die passenden Anleitungen genau dann, wenn sie gebraucht werden. Passt ein Aufruf zu einem noch ungelesenen Skill, hält a13n ihn vor der Weiterleitung an. Zu diesem Zeitpunkt kann das Modell die Argumente noch ändern.

## Den Katalog einbinden und nur eine Auswahl anzeigen

Ein persönlicher Agent kennt womöglich Hunderte von Abläufen für die Apps und Projekte, mit denen er arbeitet. Bei einem Agenten im Unternehmen können es über Teams, Umgebungen und Anbieter hinweg Tausende sein. Stehen Name und Beschreibung jedes Skills in den Anweisungen, wächst der Prompt mit jedem neuen Skill auch für völlig andere Anfragen. Caching kann die Kosten für diese wiederholte Eingabe senken. Platz im Modellkontext belegt sie trotzdem.

`RunBindings.skill_selection` legt fest, welcher Katalog eingebunden wird. `SkillCatalogExposure` steuert, was in den Systemanweisungen erscheint: `all` zeigt den Katalog, `none` blendet ihn aus, `untriggered` zeigt nur Skills ohne wirksame Trigger und `selected` eine explizite Auswahl. Standardmäßig gilt die Angabe in der jeweiligen `SKILL.md`. Mit `expose-in-instructions: false` blendest du also einen einzelnen Eintrag aus. Dieser belegt vorab keine Tokens für den Katalog. Der übliche Lesezugriff und die zugehörigen Berechtigungen bleiben bestehen.

## Den Vorgang vor der Ausführung prüfen

Im Frontmatter der `SKILL.md` kann ein Skill bis zu 128 Trigger-Regeln definieren. Es genügt, wenn eine davon zutrifft. In der Agentenkonfiguration kannst du `trigger_override` auf `inherit`, `none`, `replace` oder `append` setzen. Auch nach diesen Anpassungen gilt das Limit von 128 Regeln. Service kann die geltende Skill-Richtlinie für einen Run ersetzen. Über vier Trigger-Typen lassen sich Anleitungen mit den Schnittstellen verknüpfen, die der Agent bereits verwendet:

- `shell` prüft den exakten Dateinamen des ausführbaren Programms ohne Pfad und bis zu vier wörtlich vorgegebene Tokens am Anfang der Unterbefehlsfolge. Wrapper wie `sh`, `bash`, `sudo`, `npx` und `uv` sind als auslösende Programme unzulässig.
- `path` gleicht eine Dateioperation auf dem ermittelten Mount mit einem konkreten Pfad oder einem verankerten Glob-Muster ab.
- `tool` prüft auf eine kanonische Tool-ID oder ein explizites Namespace-Präfix wie `mcp/linear/*`.
- `tool_group` erfasst eine ganze benannte Gruppe aus Tool Search, einschließlich der Aufrufe, die der Proxy weiterleitet.

Nach der nativen Argumentvalidierung prüft Harness die passenden Skills. Erst danach folgen die Richtlinienprüfung, die Freigabe durch einen Menschen oder die Tool-Ausführung. Ein explizites Verbot hat Vorrang. In diesem Fall gibt die Skill-Prüfung keine Informationen über Skills preis. Bei einem Treffer für einen ungelesenen Skill meldet das Tool-Ergebnis `code: skill_review_required` und `executed: false`, ohne einen Wiederholungsversuch für das Tool zu verbrauchen. Die Meldung weist darauf hin, dass der Aufruf nicht unbedingt falsch ist. Das Modell kann die Anleitung lesen und den Aufruf unverändert wiederholen, ändern oder verwerfen.

`reject` gibt die Pfade der zu lesenden `SKILL.md`-Dateien zurück. `reject_and_inline` kann das vollständige Dokument direkt im Checkpoint liefern, wenn genau ein Skill passt und der Text sowohl ins Ergebnis- als auch ins Bytebudget passt (standardmäßig 8 KiB, maximal 20.000 Byte). In beiden Modi entscheidet weiterhin die bestehende Autorisierung, was ausgeführt werden darf. Die Skill-Prüfung gibt dem Modell Gelegenheit, den Vorgang zu korrigieren. Sie erteilt keine Berechtigungen und prüft keine fachlichen Eingabewerte.

Das lohnt sich, wenn eine zusätzliche Modellrunde wenig kostet im Vergleich zu einem falschen Aufruf. Auch eine gültige Anfrage zur Mediengenerierung kann einen kostenpflichtigen Renderauftrag mit dem falschen Preset oder den falschen Abmessungen auslösen. Release-CLIs akzeptieren womöglich das falsche Rollout-Profil. Spezialisierte oder kommerzielle Tools setzen mitunter teamspezifische Konventionen voraus. Datei-Trigger können dem Agenten Design- oder Produktregeln zeigen, bevor er die betroffenen Dateien bearbeitet.

![Eingebundene Skills dienen getrennt zur Auswahl der Anweisungen und zum Abgleich der Trigger. Bei ungelesenen Treffern pausiert der Aufruf nach der Argumentvalidierung, aber vor Richtlinienprüfung, Freigabe und Ausführung.](preflight-gate.svg "Abbildung 1. Beide Modi halten den Aufruf an. Für die nächste Entscheidung kann das Modell das Runbook aus einer Datei lesen oder direkt aus dem Inline-Checkpoint übernehmen.")

Dieser Frontmatter-Eintrag in `SKILL.md` erfasst `make site-build` und hält den Skill aus den anfänglichen Anweisungen heraus.

```yaml title=".agents/skills/site-build/SKILL.md"
---
name: site-build
description: Validate the public site build.
expose-in-instructions: false
triggers:
  - shell: [make, site-build]
---
```

Eine ausdrückliche Ablehnung hat Vorrang. Passt ein ansonsten zulässiger Aufruf zu einem ungelesenen Skill, gibt `reject` den Lesepfad zurück; `reject_and_inline` kann die Anleitung direkt in derselben Antwort liefern. Bei einem erneuten Aufruf nach dem Lesen entscheiden weiterhin die üblichen Richtlinien und Freigaben über die Ausführung.

[MCP, Agent Skills und ACP (Englisch)](/blog/mcp-vs-skills-vs-acp/) zeigt, an welcher Stelle diese Prüfung in einem Pull-Request-Review mit reinem Lesezugriff greift.

## Prüfen, was das Modell noch sieht

Harness ermittelt anhand der exakten, fertig aufbereiteten Anfrage an das primäre Modell, welche Teile der Anleitung es bereits einsehen konnte. Jeder `_SkillPage`-Beleg nennt die Quelle und die Dokumentversion, hält den zurückgegebenen Zeilenbereich und `eof` fest und enthält den SHA-256-Hash des Textes. Der Text muss mit genau diesem Hash noch im Tool-Ergebnis stehen. Ein Dokument gilt als gelesen, wenn die verifizierten Bereiche derselben Version lückenlos von Offset `0` bis zum Dateiende reichen.

Entfernt oder ersetzt die Kontextverdichtung oder ein Verlaufsfilter diesen Text, kann der nächste passende Aufruf erneut pausieren. Inline-Checkpoints setzen `COLD_START_RETENTION_METADATA_KEY` auf `"preserve"`, damit der Filter beim Kaltstart sie beibehalten kann. Für parallel angeforderte Tool-Aufrufe zählt, was das Modell in der Anfrage sehen konnte, aus der die Aufrufe hervorgingen. Liest es einen Skill parallel zu einem Aufruf mit Nebenwirkungen, muss dieser Aufruf den Checkpoint trotzdem durchlaufen.

Für direkte Aufrufe, weitergeleitete Aufrufziele und CodeAct gilt dieselbe Prüfung. Wird ein zurückgestellter Aufruf mit unveränderten Argumenten freigegeben, bleibt die Vorabprüfung gültig. Bei geänderten Argumenten kann ein anderer Skill greifen und eine erneute Prüfung nötig machen. Ein Schutzmechanismus pro Run verhindert, dass derselbe Skill Aufrufe immer wieder anhält. Standardmäßig greift er nach vier Blockierungen. Die üblichen Berechtigungs- und Ausführungsprüfungen gelten weiterhin.

## Trigger-Abgleich und Start getrennt skalieren

Das Standardlimit von Harness liegt bei 2.048 Skills, die Obergrenze bei 10.000. In Service gelten über `A13N_CONTROL__MAX_AGENT_SKILLS` dieselben Werte für die gemeinsame Auswahl aus Workspace-Skills und integrierten Skills. Service kann den Katalog aus Manifesten festgelegter Revisionen aufbauen und die Pakete beim Öffnen der Umgebung synchronisieren. Bei der Synchronisierung nach einem Kaltstart umfasst jeder Batch höchstens acht ZIP-Archive.

Harness erstellt einen unveränderlichen invertierten Index für exakte IDs, Namespace-Präfixe, Tool-Search-Gruppen und ausführbare Shell-Programme. Der Pfadabgleich durchläuft weiterhin die Dateiregeln. Die Glob-Muster werden vorab den Mounts zugeordnet und kompiliert. Im [Benchmark zum Trigger-Abgleich aus PR #2243](https://github.com/converge-ai-labs/agent-foundation/pull/2243) dauerte der Indexaufbau bei 1.000, 2.000 und 5.000 Skills jeweils 88,6, 155,6 und 374,9 ms (Intel Core i5-12450H, Python 3.13.7). Abfragen nach exakter ID, Präfix oder Gruppe blieben bei etwa 2,5–2,9 µs und waren bei 5.000 Skills bis zu rund 3.810-mal so schnell wie die lineare Suche. Der Shell-Abgleich dauerte 10,4–11,8 µs (bei 5.000 Skills etwa 857-mal so schnell), der Dateiabgleich 0,5–2,4 ms (etwa 191-mal so schnell).

Ist der Katalog vollständig ausgeblendet und stammt er aus der Ausführungsumgebung, kannst du mit `preparation="background"` die Skills parallel zur Inferenz ermitteln und indexieren lassen. Die erste Entscheidung über einen Tool-Aufruf wartet auf den Abschluss der Vorbereitung. Ein reiner Text-Run kann dagegen enden und die ungenutzte Vorbereitung abbrechen. Bei 5.000 Manifesteinträgen, einer künstlichen Scan-Verzögerung von 100 ms und einem Modell-Stub sank die Zeit bis zum Start der ersten Modellanfrage im Median von 2.090,9 ms bei sofortiger Vorbereitung auf 11,4 ms im Hintergrundmodus.

![Abgleichzeiten für die lineare Suche und einen unveränderlichen Index bei 1.000, 2.000 und 5.000 Skills auf logarithmischer Skala sowie Startzeiten bei sofortiger Vorbereitung und im Hintergrundmodus.](trigger-scaling.svg "Abbildung 2. Dank Index entfällt die Suche im gesamten Katalog bei Abfragen nach kanonischer Tool-ID, Gruppe oder ausführbarem Programm. Kompilierte Glob-Muster beschleunigen den Durchlauf der Dateiregeln.")

## Wie sich die Modelle bei 1.000 Skills verhielten

Wir haben GPT-6.2 Sol und GPT-6 Luna mit Workflows aus dem Betrieb getestet, die Medienrendering, stufenweise Releases, Exporte zum Datenabgleich sowie Aufrufe von Compliance- und Ticketsystemen kombinierten. Die Modelle liefen live. Für die Tools nutzten wir instrumentierte Test-Backends, um vorgeschlagene Aufrufe von ausgeführten Vorgängen und tatsächlich festgeschriebenen ungültigen Änderungen unterscheiden zu können. Bei 125, 255 und 1.000 Skills sank die Eingabe für die erste Anfrage durch das Ausblenden des Katalogs von 9.400 auf 2.700 (−71 %), von 16.900 auf 2.700 (−84 %) bzw. von 75.700 auf 2.800 Tokens (−96,3 %). Mit der Kataloggröße variierte auch der Aufbau der Workflows.

Bei 1.000 Skills lieferte der vollständig sichtbare Katalog als Referenz gute Ergebnisse: Beide Modelle bestanden jeweils 4/4 Runs und lieferten 18/18 geforderte Ergebnisse. Sol kam pro Run im Schnitt auf 606.700 Tokens insgesamt, 80.100 Eingabetokens ohne Cache-Lesezugriffe, 7,8 Modellanfragen und 42,5 s Laufzeit. Bei Luna waren es 1.129.000 Tokens insgesamt, 81.700 Eingabetokens ohne Cache-Lesezugriffe, 14,5 Anfragen und 87,4 s. Durch die fast doppelt so hohe Zahl an Anfragen zog sich dasselbe große Präfix bei Luna durch mehr Modellrunden. Insgesamt verbrauchte Luna 1,86-mal so viele Tokens wie Sol, wobei der Großteil der Eingabe bei sichtbarem Katalog aus dem Cache kam.

Mit dem Ausblenden des Katalogs ohne vorgeschaltete Prüfung entfiel ein funktionierender Weg, Skills zu finden. Luna las 0/18 der jeweils relevanten Skills, bestand 0/4 Runs, lieferte 0/18 Ergebnisse und löste im Test-Backend zwei kostenpflichtige Renderaufträge aus, die gegen die Richtlinien verstießen. Sol fand die Skills über die Suche im Workspace und bestand 4/4 Runs, löste aber ebenfalls zwei regelwidrige Renderaufträge aus und benötigte im Schnitt 121.600 Tokens insgesamt und 84,1 s. Die korrekten Endergebnisse machten diese früheren Aufträge nicht rückgängig.

Mit `reject_and_inline` bestanden beide Modelle 4/4 Runs und lieferten 18/18 Ergebnisse, ohne dass ungültige Nebenwirkungen tatsächlich eintraten. Der mittlere Gesamtverbrauch sank bei Sol von 606.700 auf 63.200 Tokens (−89,6 %) und bei Luna von 1.129.000 auf 140.600 (−87,6 %). Ohne Cache-Lesezugriffe ging die Zahl der Eingabetokens um 82,4 % bzw. 61,4 % zurück. Lunas mittlere Laufzeit sank von 87,4 s auf 74,6 s. Sol verbrauchte weniger Tokens, brauchte aber 55,7 s statt 42,5 s bei sichtbarem Katalog. Verbrauch und Laufzeiten haben wir unter den im Test beobachteten Cache- und Transportbedingungen gemessen.

![Gesamtverbrauch an Tokens und gelieferte Ergebnisse beider Modelle für vier Richtlinien bei 1.000 Skills sowie Tokenzahlen der ersten Anfrage für alle drei Kataloggrößen.](model-comparison.svg "Abbildung 3. Mit Inline-Übermittlung lieferten beide Modelle genauso viele Ergebnisse wie mit sichtbarem Katalog. Die für Luna sparsamste Konfiguration – ausgeblendeter Katalog ohne Vorabprüfung – lieferte kein einziges Ergebnis.")

Die Traces zeigen, wo die Vorabprüfung half. Bei 1.000 Skills hielt sie einen Renderaufruf mit geratenen Angaben vor der Weiterleitung an. Der korrigierte Aufruf verwendete die freigegebenen Parameter. Bei 255 Skills gaben alle acht Ticketanfragen mit falscher Warteschlange und falschem Schlüssel `executed: false` zurück und waren beim zweiten Versuch erfolgreich. Welche Aufrufe diesen Checkpoint durchlaufen, hängt von der Reichweite des Triggers ab: `shell: [media-gen]` erfasst auch erfundene Unterbefehle wie `generate`, die `shell: [media-gen, render]` übersieht.

Auch `reject`, das nur Verweise liefert, war nützlich: Sol bestand 4/4 Runs mit 87.700 Tokens, Luna 3/4 mit 16/18 Ergebnissen und 109.500 Tokens. Bei Luna fehlten Ergebnisse wegen eines Aggregationsfehlers, der nach dem Lesen des Export-Runbooks auftrat. Mit Inline-Übermittlung nutzte Sol alle fünf Release-Runbooks in den betreffenden Workflows ohne zusätzliche `view`-Aufrufe und verbrauchte über alle Tests mit 1.000 Skills hinweg pro Run insgesamt 28 % weniger Tokens als mit `reject`. Luna öffnete die direkt übermittelten Dokumente erneut und verbrauchte dadurch mehr Tokens als mit `reject`. Dafür schloss Luna einen weiteren Run erfolgreich ab und sparte gegenüber dem sichtbaren Katalog immer noch 87,6 % der Tokens ein.

Was das Modell von Anfang an entdecken kann, hängt davon ab, was du im Prompt zeigst. Wo es anhalten und die Anleitung lesen muss, legst du mit den Triggern fest. Gib dem Modell eine knappe Übersicht, wo es selbst ein Tool finden muss, verknüpfe konkrete Anleitungen mit den passenden Vorgängen und überlasse die Validierung dem nachgelagerten Tool.

Die Vorabprüfung wurde mit [PR #2233](https://github.com/converge-ai-labs/agent-foundation/pull/2233) eingeführt. Hinweise zur Konfiguration findest du in den Skill-Leitfäden für [Harness](/docs/a13n-harness/skills/) und [Service](/docs/a13n-service/skills/).
