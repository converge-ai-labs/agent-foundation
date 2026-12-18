---
title: Referência de publicação de Skills
description: Compare a montagem compartilhada de Skills no host e a sincronização isolada no ambiente para publicar Skills do workspace nas execuções de agentes do Service.
---

Consulte esta referência depois de [importar e testar uma Skill do workspace](skills.md#add-a-skill). Use a publicação compartilhada para manter os caminhos convencionais. Use a publicação isolada quando agentes em execução simultânea precisarem de versões diferentes do mesmo pacote. Esses modos se aplicam às Skills importadas do workspace. As Skills integradas do host são montadas em `/platform-skills` com acesso somente leitura.

## Sincronização no ambiente de execução

Escolha o modo de publicação no JSON avançado do agente. O modo determina onde os arquivos das Skills ficam no ambiente principal:

| Necessidade                                                               | Modo              |
| ------------------------------------------------------------------------- | ----------------- |
| Usar os caminhos compartilhados convencionais das Skills                  | `shared` (padrão) |
| Executar simultaneamente versões diferentes de uma Skill com o mesmo nome | `isolated`        |

Para selecionar Skills importadas do workspace ou solicitar a limpeza do diretório compartilhado, configure um ambiente principal. Cada subagente usa sua própria política.

### Diretórios compartilhados

Este trecho de configuração seleciona uma Skill e explicita os valores padrão. Substitua `sk_...` pelo ID da Skill importada:

```json
{
  "skills": [{"skill_id": "sk_..."}],
  "skill_sync": {"mode": "shared", "overwrite": true, "cleanup": false}
}
```

Ao abrir a conexão com o ambiente principal, o Service publica cada pacote selecionado em `/workspace/.agents/skills/<name>`. Com `overwrite: true`, ele substitui o diretório inteiro e remove os arquivos obsoletos. Defina `overwrite: false` para verificar os diretórios em lote e manter os que já existem sem baixar os respectivos arquivos de pacote, mesmo que o conteúdo seja diferente das revisões selecionadas.

Mantenha `cleanup: false` quando agentes independentes compartilharem o ambiente. Ao ativar a limpeza, o Service remove do diretório raiz compartilhado as entradas que não estiverem na seleção. Uma seleção vazia remove todas as entradas, inclusive Skills em uso por outro agente. O modo compartilhado dispensa o cache de pacotes.

Para cada nome, prevalece a publicação mais recente. Uma execução que esteja lendo a Skill pode, portanto, acessar a versão publicada por outra execução. Como cada diretório de Skill é publicado separadamente, leituras sucessivas também podem encontrar versões diferentes. Use o modo isolado quando cada agente precisar continuar lendo o pacote que selecionou.

### Pacotes isolados

Use este trecho para manter versões diferentes em paralelo:

```json
{"skill_sync": {"mode": "isolated", "cache_count": 128}}
```

O catálogo aponta para `/workspace/.agents/skill-cache/<package-digest>/<name>`. Pacotes idênticos reutilizam o mesmo diretório; versões diferentes ficam em caminhos distintos. `cache_count` é um limite flexível para o número de pacotes. Cada agente remove pacotes ociosos até atingir um limite que comporte pelo menos a seleção atual. Os pacotes em uso continuam protegidos, portanto o cache pode ultrapassar o limite. Defina `0` para desativar essa remoção.

A limpeza do diretório compartilhado não afeta esse cache. O Service mantém os pacotes isolados já publicados, mas operações autorizadas de arquivos e shell podem modificá-los. O modo isolado separa as versões; os arquivos continuam graváveis.

### Substitua o modo em uma execução

Para usar o modo isolado em uma única mensagem, inclua este trecho no envio:

```json
{"options": {"overrides": {"skill_sync": {"mode": "isolated"}}}}
```

A substituição se aplica ao bloco inteiro. Os campos omitidos assumem os valores padrão do modo escolhido. `overwrite` e `cleanup` se aplicam ao modo compartilhado; `cache_count` se aplica ao isolado. Os subagentes mantêm as próprias políticas.

### Publicação e limpeza

O Service prepara o pacote completo antes de publicar o diretório. Em sistemas de arquivos compatíveis no Linux e no macOS, a substituição atômica preserva o diretório anterior se a publicação falhar. No Windows, o Service remove o diretório existente e renomeia o novo. O diretório pode ficar indisponível entre essas etapas e, em caso de falha, o destino pode ficar ausente ou parcialmente removido. Se outro sistema de arquivos não permitir a substituição atômica, a operação falha e mantém o diretório anterior intacto.

Depois de um cancelamento ou de um resultado incerto do provedor, inspecione o ambiente antes de tentar novamente ou executar a limpeza. O novo diretório pode já estar publicado, ou os arquivos temporários e as proteções do cache podem permanecer. Encerre todos os clientes antes de limpar manualmente diretórios temporários abandonados, marcações que protegem pacotes em uso ou travas de remoção do cache. Essas proteções não expiram, e a coordenação do cache exige operações consistentes no sistema de arquivos compartilhado entre os clientes. O Service não lê nem migra a antiga estrutura `.a13n/skills`.
