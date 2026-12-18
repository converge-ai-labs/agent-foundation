---
title: Extensão do catálogo de provedores
sidebarTitle: Plugins de provedor
description: Empacote adaptadores de execução de ambientes e drivers de gerenciamento como plugins Python descobertos por pontos de entrada no Harness, Harness UI e Service.
---

Use este guia para montar o catálogo de provedores do Host ou implementar um provedor. Para configurar os runtimes integrados, volte a [Provedores e runtime](providers.md).

## Catálogo e plugins de provedores

Use `ProviderCatalog` para admitir exatamente as definições aceitas pelo seu Host. O mesmo catálogo imutável serve para os domínios de modelos, Web, conectores, memória e ambientes.

Depois de instalar um plugin que publica o ponto de entrada `acme` e o tipo de ambiente `acme_sandbox`, carregue-o junto dos provedores integrados selecionados:

```python
from a13n_harness.providers.catalog import ProviderCatalog
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.providers.plugins import load_provider_plugins

plugins = load_provider_plugins(("acme",))
catalog = ProviderCatalog(
    (
        *select_builtin_environment_providers(("direct_local", "docker")),
        *(item for plugin in plugins for item in plugin.manifest.environment),
    )
)
definition = catalog.require("acme_sandbox")
```

O carregador importa apenas pontos de entrada nomeados. Uma seleção vazia não examina metadados de pacotes instalados. O carregador informa a distribuição, a versão e a origem da importação e rejeita nomes duplicados, malformados, ausentes ou ambíguos. O catálogo também rejeita tipos de provedor duplicados para impedir que um plugin sobreponha um tipo integrado. Reinicie o Host depois de alterar o código de um plugin.

Para publicar seu próprio plugin, adicione este ponto de entrada ao `pyproject.toml` da distribuição:

```toml
[project.entry-points."a13n_harness.providers.plugins"]
acme = "acme_agent_environment:manifest"
```

Em `acme_agent_environment`, exporte um manifesto com `ACME_SANDBOX`, definido anteriormente:

```python
from a13n_harness.providers.plugins import ProviderManifest

manifest = ProviderManifest(api_version=1, environment=(ACME_SANDBOX,))
```

Crie a definição de ambiente nesta ordem:

1. Escolha um `type` estável, um nome visível e, se quiser, um link HTTPS de configuração.
2. Defina modelos separados para configuração da conta, credenciais e receitas de destino.
3. Forneça metadados de execução. Componha uma `EnvironmentManagementDefinition` separada no Service para o gerenciamento.
4. Implemente uma `connector_factory` pura que retorne um `EnvironmentConnector` de destino fixo. Aceite o argumento nomeado `session_recovery`, sempre fornecido, inclusive com valor `None`. Implementações nativas aceitam esse valor sem produzir referências para recuperar sessões.
5. Faça cada `open()` retornar um `EnvironmentExecution` novo, pronto para uso, com `execution_id` e operações próprios.
6. Valide as referências do destino sem alterar o estado que serve de fonte de verdade. Deixe a criação, inicialização, substituição, renovação e destruição com o gerenciamento, fora da abertura, verificação ou fechamento da execução.

Siga o [exemplo executável de plugin de provedor](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins) e o [contrato compartilhado de plugins](../a13n-harness/plugins.md#provider-plugins). Para exemplos completos de gerenciamento integrado, reentrada por estado salvo e destruição, volte a [Exemplos de provedores](examples.md).
