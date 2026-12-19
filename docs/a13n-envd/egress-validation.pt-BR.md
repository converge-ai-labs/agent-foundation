---
title: Histórico de validação de saída de rede na nuvem
sidebarTitle: Histórico de validação de saída de rede
description: Consulte os resultados dos testes de setembro de 2026 com o proxy de saída de rede e o sandbox do sistema operacional do Envd em sandboxes de nuvem.
---

Este registro reúne os resultados de uma rodada anterior de testes. Antes de admitir trabalho em uma nova implantação, siga os [pré-requisitos e procedimentos de verificação atuais](egress.md#verify-a-sandbox-image).

## Registro de validação em plataformas de nuvem

Este registro histórico cobre sondagens concluídas até **22 de setembro de 2026** com um único binário Linux x86_64 em cinco plataformas de nuvem. Os testes usaram credenciais geradas e mantiveram as credenciais dos provedores fora das sessões.

**A matriz é anterior às mudanças de identidade nativa e sudo introduzidas em 22 de setembro de 2026. Essa implementação ainda não foi testada novamente.** Para novas implantações, use os [requisitos atuais para inicialização como root](egress.md). As inicializações sem root, as verificações de árvores de sistema somente leitura e os bloqueios de sockets nomeados descrevem o binário testado. Consulte [Arquivos, sockets e duração](egress.md#files-sockets-and-lifetime) para o comportamento atual. O registro cobre sondagens diretas do sandbox do Envd em cada runtime de nuvem.

O registro não inclui a revisão completa do código nem o digest da imagem. Por isso, ele é insuficiente para reproduzir o binário testado. Ao repetir a rodada, registre juntos a revisão, o checksum do binário, o digest da imagem e os detalhes do runtime.

### Resultados na nuvem para o binário testado

| Plataforma ou runtime | Kernel observado          | Identidade usada para iniciar Envd | Resultado e cobertura                                                                                                                         |
| --------------------- | ------------------------- | ---------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| E2B                   | `6.1.158+`                | Conta padrão, UID 1000             | Passou no cenário HTTPS completo e no teste de ciclo de vida da sessão controlada.                                                            |
| Runloop               | `6.18.32`                 | Conta padrão, UID 1000             | Passou no cenário HTTPS completo e no teste de ciclo de vida da sessão controlada.                                                            |
| Vercel Sandbox        | `6.18.49`                 | Root via `sudo`                    | Passou no cenário HTTPS completo e no teste de ciclo de vida da sessão controlada.                                                            |
| Daytona               | `6.8.0-138-generic`       | Root via `sudo`                    | Passou no cenário de cabeçalhos com GitHub e no teste de ciclo de vida da sessão controlada. Sites externos de eco foram bloqueados.          |
| Modal gVisor padrão   | `4.19.0-gvisor` informado | Root                               | Passou na sessão comum, na verificação de prontidão, no shell e em leitura e gravação. A criação da sessão controlada retornou `unsupported`. |
| Modal VM Sandbox      | `7.2.6`                   | Root                               | Passou no fluxo comum do Envd, no cenário HTTPS completo, no ciclo de vida da sessão controlada e no eco TCP/UDP dentro da VM.                |

O **cenário HTTPS completo** verificou a substituição de cabeçalhos Basic Auth, a ocultação exata de segredos nas respostas de eco e a ausência de segredos nos metadados da sessão. O **ciclo de vida da sessão controlada** verificou atualizações da política, reprodução, restrições de arquivos e sockets daquele binário, reutilização da cota e limpeza de processos descendentes desconectados via `setsid` após a morte do broker. Os dois runtimes do Modal também passaram por testes básicos de shell e arquivos em sessões comuns. As outras plataformas rodaram o cenário controlado.

O eco TCP/UDP passou com `--local-network-fixture` em um contêiner Linux local privilegiado e no Modal VM. Os serviços de eco estavam dentro do ambiente externo de teste. A campanha não incluiu TCP/UDP pela internet pública, nem TCP/UDP em E2B, Runloop, Vercel ou Daytona. Sprites e outras plataformas não listadas ficaram fora dessa rodada.

### Restrições de rede no Daytona

Requisições diretas fora do Envd chegaram a `api.github.com`, mas falharam para `httpbin.org`, `httpbingo.org` e `example.com`. A lista de permissões do Envd só pode atuar dentro dos destinos que a plataforma externa já aceita.

O cenário com GitHub recebeu HTTP 415 por um valor de `Accept` não aceito. Trocar o valor sentinela por `application/json` retornou HTTP 200, com o valor ocultado no cabeçalho `Content-Type` da resposta. Com isso, o teste verificou a substituição e a ocultação de cabeçalhos. O eco de Basic Auth e corpo permaneceu bloqueado.

### Seleção do runtime do Modal

O runtime gVisor padrão testado rejeitou `session.open` controlado com `unsupported` e `unshare: Operation not permitted`. Um `nft list ruleset` separado retornou `Protocol not supported`. Iniciar como root não forneceu os recursos que faltavam.

O runtime VM Sandbox passou usando esta seleção no SDK do Modal:

```python
sandbox = modal.Sandbox.create(
    app=app,
    image=image,
    experimental_options={"vm_runtime": True},
)
```

Essa opção do SDK do Modal seleciona o runtime de VM externo quando o sandbox é criado diretamente. Para uma nova imagem ou binário, prepare os pré-requisitos atuais e repita a [verificação da imagem](egress.md#verify-a-sandbox-image).

### Preparação e limites dos testes

As sondagens instalaram ferramentas de rede e certificados de CA ausentes. O Vercel usou um timeout aceito pela conta; o Daytona omitiu alterações de recursos incompatíveis com seu snapshot padrão. No Modal, o cliente Python no Host usou dependências para proxy e um pacote explícito de CAs. As mudanças se limitaram à preparação dos testes; o código do provedor em produção permaneceu intacto.

Todos os sandboxes temporários foram encerrados. As instâncias dos provedores nativos foram reconciliadas como ausentes, e as cinco instâncias do Modal, inclusive as de diagnóstico, foram confirmadas como paradas. Ao repetir a rodada, registre juntos a data, imagem, runtime, kernel, identidade de inicialização e cobertura dos cenários, incluindo mudanças de comportamento ainda à espera de teste.
