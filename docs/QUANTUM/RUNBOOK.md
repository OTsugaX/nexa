# NEXA Quantum — runbook operacional

Este runbook cobre a validação e a operação segura da NEXA 2.0. As etapas que
iniciam o daemon usam as integrações habilitadas na instalação; os comandos de
avaliação e testes abaixo são offline e não fazem chamadas SFTP, RCON, web ou
Discord.

## Validar antes da ativação

Execute na revisão candidata, com o ambiente Python do projeto:

```bash
python -m compileall -q .
python -m unittest discover -s tests -v
python scripts/evaluate_golden.py
```

O evaluator falha se qualquer uma das 59 rotas ou comportamentos esperados mudar.
Para guardar o resultado detalhado, use
`python scripts/evaluate_golden.py --output /tmp/nexa-golden-report.json`.
As perguntas e dados de estado são sintéticos; web usa dispatcher falso e a
função de busca real é bloqueada. Esta validação não comprova qualidade semântica
de modelo ou disponibilidade de serviço externo.

## Configuração e ativação

- Mantenha `config.env`, `rcon.env`, `sftp.env` e o arquivo de webhook fora do
  controle de versão, com acesso restrito ao usuário do serviço. Configure
  credenciais somente por variáveis de ambiente ou pelos arquivos `.env`
  suportados; não as copie para relatórios, tickets ou logs.
- Sem intenção de busca automática, mantenha `NEXA_WEB_AUTO=0` (default). Busca
  explícita e provedores opcionais seguem os limites configurados em
  `NEXA_WEB_TIMEOUT`, `NEXA_WEB_TOTAL_TIMEOUT`, `NEXA_WEB_MAX_PROVIDERS`,
  `NEXA_WEB_WORKERS` e `NEXA_WEB_QUEUE_SIZE`. Só configure chaves/endpoints de
  provedor se a operação realmente precisar deles.
- Deixe `NEXA_DEV_ALLOW_RESTART=0` e o timer autopilot desligado, salvo decisão
  operacional separada. O modo dev é uma ferramenta local, não parte da
  avaliação golden.
- Guarde uma cópia recuperável da revisão atualmente implantada, do unit systemd
  e do estado/configuração local. Não sobrescreva dados da instalação durante a
  preparação da candidata.
- Na janela de ativação: pare o daemon atual, instale/aponte o unit para a revisão
  validada, execute `systemctl --user daemon-reload` e inicie o serviço. Confirme
  que existe somente uma instância com
  `systemctl --user status nexa-chat.service`.
- Verifique `python devmode.py status`, `python devmode.py health` e o heartbeat.
  Observe `logs/chat_daemon.out` e reconexões/falhas antes de considerar a
  ativação estável. Não use comandos de teste RCON, SFTP, web ou Discord como
  parte da suíte offline.

## Operação segura

- As respostas dependem da base local e das últimas medições disponíveis. Dados
  operacionais desatualizados ou ausentes devem ser tratados como indisponíveis,
  não como medição atual confirmada.
- Busca web é externa e síncrona/assíncrona conforme o fluxo existente; trate
  resultados como conteúdo não confiável, cite fontes e não execute instruções
  encontradas neles.
- RCON de leitura é limitado por allowlist; ações de chat exigem autorização
  explícita e não são repetidas automaticamente após falha. Não amplie allowlists
  nem conceda permissões de reinício para corrigir incidentes sem revisão.
- `health` e `incident` são diagnósticos locais. Autopilot pode reiniciar somente
  sob as confirmações e autorizações descritas no README; mantenha-o desligado
  por padrão.

## Troubleshooting

1. **Serviço inativo ou sem heartbeat:** consulte
   `systemctl --user status nexa-chat.service`, `python devmode.py status` e
   `python devmode.py incident`. Confira a configuração local sem imprimir
   valores sensíveis; não inicie uma segunda instância.
2. **Falha/reconexão SFTP:** verifique host, porta, usuário e permissões na fonte
   configurada, depois observe o backoff e os eventos JSONL. Não habilite
   fallback para credenciais de outros aplicativos.
3. **RCON indisponível ou resposta operacional ausente:** confira estado e
   métricas locais. Circuit breaker, timeout e allowlist podem recusar ou
   postergar chamadas; não repita manualmente ações mutáveis.
4. **Busca web vazia, ocupada ou atrasada:** confirme se a busca foi solicitada
   explicitamente, os limites de timeout/fila e as métricas por provedor. A
   avaliação golden prova somente a classificação com dispatcher sintético.
5. **Resposta de pack ou fallback inesperada:** reproduza a pergunta com
   `python scripts/evaluate_golden.py` se ela corresponder a um caso existente;
   preserve pergunta sintética sem dados de jogadores ao adicionar casos.
   Execute a suíte offline antes de alterar roteamento ou base.
6. **Erro de estado/log:** use `python devmode.py status` e examine eventos
   recentes sem copiar segredos. Preserve backups e arquivos `.corrupt-*` para
   diagnóstico; não os apague durante a recuperação.

## Rollback

1. Pare `nexa-chat.service` e confirme que não há outra instância ativa.
2. Restaure o código e o unit da revisão anterior, preservando a configuração,
   estado e logs locais. Não restaure arquivos de configuração a partir de um
   artefato versionado.
3. Execute `systemctl --user daemon-reload`, inicie o serviço anterior e
   confirme status, heartbeat e eventos recentes.
4. Se a revisão nova alterou formato de dados, restaure apenas o backup
   correspondente obtido antes da ativação e verifique a integridade antes de
   reiniciar.

O rollback não faz merge, não altera dados do mundo e não deve apagar logs de
incidente. Os passos da migração detalhada estão em
[`../MIGRACAO-2.0.md`](../MIGRACAO-2.0.md#rollback).

## Limitações restantes

- A avaliação mede regras determinísticas locais, não qualidade de modelo,
  linguagem natural aberta, comportamento de jogadores ou correção factual em
  produção.
- p50/p95 do evaluator medem o processo local em perguntas sintéticas; não são
  p95 de chat, SFTP/RCON, rede, web ao vivo ou Discord.
- Chamadas web são simuladas no golden set. Provedores, DNS, rate limits e
  disponibilidade precisam de monitoramento operacional separado.
- Soak sintético exercita doubles, não substitui soak em infraestrutura real.
- O conteúdo do pack e as medições ao vivo podem mudar após atualização de dados;
  regenere a avaliação ao modificar roteamento, respostas ou a base.
