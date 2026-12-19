---
title: Arquivos, comandos e limites de operação
sidebarTitle: Arquivos, caminhos e limites
description: Use roteamento de caminhos, transferência de arquivos de texto e binários, busca com glob e grep e políticas de limite de saída em qualquer provedor de ambiente.
---

Use operações de ambiente diretamente em Python para ler ou alterar arquivos, executar comandos e observar processos. Comece pelo exemplo completo de arquivos em [Início rápido](getting-started.md). Depois, consulte esta página para escolher os métodos e interpretar os resultados.

## Famílias de operações

Abra um conector e selecione em `execution.operations` a interface da tarefa. Cada interface é opcional. O descritor da execução lista as famílias aceitas e as ações exatas.

| Família               | Finalidade                                                        | O que verificar antes de confiar no resultado                                                         |
| --------------------- | ----------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Arquivos (Files)      | Ler, gravar, listar, buscar e mover arquivos                      | Regras de caminhos e limites de acesso do provedor                                                    |
| Shell                 | Executar um comando em primeiro plano com saída limitada          | Executáveis permitidos, sintaxe de shell e limites aceitos                                            |
| Processos (Processes) | Iniciar um comando e observá-lo ou controlá-lo em várias chamadas | Suporte a cada ação, inclusive descoberta e sinais                                                    |
| Saídas (Outputs)      | Ler por offset o stdout e stderr retidos                          | Intervalos disponíveis e se a observação é completa                                                   |
| Portas (Ports)        | Observar se um destino compatível está escutando                  | Endereço configurado e lista de portas permitidas                                                     |
| Desktop (Computer)    | Observar e operar um desktop habilitado                           | Permissões explícitas de desktop e [requisitos do Computer Use no Envd](../a13n-envd/computer-use.md) |

`open()` no conector retorna uma execução com as famílias anunciadas prontas para uso. Chame `check_ready()` para uma verificação posterior somente leitura. Uma falha pode afetar uma família sem impedir o uso das outras. A verificação de prontidão não repara o destino.

As operações nativas de arquivos e shell cobrem arquivos, comandos, processos e saídas. O Envd acrescenta recursos como observação de portas. Direct Local também oferece observação opcional das portas de loopback com `allowed_ports`. Veja [Portas e ciclo de vida](commands.md#ports-and-lifecycle).

## O formato do caminho depende da interface

Escolha o formato de caminho de acordo com a API:

| Provedor                   | Exemplo de caminho de arquivo                                  | Significado                                       |
| -------------------------- | -------------------------------------------------------------- | ------------------------------------------------- |
| Direct Local ou E2B nativo | `/hello.txt`                                                   | Caminho dentro da raiz configurada                |
| Docker nativo              | `/workspace/hello.txt`                                         | Caminho do contêiner                              |
| Envd                       | `/home/user/hello.txt`                                         | Caminho POSIX absoluto no dispositivo             |
| Envd no Windows            | `/C:/Users/example/hello.txt` ou `/UNC/server/share/hello.txt` | Caminho absoluto de unidade ou UNC no dispositivo |

O Harness acrescenta seleção de montagem e resolução de caminhos relativos acima das APIs de provedor. Passe caminhos locais ao provedor quando usar um operador de arquivos de baixo nível. Um caminho agregado do Harness só funciona ali se também obedecer às regras daquele provedor.

Uma raiz mapeada delimita os caminhos de arquivo, mas não isola comandos permitidos no nível do sistema operacional. No Envd, o diretório de trabalho fixo também não define o acesso a arquivos. Valem o sandbox de inicialização do dispositivo e o modo de saída de rede, dentro das permissões concedidas pelo Host externo.

## Operações de ambiente e ferramentas

Use as interfaces tipadas do provedor quando a própria aplicação executar operações. Para que um agente possa realizá-las, configure os parâmetros da execução e `DynamicEnvironmentCapability` como em [Use ambientes com o Harness](../a13n-harness/environments.md).

O Harness fornece nomes de montagens, roteamento, limites de acesso, timeouts de operações e agregação de estado. Para expor ferramentas de arquivos e shell ao modelo, associe o ambiente montado a `DynamicEnvironmentCapability`. O provedor continua responsável por aplicar as operações e restrições que anuncia.

## Referência de operações com arquivos

Depois de abrir uma execução, verifique a disponibilidade de `execution.operations.files` e escolha um método:

| Método                                                                 | Entradas e resultado                                                                     |
| ---------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| `read_text(path, line_offset=0, line_limit=200, max_line_length=2000)` | Texto, `lines_read`, `has_more` e indicação de linhas truncadas                          |
| `read_bytes(path, offset=0, length=None)`                              | Bytes dentro do limite de valor do provedor                                              |
| `read_bytes_stream(path, chunk_size=65536)`                            | Iterador assíncrono para transferir binários; itere sem usar `await` no próprio iterador |
| `write_bytes_stream(path, stream, mode=...)`                           | Iterável assíncrono de bytes, modo explícito de escrita e `FileWriteResult`              |
| `write_text(path, text, mode=...)`                                     | Modo explícito de escrita, bytes gravados e comprovante da alteração                     |
| `write_archive(path, FileArchive(...))`                                | Extrai um ZIP descrito pelo manifesto para um diretório ainda inexistente                |
| `batch(operations)`                                                    | Operações de arquivo ordenadas com resultados na mesma ordem                             |
| `patch_text(path, patch)`                                              | Patch de texto e confirmação dos trechos aplicados                                       |
| `stat(path)`                                                           | Tipo, tamanho opcional e permissão de escrita                                            |
| `list(path, max_results=..., offset=0, include_hidden=False)`          | Entradas no nível imediato e `has_more`                                                  |
| `query(FileQueryRequest(...))`                                         | Metadados selecionados por padrão                                                        |
| `search_text(FileTextSearchRequest(...))`                              | Correspondências de texto com linhas e posições de contexto numeradas a partir de 1      |
| `mkdir(path, parents=False, exist_ok=False)`                           | Controle explícito sobre diretórios pais e destino já existente                          |
| `move(source, destination, replace=False)`                             | Move dentro de um mesmo ambiente                                                         |
| `copy(source, destination, replace=False)`                             | Copia dentro de um mesmo ambiente e informa os bytes copiados                            |
| `remove(path, recursive=False)`                                        | Política explícita de exclusão recursiva                                                 |

Ao escrever, informe o modo: `create` para um arquivo novo, `replace` para um existente, `upsert` para ambos os casos ou `append` para acrescentar dados. `copy` e `move` operam em um só ambiente. A cópia entre montagens cabe ao Host ou à camada de agregação.

Para uma sequência curta de alterações, passe `FileStatOperation`, `FileMkdirOperation`, `FileWriteTextOperation` ou `FileRemoveOperation` a `batch`. Cada lote aceita até 128 operações e 64 KiB de JSON no mesmo escopo de arquivos. Gravações em lote aceitam `create`, `replace` e `upsert`. Para acrescentar dados, faça uma chamada individual. As operações de consulta de metadados e remoção aceitam `missing_ok=True`. O lote para no primeiro erro e mantém as operações já concluídas. Inspecione os efeitos antes de decidir o que fazer: falhas e cancelamentos não revertem nem repetem operações.

Para um diretório de arquivos, construa `FileArchive(content=zip_bytes, entries=(("SKILL.md", size),), root="")` com caminhos relativos e tamanhos descompactados. Um `root` opcional seleciona um prefixo dentro do ZIP. Extraia o conteúdo para um novo diretório candidato com `write_archive` e só então publique-o completo em um `move` separado. A extração grava apenas o conteúdo de arquivos regulares, sem links nem permissões do ZIP. Implementações personalizadas de `FileOperator` devem oferecer `batch` e `write_archive`.

Para limitar leituras e buscas:

1. Defina o limite obrigatório: `max_results` em `FileQueryRequest` ou `max_matches` em `FileTextSearchRequest`. Ambos também exigem `root` e `pattern`.
2. Escolha os filtros de descoberta. Consultas percorrem subdiretórios por padrão. Ambas as requisições excluem entradas ocultas e usam `ignore_mode="none"`. Selecione `"git"` para aplicar as regras de exclusão do repositório. A busca textual usa `include="**/*"` por padrão.
3. Leia `has_more`. Avance o offset da próxima requisição pelo número de entradas ou correspondências retornadas ou, na leitura de texto, por `lines_read`. Mantenha filtros e sistema de arquivos estáveis entre páginas.
4. Verifique se houve truncamento antes de tratar o texto como completo. A busca textual tem limite padrão de 64 MiB por arquivo e 2.000 caracteres por linha. O contexto pode incluir até 20 linhas. `max_matches_per_file` e `max_files`, quando definidos, precisam ser positivos.

Para executar comandos, veja [Execução de comandos e observação de processos](commands.md).

## Padrões de busca de arquivos

Use a mesma sintaxe de caminho em consultas de arquivos e filtros `include` de busca textual no Direct Local, Docker, E2B e Envd:

| Padrão                     | Seleção                                                    |
| -------------------------- | ---------------------------------------------------------- |
| `*.py`                     | Nomes de arquivos Python em todos os níveis percorridos    |
| `/*.py`                    | Arquivos Python imediatamente abaixo da raiz selecionada   |
| `src/*.py`                 | Arquivos Python diretamente em `src`                       |
| `{src,tests}/**/*.{py,rs}` | Arquivos Python ou Rust em qualquer um dos dois diretórios |

Para busca recursiva, use `**` como segmento inteiro do caminho. Grupos entre chaves aceitam duas ou mais alternativas não vazias, sem aninhamento, e geram até 256 padrões. Cada padrão pode conter até 16 KiB. A busca não aplica as regras de expansão do shell a escapes com barra invertida nem a intervalos numéricos.

Na API de ambiente, a busca textual usa correspondência literal e diferencia maiúsculas de minúsculas por padrão. Já a ferramenta `grep` que o Harness oferece ao modelo usa `regex=true` por padrão. Use `regex=false` para trechos literais e `case_sensitive=false` quando quiser ignorar maiúsculas e minúsculas. Expressões regulares portáveis usam literais, classes, grupos, alternância, âncoras e quantificadores. Direct Local, Docker e E2B usam `re` do Python. Envd usa `regex` do Rust, que rejeita asserções de lookaround e referências retroativas. Extensões de cada engine e casos específicos de Unicode podem divergir.

Um resultado vazio é válido. Um padrão inválido retorna `environment_request_invalid` com o campo, o motivo e uma orientação de correção. Restrinja a raiz e o filtro de inclusão antes de elevar limites. O limite de correspondências por arquivo restringe os resultados daquele arquivo. Ultrapassar a quantidade de arquivos elegíveis retorna um erro de limite para indicar explicitamente que a varredura não foi completa.

## Timeouts de espera e limites de comando

Defina um timeout de espera para limitar quanto tempo a aplicação aguarda uma observação. Escolha um limite de comando aceito para parar a execução quando o prazo acabar. O E2B, por exemplo, oferece TTL do sandbox e prazos de requisição do SDK, mas rejeita `limits.wall_time_seconds` por comando antes de iniciar.

Continue a leitura a partir dos offsets retornados e verifique os intervalos disponíveis e os indicadores de conclusão. Esperas repetidas mantêm o limite de observação original. Quando precisar de saída completa além desse limite, grave um log da aplicação com política explícita de retenção.

## Recuperação e portabilidade

Use referências de processo apenas na execução que as criou. Reabrir o mesmo destino cria outro escopo de observação. Referências antigas permanecem inválidas. Um novo adaptador só consegue descobrir o que seu provedor reteve e permite descobrir. Verifique o desfecho de um comando interrompido antes de decidir se deve iniciá-lo novamente.

Veja [Limites específicos dos provedores](cloud-providers.md#cloud-providers) para as diferenças entre backends e [Ferramentas de ambiente do Harness](../a13n-harness/environments.md) para as assinaturas e políticas visíveis ao modelo.
