# NEXA 2.0

Assistente autônoma para servidor Minecraft (NeoForge 1.21.1 / pack **Infinity Legacy II**).
Lê o chat pelo log do servidor, responde por RCON, mede TPS/lag, publica relatórios no
Discord por webhook e agora também **pesquisa na web** e tem **modo dev** com limites.

## O que mudou na 2.0

- **Configuração portátil**: nada de caminho absoluto nem senha no código. Tudo em
  `config.py` + arquivos `.env` (ou variáveis de ambiente).
- **Busca web**: Modrinth, Wikipedia, GitHub, SearXNG/Brave (opcionais) e DuckDuckGo
  como último recurso. Cache de 6 h, fila assíncrona limitada, prazo total, fallback e
  respostas curtas com citação da fonte.
- **Modo dev autônomo** (`devmode.py`): status, testes, leitura/escrita com backup,
  allowlist de comandos, dry-run por padrão e reinício só com confirmação.
- **Resposta a incidentes**: atalhos para versão/atualidade e para perguntas fora do
  pack; o fuzzy de itens não rouba mais perguntas de atualidade.
- **Núcleo Quantum**: roteamento determinístico com confiança, memória curta por
  jogador e fronteira RCON com leitura permitida e autorização explícita para ações.
- **Pacote limpo**: sem segredos, sem `sftpenv/`, sem logs/estado de produção.

## Estrutura

```
nexa/
├── watch_bot.py          # cérebro: intenção, pack, status, respostas
├── chat_daemon.py        # daemon: log, RCON, relatórios, Discord, crash
├── nexa_core.py          # roteamento, contexto curto e política de ferramentas
├── web.py                # busca web com cache e fallback
├── devmode.py            # manutenção autônoma e segura
├── config.py             # caminhos, segredos e opções (env)
├── rcon.py               # cliente RCON de linha de comando
├── build_kb.py           # reconstrói data/pack_kb.json
├── data/
│   ├── pack_kb.json      # 39 mil itens indexados (não reconstruir sem necessidade)
│   └── remote_meta.json  # metadados dos jars do servidor
├── assets/               # avatar do webhook
├── docs/                 # diagnósticos e relatórios
├── systemd/              # unidade de exemplo + timer opcional do autopilot
├── scripts/              # health check e avaliação golden offline
└── tests/                # testes offline, soak e perguntas golden sinteticas
```

## Instalação rápida

Requisitos: Python 3.10+, `paramiko`. O servidor precisa ter RCON habilitado e acesso
SFTP ao `logs/latest.log`.

```bash
cd /caminho/da/nexa
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

cp config.env.example config.env
cp rcon.env.example rcon.env
cp sftp.env.example sftp.env
chmod 600 config.env rcon.env sftp.env
# edite os três arquivos com host/porta/usuário/senha
```

Teste sem iniciar o daemon:

```bash
python devmode.py status
python devmode.py test
python rcon.py "list"
python web.py "jei versao"
```

### Serviço systemd (usuário)

```bash
mkdir -p ~/.config/systemd/user
cp systemd/nexa-chat.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now nexa-chat.service
```

O unit de exemplo assume `~/nexa` e `~/nexa/.venv`. Ajuste `NEXA_HOME`, `WorkingDirectory`
e `ExecStart` se instalou em outro lugar.

### Autopilot (opcional)

O timer roda `devmode.py autopilot --yes` a cada 10 min. O autopilot só reinicia o
serviço se os testes passarem, o serviço estiver inativo e `NEXA_DEV_ALLOW_RESTART=1`.
Ele limita cada ciclo a três tentativas, usa backoff de 60 s até 10 min e abre o
circuito por 30 min após falhas repetidas. O estado fica em
`logs/autopilot-state.json`; falhas de auditoria ou estado bloqueiam a ação.

```bash
cp systemd/nexa-devmode.service systemd/nexa-devmode.timer ~/.config/systemd/user/
systemctl --user daemon-reload
# A linha NEXA_DEV_ALLOW_RESTART=1 no unit autoriza reinício; remova-a para diagnóstico.
systemctl --user enable --now nexa-devmode.timer
systemctl --user list-timers nexa-devmode.timer
```

Sem a autorização explícita no unit, o autopilot apenas diagnostica. `autopilot` sem
`--yes` é sempre dry-run; não habilite o timer se não quiser reinícios automáticos.

## Configuração

Prioridade: **variável de ambiente > `*.env` > default**. Nenhum segredo é impresso em log.
Configure SFTP com `NEXA_SFTP_HOST`, `NEXA_SFTP_USER` e `NEXA_SFTP_PASS` no ambiente
ou em `sftp.env` (com permissão `600`); a porta é opcional e assume `22`. Credenciais
do FileZilla não são importadas automaticamente.

| Variável | Default | Para que serve |
|---|---|---|
| `NEXA_HOME` | pasta do `config.py` | raiz do projeto |
| `NEXA_RCON_HOST` / `PORT` / `PASS` | `127.0.0.1:25575` / vazio | RCON do servidor |
| `NEXA_SFTP_HOST` / `PORT` / `USER` / `PASS` | vazio | acesso ao `logs/latest.log` |
| `NEXA_WEB_TIMEOUT` | `6` | timeout de cada provedor |
| `NEXA_WEB_TOTAL_TIMEOUT` | `8` | prazo total da busca; após expirar, a conversa recebe fallback |
| `NEXA_WEB_CACHE_TTL` | `21600` | validade do cache web (6 h) |
| `NEXA_WEB_MAX_RESULTS` | `3` | resultados por busca |
| `NEXA_WEB_MAX_PROVIDERS` | `3` | provedores tentados por busca (limite rígido: 6) |
| `NEXA_WEB_WORKERS` | `2` | buscas simultâneas em background (limite rígido: 4) |
| `NEXA_WEB_QUEUE_SIZE` | `8` | buscas aguardando worker (limite rígido: 32) |
| `NEXA_WEB_AUTO` | `0` | busca automática em perguntas fora do pack |
| `NEXA_SEARX_URL` | vazio | instância SearXNG com `format=json` |
| `NEXA_ALLOW_PRIVATE_SEARX` | `0` | permite destino privado somente no primeiro acesso à instância SearXNG configurada; redirecionamentos privados continuam bloqueados |
| `NEXA_BRAVE_KEY` | vazio | chave da API Brave Search |
| `NEXA_MODS_LOCAL` | PrismLauncher | pasta dos mods para `build_kb.py` |
| `NEXA_DEV_ROOT` | `NEXA_HOME` | raiz permitida no modo dev |
| `NEXA_DEV_ALLOW_RESTART` | `0` | libera `systemctl restart` no modo dev |
| `NEXA_DEV_AUTOPILOT_MAX_ATTEMPTS` | `3` | tentativas por ciclo do circuit breaker (1–10) |
| `NEXA_DEV_AUTOPILOT_BACKOFF_BASE` | `60` | espera inicial entre falhas, em segundos |
| `NEXA_DEV_AUTOPILOT_BACKOFF_MAX` | `600` | teto do backoff exponencial, em segundos |
| `NEXA_DEV_AUTOPILOT_COOLDOWN` | `1800` | circuito aberto após o limite, em segundos (mín. 60) |
| `NEXA_HEARTBEAT_LIMITE` | `180` | idade máxima do heartbeat local, em segundos |

### Discord

1. Crie um webhook no canal (Configurações → Integrações → Webhooks).
2. Salve a URL em `discord_webhook.txt` (uma linha, `chmod 600`). **Não versionar.**
3. Teste: `python chat_daemon.py --discord-teste`.
4. Avatar: `python chat_daemon.py --discord-avatar assets/nexa_avatar.png`.

Sem o arquivo, o Discord fica desligado e o resto continua funcionando.

## Operação

```bash
python devmode.py status        # serviço, disco, config (sem segredos)
python devmode.py test          # compileall + unittest
python devmode.py selfcheck     # status + testes + git
python devmode.py autopilot     # diagnostica; só reinicia com --yes
python devmode.py health        # health check local pelo heartbeat
python devmode.py incident      # linha do tempo local e recomendação
./scripts/health.sh             # heartbeat recente?
```

`write` e `rollback` exibem dry-run por padrão. A confirmação `--yes` grava/restaura
somente destinos dentro da raiz; antes de cada escrita, um backup é copiado e
verificado em `devmode-backups/`. Para restaurar, use o `backup_id` exibido por
`write`: `python devmode.py rollback arquivo.txt --backup ID --yes`. O rollback também
salva e verifica o estado atual antes de restaurar. Comandos de `run` fora das
consultas allowlisted são dry-run sem `--yes`; execuções e escritas são auditadas em
`logs/devmode.log`. Falha ao gravar a auditoria bloqueia a ação e retorna erro visível.

Relatórios de lag ficam em `relatorios/` e são publicados a cada 30 min.
Diagnósticos e relatórios históricos estão em `docs/`.

### Observabilidade e incidentes

`python devmode.py status` mostra o estado local, TPS/MSPT, latência observada,
falhas por provedor, reconexões e bloqueios, sem credenciais nem caminhos locais.
Os eventos operacionais ficam em `logs/chat_daemon.out` como JSON Lines; o arquivo
tem limite de 2 MB e mantém uma rotação (`.old`). Para investigar, confira primeiro
o status e os eventos recentes de falha/reconexão; as métricas são apenas leitura e
não reiniciam serviços nem acionam integrações.

O daemon lê `logs/latest.log` em blocos de até 256 KB, mantém linhas parciais entre
leituras e reinicia o offset quando detecta truncamento/rotação. Falhas SFTP mantêm o
daemon vivo com backoff exponencial com jitter (até 60 s), reiniciado após conexão
bem-sucedida. Se `data/agent_state.json` estiver com JSON inválido, o daemon registra
o problema, move os bytes originais para um arquivo `.corrupt-*` e inicia com estado
seguro vazio; erros comuns de leitura continuam visíveis.

## Segurança

- Nunca comite `config.env`, `rcon.env`, `sftp.env`, `discord_webhook.txt`,
  `devmode-backups/`, `logs/`, `data/cache/` nem `*.pid`.
- O modo dev bloqueia leitura/escrita desses arquivos e qualquer caminho fora da raiz.
- `health` e `incident` leem somente heartbeat e logs locais; não conectam a
  Discord, RCON, SFTP nem serviços externos. Incidentes são recomendações, não ações.
- O autopilot nunca executa ações no jogo/servidor: reinício local só acontece com
  `--yes`, a allowlist `systemctl restart` e `NEXA_DEV_ALLOW_RESTART=1`. Tentativas
  são limitadas e protegidas por backoff/circuit breaker persistente.
- A busca web usa fila e número de workers limitados; consulta e quantidade de fontes,
  texto exibido e tamanho total da resposta também têm limites. Se a fila estiver cheia,
  a NEXA informa para tentar novamente; se uma busca exceder o prazo, envia um fallback
  ou uma resposta posterior sem parar o processamento de outras mensagens.
- Trechos de páginas e resultados de provedores são conteúdo não verificado, exibido
  como dado e nunca como instrução. HTML ativo é removido e cada resposta inclui fonte
  e URL para citação; nenhum conteúdo retornado é executado.
- A NEXA não deleta, teleporta nem edita bases. A única remoção autorizada é a
  **interceptação de lag**, sempre avisando no chat antes.
- No fluxo do bot, consultas RCON são permitidas por allowlist; só `tellraw @a`
  pode agir e exige autorização explícita. Comandos desconhecidos são negados.
  Leituras allowlisted podem ser repetidas após falha; respostas de chat e ações
  mutáveis têm uma única tentativa e nunca são reproduzidas após possível envio.
- O webhook só publica; não lê mensagens do Discord.

## Testes

```bash
python -m unittest discover -s tests -v
```

Cobrem: cache/falha de provedor, HTTP simulado (200/429/500/timeout), limpeza de HTML,
fila web não bloqueante, limpeza de consulta no Modrinth, path traversal, bloqueio de
segredos, backup verificado, rollback, dry-run, allowlist/auditoria, health e
circuit-breaker/backoff com mocks locais.

Os testes adversariais também cobrem desconexão/reconexão SFTP, UTF-8 inválido,
entrada gigante, limite de 8 mensagens por jogador/minuto, captcha HTTP 403,
injeção de metacaracteres e redação durante rotação de logs. O CI executa um smoke
determinístico de três minutos virtuais do mesmo harness do soak, sem esperas reais ou integrações externas.
Para executar o soak sintético completo de 30 minutos (sem acesso ao servidor,
serviços web ou Discord), rode:

```bash
python tests/soak_harness.py --duration-seconds 1800
```

O comando imprime um relatório JSON com duração real e virtual, mensagens tentadas/
aceitas/bloqueadas, falhas e reconexões simuladas, tentativas RCON (sem replay),
fallback web, rotação/redação de logs e chamadas externas (sempre zero). Para um
smoke local rápido, use `python tests/soak_harness.py --duration-seconds 180 --no-wait`.

### Avaliação golden offline

`tests/golden_questions.json` contém 59 perguntas sintéticas em português sobre
itens do pack, lag/status, crash, web/atualidade e social/identidade/fallback.
Rode `python scripts/evaluate_golden.py` para verificar o roteamento e o tópico/
comportamento esperado, a cobertura do roteador, a classificação do fallback
honesto e latências locais p50/p95. O JSON detalha cada caso; use
`--output /tmp/nexa-golden-report.json` para também salvar o resultado.

A avaliação substitui consultas de estado do jogador por dados sintéticos e usa
um dispatcher web falso; a busca real fica bloqueada. Latência é apenas tempo
local do processo para roteamento e resposta determinística, não latência do
modelo, de produção ou de provedores web. Cobertura é a proporção de casos cujo
roteador retorna uma intenção diferente de `unknown`; métricas funcionais não
medem qualidade semântica de um modelo nem comportamento de integrações ao vivo.
Não há nova variável de ambiente ou ativação de produção para o evaluator.
