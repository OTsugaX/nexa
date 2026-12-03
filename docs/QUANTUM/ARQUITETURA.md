# NEXA Quantum — arquitetura e ameaças

## Propósito e limites

Esta fase registra a arquitetura observável da NEXA 2.0 e decisões para sua
evolução. É documentação, não uma implementação de controles. “Existente” abaixo
significa que o comportamento é sustentado pelo código ou pela documentação do
repositório; “proposto” indica trabalho futuro, não uma garantia atual.

A descrição se baseia em `README.md`, `config.py`, `chat_daemon.py`, `watch_bot.py`,
`web.py`, `devmode.py`, `rcon.py`, `docs/QUANTUM/BASELINE.md` e nos exemplos de
configuração. Não houve conexão com Minecraft, SFTP, RCON, provedores web ou
Discord para preparar este documento.

## Sistema existente

A NEXA é um processo Python executado localmente, normalmente como serviço
systemd de usuário. O daemon acompanha o log do servidor Minecraft por SFTP,
interpreta mensagens de chat, consulta dados operacionais por RCON e pode
responder no jogo. Também produz relatórios de desempenho, persiste estado local
e, se configurado, envia avisos a um webhook do Discord. `watch_bot.py` contém a
lógica de intenção e respostas; `web.py` oferece pesquisa externa opcional; e
`devmode.py` disponibiliza operações administrativas locais.

```mermaid
flowchart LR
    MC[Minecraft: logs/latest.log] -->|SFTP / leitura| D[chat_daemon.py]
    D -->|mensagens| W[watch_bot.py]
    W -->|índice local| KB[data/pack_kb.json]
    W -->|pesquisa opcional| WEB[web.py]
    WEB -->|HTTP| P[Provedores web]
    D -->|comandos e consultas| R[RCON]
    R --> MC
    D -->|estado, logs, relatórios| FS[(Sistema de arquivos local)]
    D -->|POST opcional| DC[Webhook Discord]
    O[Operador local] -->|CLI / systemd| DEV[devmode.py]
    DEV --> FS
    DEV -->|status / restart condicionado| SYS[systemd de usuário]
```

O diagrama representa conexões descritas no repositório, não uma topologia de
rede verificada. As setas de web e Discord são saídas; o webhook não lê mensagens
do Discord.

## Componentes e fluxos atuais

| Componente | Responsabilidade observada | Evidência |
|---|---|---|
| `chat_daemon.py` | Faz polling do `logs/latest.log` por SFTP; mantém offset para linhas novas, reconecta quando a sessão cai, mantém logs/heartbeat, atualiza monitoramento, gera relatório de lag a cada 30 minutos e publica respostas/avisos. | `POLL`, `read_new_lines()`, `connect()`, `monitor()`, `relatorio()`, `main()` |
| `watch_bot.py` | Classifica menções e perguntas, consulta a base local do pack, mantém cooldown/contexto por jogador e formata respostas. Obtém TPS, posição, inventário e lista online por comandos RCON. | `CHAT_RE`, `route_intent()`, `consultar_pack()`, `responder()`, `rcon()`, `posicao()` |
| `nexa_core.py` | Oferece roteamento ordenado com confiança, memória curta limitada por jogador e fronteira RCON com política de risco, timeout, retry seguro e circuit breaker. | `IntentRouter`, `PlayerContextStore`, `ToolBoundary` |
| `data/pack_kb.json` | Índice local consultado para nomes de mods e itens; pode ser reconstruído por `build_kb.py`. | `config.KB_PATH`, `watch_bot._kb()`, `README.md` |
| `web.py` | Pesquisa opcional em provedores HTTP, usando cache local, limite por provedor, timeout configurável, até três resultados por padrão e leitura limitada da resposta. O fluxo é síncrono e tenta provedores sequencialmente. | `_get()`, `_rate()`, `pesquisar()` |
| `config.py` | Resolve caminhos e lê opções/credenciais de variáveis de ambiente ou arquivos `.env`; variáveis de ambiente têm precedência. Credenciais SFTP vêm do ambiente ou de `sftp.env`; XML do FileZilla não é lido. | `_aplicar_env()`, `sftp_credenciais()`, `RCON_*`, `SFTP_*`, `WEB_*` |
| `rcon.py` / RCON em `watch_bot.py` | O fluxo de bot permite consultas RCON por allowlist e exige autorização explícita para publicar com `tellraw @a`; comandos desconhecidos são negados. Leituras têm timeout de 10 s por tentativa, uma repetição com espera curta e circuit breaker após três chamadas falhas. A CLI independente `rcon.py` não usa essa política. | `rcon.py`, `watch_bot.rcon()`, `nexa_core.ToolBoundary` |
| Estado e arquivos locais | Estado de agente, cooldowns, conversas, alertas, cache, heartbeat, logs e relatórios ficam sob os diretórios configurados. O estado principal do daemon é salvo por arquivo temporário e `os.replace()`. | `config.py`, `chat_daemon.py` |
| `devmode.py` | Ferramenta local para status, health/incident read-only, testes, leitura/escrita com backup verificado, rollback, execução por allowlist/auditoria e autopilot limitado. Escritas são dry-run sem `--yes`; restart também requer `NEXA_DEV_ALLOW_RESTART=1`, tentativas limitadas, backoff e circuit breaker persistente. | `DevMode`, `COMMAND_ALLOWLIST`, `ALLOW_PREFIX`, `write()`, `rollback()`, `run()`, `autopilot()` |
| Discord | Envia POSTs de relatório e aviso a um webhook opcional; quando ausente, fica desligado. Avisos específicos permitem `@everyone`. | `discord_url()`, `discord_enviar()` |
| systemd e scripts | Iniciam o daemon e oferecem health check/autopilot opcional conforme a instalação documentada. | `systemd/`, `scripts/health.sh`, `README.md` |

### Fluxo de uma menção

1. O daemon lê blocos do log SFTP e reconhece linhas de chat por padrão textual.
2. A mensagem reconhecida é processada pelo `watch_bot.py`; respostas locais vêm
   de regras e da base do pack. O código não executa texto do jogador como shell.
3. Quando a busca web é habilitada/aplicável, `web.py` consulta provedores
   sequencialmente e devolve resultados com fonte. A busca é síncrona no fluxo do
   daemon.
4. A resposta é enviada ao jogo por RCON; cópias selecionadas podem ser
   encaminhadas ao webhook do Discord.

O servidor e seus operadores controlam o log, o endpoint RCON e os dados
retornados. Conteúdo de chat, respostas HTTP, nomes de arquivos remotos e texto de
exceções devem ser tratados como entrada não confiável.

## Núcleo — fase 3

- `IntentRouter` avalia regras em ordem fixa e retorna intenção mais confiança:
  sinais explícitos têm confiança de 0,90–0,98; perguntas genéricas 0,55;
  contexto de follow-up recente 0,72; desconhecido 0,0. A resposta continua
  usando as regras NEXA existentes, em português, e o fallback desconhecido é
  determinístico e honesto.
- `PlayerContextStore` mantém estado isolado por nome de jogador, remove contexto
  após 30 minutos, limita a 256 jogadores e conserva no máximo seis mensagens.
  O daemon ainda só admite follow-ups não mencionados dentro da janela atual de
  cinco minutos; menções explícitas e modo silencioso permanecem inalterados.
- `ToolBoundary` aplica timeout na operação de transporte RCON, repete apenas
  leituras transitórias (duas tentativas no total), e abre o circuito após três
  chamadas falhas por 30 segundos. Ações não são repetidas. O limite do bot
  permite apenas consultas conhecidas e `tellraw @a`; cada ação precisa receber
  um motivo de autorização não vazio. Nenhum comando de alteração de mundo é
  autorizado.
- Os valores são constantes internas, sem nova configuração. A busca web,
  SFTP, Discord e a CLI independente `rcon.py` não são envolvidos por esta
  fronteira; as fases de web security e autonomia permanecem fora deste escopo.

## Limites de confiança

1. **Host local NEXA:** código, configuração, segredos, estado, cache e logs. O
   acesso ao sistema de arquivos e ao usuário do serviço define o limite
   principal de confidencialidade.
2. **Servidor Minecraft/SFTP:** o log e os crash reports atravessam SSH/SFTP; a
   NEXA usa credenciais configuradas. A implementação observada não configura
   explicitamente verificação de chave de host no `paramiko.Transport`.
3. **Servidor Minecraft/RCON:** conexão TCP autenticada por senha; o cliente
   implementa o protocolo diretamente. O código não adiciona TLS. Uma conta
   comprometida ou rede sem isolamento pode afetar o mundo e o serviço.
4. **Provedores web:** URLs e todos os endereços DNS são validados antes de cada
   conexão, e a conexão usa um dos endereços já validados. Redirecionamentos são
   seguidos manualmente e cada destino é revalidado. Um endpoint SearXNG privado
   exige `NEXA_ALLOW_PRIVATE_SEARX=1`; essa exceção não se aplica a redirects.
5. **Discord:** o webhook é uma credencial de saída. A NEXA publica conteúdo e
   não consome eventos nem autentica usuários do Discord.
6. **Operador local:** CLI, arquivos de configuração, unidade systemd e comandos
   do `devmode.py` têm autoridade sobre o processo e podem alterar arquivos ou
   reiniciá-lo conforme a configuração.

## ADRs propostos para a evolução

Os registros abaixo são decisões de direção para fases futuras; não descrevem
controles já entregues.

### ADR-001 — manter o daemon e separar limites de integração

- **Status:** proposto.
- **Decisão:** manter o daemon como ponto de entrada e isolar lógica do domínio,
  persistência e adaptadores SFTP/RCON/web/Discord atrás de interfaces pequenas.
- **Motivo:** permitir testes offline e reduzir o acoplamento entre processamento
  de chat e efeitos externos, sem exigir troca de linguagem ou serviço.
- **Aceitação:** testes unitários substituem cada adaptador por doubles e provam
  que importar/processar regras locais não abre conexões.

### ADR-002 — limitar o custo total de cada mensagem

- **Status:** proposto.
- **Decisão:** executar pesquisa externa fora do loop de polling e impor um prazo
  total, orçamento por provedor, cancelamento e limites de concorrência. O prazo
  total deve prevalecer sobre timeouts individuais.
- **Motivo:** os timeouts atuais são por chamada e o fallback sequencial pode
  somar latências.
- **Aceitação:** testes com relógio/transportes falsos demonstram prazo máximo,
  fila limitada e operação do polling durante falhas lentas.

### ADR-003 — negar destinos web não aprovados

- **Status:** implementado.
- **Decisão:** validar esquema, host, porta, DNS e endereços resolvidos em cada
  conexão e redirecionamento. Pinagem do IP validado impede uma segunda resolução
  divergente na conexão. Permitir um endpoint SearXNG privado somente quando o
  operador configura `NEXA_ALLOW_PRIVATE_SEARX=1`; bloquear redirecionamentos
  para destinos privados, loopback/link-local ou metadados.
- **Motivo:** o endpoint configurável e redirecionamentos sem validação criam
  caminho para SSRF. A exceção SearXNG é restrita ao endpoint inicial confiado,
  não se estende aos destinos indicados por respostas.
- **Aceitação:** testes offline cobrem destinos privados, respostas DNS mistas,
  redirecionamentos maliciosos e a exceção SearXNG; ausência de validação não
  pode degradar para permitir.

### ADR-004 — confinar operações administrativas por padrão

- **Status:** aceito.
- **Decisão:** negar arquivos internos de controle e caminhos ocultos de forma
  explícita; validar todos os componentes e destinos após resolução; manter
  comandos e alvos em allowlist; exigir `--yes` e registro de auditoria para
  toda operação que altera estado; backups são verificados antes da escrita e
  rollback cria uma cópia de recuperação antes de restaurar; separar leitura,
  escrita e operações de serviço.
- **Motivo:** o confinamento atual resolve caminhos e bloqueia nomes sensíveis,
  mas um destino como `.git/config` pode passar pelo teste do nome final.
- **Aceitação:** testes cobrem traversal, symlinks, `.git`, nomes sensíveis,
  subdiretórios, comandos/argumentos fora da allowlist, auditoria, dry-run,
  backup verificado e rollback sem confirmação.

### ADR-005 — tornar estado e telemetria limitados e recuperáveis

- **Status:** proposto.
- **Decisão:** versionar o formato do estado, validar limites ao carregar,
  preservar cópia/quarentena em corrupção e manter gravações atômicas; limitar
  filas e buffers; padronizar logs com redação testada de segredos.
- **Motivo:** estado, logs e mensagens não têm atualmente limites/recuperação e
  contrato de redação uniformes.
- **Aceitação:** testes cobrem corrupção, migração de versão, limites, atomicidade
  e ausência de credenciais em logs.

### ADR-006 — retirar o fallback de credenciais FileZilla

- **Status:** aceito.
- **Decisão:** credenciais SFTP são aceitas somente pelo ambiente ou por `sftp.env`,
  arquivo protegido e fora do controle de versão. A leitura do XML do FileZilla foi removida.
- **Motivo:** evitar dependência de um arquivo de perfil legado com senha
  codificada em Base64, sem proteção criptográfica equivalente a um secret store.
- **Aceitação:** teste offline prova que a configuração falha claramente sem fonte
  suportada e não tenta acessar arquivos como fallback.

## Referências de implementação

- Configuração e segredos: `config.py`, `config.env.example`,
  `rcon.env.example`, `sftp.env.example`.
- Integrações e processamento: `chat_daemon.py`, `watch_bot.py`, `web.py`,
  `rcon.py`.
- Operação local: `devmode.py`, `systemd/`, `scripts/health.sh`.
- Evidência e limites conhecidos: `docs/QUANTUM/BASELINE.md`, `README.md`.
