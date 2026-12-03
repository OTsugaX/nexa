# NEXA Quantum — modelo de ameaças

## Escopo e método

Este é um modelo prático da NEXA 2.0 existente no repositório, não uma
certificação nem uma afirmação de segurança do host, do servidor Minecraft ou de
provedores. O limite inclui o processo Python, seus arquivos, integrações SFTP,
RCON, web e Discord e a administração local. O adversário pode controlar
mensagens de jogo e conteúdo HTTP, ou comprometer uma credencial, endpoint,
conta ou máquina adjacente.

As proteções são marcadas como **existentes** somente quando há evidência no
código/documentação. **Proposto** indica mitigação futura. Controles descritos
como existentes não significam que foram exercitados contra um adversário.

## Ativos e objetivos

| Ativo | Objetivo de segurança | Impacto principal |
|---|---|---|
| Senha RCON e credenciais SFTP | Confidencialidade | Acesso ao mundo, logs e arquivos remotos |
| URL do webhook, chave Brave, token GitHub e credenciais auxiliares | Confidencialidade | Abuso de APIs, publicação indevida e custo/reputação |
| Integridade do mundo e comandos de administração | Integridade | Alteração ou interrupção do servidor Minecraft |
| Disponibilidade do daemon e do servidor | Disponibilidade | Bot sem resposta, tick degradado ou crash |
| Chat, posições, inventário, logs e crash reports | Confidencialidade e integridade | Exposição de jogadores, falsos diagnósticos ou avisos |
| Estado, cache e base local do pack | Integridade e disponibilidade | Respostas incorretas, estado perdido ou consumo de recursos |
| Logs e relatórios locais | Confidencialidade e integridade | Vazamento de dados, ocultação de incidente ou diagnóstico falso |

## Atores e capacidades

| Ator | Capacidade relevante |
|---|---|
| Jogador malicioso | Enviar mensagens longas ou formatadas e tentar influenciar parsing, respostas e pesquisa. Não se presume acesso direto ao host. |
| Operador autorizado | Configurar endpoints/segredos e executar `devmode.py`, systemd e ferramentas administrativas. Erro operacional também é ameaça. |
| Atacante com acesso ao host ou ao usuário do serviço | Ler segredos/estado, alterar código/configuração, invocar RCON e adulterar logs. Compromisso do host pode quebrar todas as fronteiras locais. |
| Atacante de rede ou endpoint remoto comprometido | Observar/alterar tráfego sem criptografia ou controle adequado, falsificar respostas e explorar timeouts/redirects. |
| Provedor web, instância SearXNG ou conteúdo retornado malicioso | Controlar dados de resposta, URLs, tamanho e comportamento de rede. |
| Atacante com webhook ou acesso ao canal Discord | Publicar mensagens como a NEXA, abusar de menções ou afetar a confiança nos avisos. |
| Processo/usuário local não confiável | Tentar ler arquivos permitidos indevidamente, abusar de paths, symlinks ou operações de desenvolvimento. |

## Superfícies, controles e medidas

| Superfície / cenário | Controles existentes comprováveis | Mitigação proposta |
|---|---|---|
| **Credenciais em arquivos e ambiente.** Vazamento de `config.env`, `rcon.env`, `sftp.env`, XML do FileZilla, webhook ou tokens permite personificação/acesso. | `config.py` separa configuração do código e dá precedência ao ambiente; credenciais SFTP vêm do ambiente ou de `sftp.env`, sem leitura do XML do FileZilla. README orienta não versionar segredos e restringir permissões. `devmode.py` bloqueia nomes de alguns arquivos sensíveis na interface de leitura/escrita. Não há evidência aqui de permissões de arquivo validadas em runtime ou rotação de credenciais. | Usar secret store/arquivos com permissões verificadas, remover credenciais antigas do XML se não forem mais necessárias, rotacionar credenciais e testar a ausência de segredos em logs e artefatos. |
| **SFTP e conteúdo remoto.** Um host falso, uma credencial roubada ou um `latest.log`/crash report malicioso pode fornecer dados falsos, expor chat ou provocar processamento caro. | Transporte Paramiko/SFTP, timeout de conexão de 15 s, leitura por offset e limite de até 2 MB por bloco; reconnect existe. A conexão SSH cifra o transporte, mas o código não configura explicitamente pinagem/verificação de chave do host e o reconnect usa espera fixa. | Verificar chave de host com política explícita, limitar bytes/linhas por ciclo e tamanho por mensagem, validar rotação/truncamento e testar respostas remotas malformadas. |
| **RCON e comandos no servidor.** Roubo da senha ou alcance de rede ao endpoint permite comandos com autoridade no jogo; texto de comando mal construído pode ampliar impacto. | RCON exige senha; host/porta/senha são configuráveis. O fluxo `watch_bot.py` permite `list`, `polycore lag` e consultas `data get entity` validadas; `tellraw @a` requer autorização explícita com motivo e comandos desconhecidos são negados. Leituras têm timeout/retry e circuit breaker. O cliente continua usando TCP sem TLS; a CLI separada `rcon.py` não aplica essa política. | Restringir RCON a loopback/VPN/firewall, usar segredo único/rotacionável e privilégio mínimo se suportado pelo servidor; manter allowlist e validar cada parâmetro; nunca interpolar texto bruto do jogador. |
| **Chat e parser.** Mensagem controlada pode provocar classificação enganosa, abuso do bot ou carga. | Reconhecimento por regex, cooldown por jogador, deduplicação no daemon e respostas formatadas por código; o texto do jogador não é enviado a um shell. O limite de tamanho e orçamento global de mensagens não estão demonstrados no baseline. | Definir limites de bytes/caracteres e taxa por jogador e global; tratar caracteres de controle e conteúdo de log de forma segura; testes com entrada gigante, malformada e flood. |
| **Busca web / SSRF.** URL SearXNG configurada ou redirecionamento pode fazer o host alcançar localhost, redes privadas ou serviços de metadados; resposta hostil pode consumir tempo/memória ou induzir resposta incorreta. | `web.py` valida esquema, host e todos os endereços resolvidos, conecta ao IP validado e revalida cada redirecionamento. O endpoint inicial privado do SearXNG exige `NEXA_ALLOW_PRIVATE_SEARX=1`; o opt-in não permite redirects privados. Timeout, cache, rate limit, limite de resultados e limite de leitura permanecem aplicados. | Manter o opt-in restrito a uma instância privada explicitamente confiada; acompanhar testes offline para destinos proibidos, DNS misto e redirects maliciosos. O fallback sequencial ainda pode acumular latência. |
| **Webhook Discord.** Vazamento da URL autoriza publicação; conteúdo/menções indevidas podem causar spam ou abuso de confiança. | O webhook é opcional, é lido de arquivo separado e a função define `allowed_mentions` vazio para mensagens comuns; `@everyone` só é habilitado nos anúncios explícitos do código. | Rotacionar o webhook se exposto, validar destino HTTPS, limitar quem lê o arquivo, restringir menções e conteúdo público e testar que exceções/logs nunca revelam a URL. |
| **`devmode.py` e sistema de arquivos.** Traversal, symlink ou caminho interno pode ler/escrever código, configuração ou metadados Git; execução de comando pode reiniciar serviço ou alterar arquivos. | `_caminho()` resolve a raiz e rejeita caminhos fora dela, nomes ocultos e diretórios internos; `subprocess.run()` usa `shell=False`; comandos e subcomandos são allowlisted, ações fora da leitura segura exigem `--yes`, e falha de auditoria bloqueia a ação. Escritas verificam o backup antes de substituir; rollback valida hash e guarda recuperação do estado atual. | Manter allowlist mínima, restringir permissões da conta e verificar backups/estado local em recuperação; nunca habilitar restart sem necessidade operacional. |
| **Estado, cache e logs.** Corrupção, crescimento ou exceções podem perder estado, saturar disco ou expor dados operacionais. | Parte do estado do daemon usa arquivo temporário e `os.replace()`; cache web também grava por temporário. A busca tolera alguns erros de cache, mas o estado legado do bot e os dados carregados não têm recuperação uniforme. | Versionar/esquematizar estado, preservar/quarentenar corrupção, aplicar limites de tamanho/idade, rotação e permissões, remover segredos de exceções e padronizar logging com testes de redação. |
| **Autopilot e serviço.** Configuração inadequada ou falha nos testes pode causar reinício repetido ou indisponibilidade. | Autopilot só tenta reiniciar com `--yes`, `NEXA_DEV_ALLOW_RESTART=1`, serviço inativo e testes aprovados; tem três tentativas por ciclo, backoff exponencial (60 s–10 min), circuito aberto por 30 min e estado/auditoria persistentes. | Habilitar timer e restart explicitamente, monitorar o estado local e desabilitar o timer se a causa do incidente não estiver resolvida. |

## Fronteiras de confiança

- **Local ↔ Minecraft/SFTP:** logs são dados controlados externamente; SFTP protege
  o canal, mas verificação da identidade do host não está configurada
  explicitamente no código observado.
- **Local ↔ Minecraft/RCON:** a senha autentica o cliente, mas o protocolo
  implementado usa TCP sem TLS. A exposição de rede do endpoint fica a cargo da
  implantação.
- **Local ↔ web:** pesquisa dispara requisições HTTP externas e consome respostas
  não confiáveis. Destinos são validados e fixados por IP; somente o primeiro
  acesso ao SearXNG aceita endereço privado com opt-in explícito.
- **Local ↔ Discord:** a URL do webhook é um segredo bearer; as requisições são
  apenas de saída e a autorização de menções varia conforme o tipo de anúncio.
- **Processo ↔ operador/host:** o processo herda arquivos, credenciais e
  permissões do usuário local; `devmode.py` não substitui isolamento do sistema
  operacional.

## Prioridade de tratamento

1. Manter a exceção SearXNG privada explicitamente configurada e impedir
   redirecionamentos para destinos privados.
2. Restringir RCON/SFTP à rede de confiança; configurar verificação de host SSH
   e proteger/rotacionar credenciais.
3. Restringir caminhos do `devmode.py`, especialmente `.git`, symlinks e
   arquivos de configuração internos.
4. Impor prazo total e limites de concorrência/tamanho no caminho de mensagem e
   na busca web.
5. Definir limites/recuperação para estado, logs e redação de segredos.

## Riscos residuais explícitos

- **RCON continua sendo uma autoridade forte e sem criptografia no cliente
  observado.** Firewall/loopback reduzem exposição, mas não protegem contra
  comprometimento do host ou da senha.
- **A identidade do servidor SFTP não é verificada explicitamente pelo código
  lido.** Criptografia de transporte sem autenticação confiável do host não
  elimina risco de servidor impostor.
- **Um endpoint SearXNG privado configurado explicitamente é uma exceção de
  confiança intencional.** `NEXA_ALLOW_PRIVATE_SEARX=1` permite somente o destino
  inicial configurado; redirects privados permanecem bloqueados.
- **Pesquisa web é síncrona e soma esperas dos provedores.** Um serviço lento pode
  atrasar o loop do daemon apesar do timeout individual.
- **O sandbox administrativo não é isolamento do processo.** Caminhos internos
  como `.git/config` podem passar pelo filtro atual; permissões do processo
  continuam determinantes.
- **Não há contrato completo de privacidade, retenção ou redação de logs.** Chat,
  nomes, posições e detalhes do servidor podem permanecer em arquivos e
  relatórios locais.
- **Não há evidência de limites globais de fila, log, estado ou mensagens em todos
  os caminhos.** Sob carga, consumo de recursos pode afetar disponibilidade.
- **A documentação e os testes não demonstram controles de produção.** O baseline
  registra cobertura ausente para SSRF/redirects, respostas adversariais,
  segredos em logs, mensagens gigantes, rotação de log e reconexão real.

## Evidência e validação

Os controles atuais foram descritos a partir de `config.py`, `chat_daemon.py`,
`watch_bot.py`, `web.py`, `devmode.py`, `rcon.py`, `README.md` e
`docs/QUANTUM/BASELINE.md`. O baseline informa 18 testes offline aprovados, mas
também registra que latência p95, SSRF, redirecionamentos, conteúdo web hostil,
segredos em logs, mensagens gigantes e integração real não foram validados.
Nenhuma conexão externa ou ação operacional foi realizada para este modelo.
