# NEXA Quantum — baseline de auditoria

## Escopo

Auditoria inicial da NEXA 2.0 e baseline executado em 2026-12-03. Foram lidos
`README.md`, `PACK_KB.md`, `docs/CHANGELOG-2.0.md`, `docs/MIGRACAO-2.0.md`,
`config.py`, `watch_bot.py`, `chat_daemon.py`, `web.py`, `devmode.py` e os
testes existentes. Nenhuma conexao SFTP/RCON, chamada real a provedor web ou
publicacao no Discord foi feita.

## Baseline reproduzivel

Ambiente observado: Python 3.14.10.

| Comando | Resultado |
|---|---|
| `python -m compileall -q .` | sucesso, exit 0 |
| `python -m unittest discover -s tests -v` | 18 testes passaram, 0 falharam (0,166 s) |

O baseline confirma compilacao e os testes atuais de busca local, formacao de
respostas, cache web e modo dev. Ainda nao mede latencia p95, startup ou
comportamento adversarial e nao substitui testes de contrato das integracoes.

## Achados iniciais

1. **Alto — busca web pode bloquear o loop do daemon.** `pensar()` chama a busca
   web de forma sincrona; `web.py` pode esperar no limitador e consultar varios
   provedores em sequencia. Timeout por requisicao nao limita a latencia total
   da mensagem.
2. **Alto — SSRF sem validacao completa.** O endpoint SearXNG e configuravel e
   a camada HTTP usa redirecionamentos do `urllib` sem validar destino/IP
   privado. Nao ha teste que prove bloqueio de localhost, redes privadas ou
   redirecionamentos para esses destinos.
3. **Alto — sandbox dev protege o destino, mas nao todos os componentes do
   caminho.** `_caminho()` verifica o nome final e a raiz resolvida, mas permite
   nomes internos como `.git/config`; isso pode expor metadados ou permitir
   escrita em arquivos internos do Git.
4. **Médio — resiliência de rede parcial.** O daemon reconecta SFTP, mas usa
   espera fixa de 3 s, sem backoff/jitter. A busca web e os relatórios executam
   chamadas de rede no loop principal; nem todas as exceções de provedores
   ficam observáveis.
5. **Médio — limites e idempotência incompletos.** Há deduplicação curta por
   jogador/mensagem, rate limit por jogador e gravação atômica no estado do
   daemon. O consumo de novas linhas pode crescer sem limite, o estado legado
   em `watch_bot.py` não é gravado atomicamente e corrupção do estado é
   descartada sem quarentena/recuperação auditável.
6. **Médio — observabilidade e segurança de logs.** Há logs textuais locais,
   mas não um esquema JSON consistente nem métricas por provedor. Algumas
   exceções são registradas diretamente; a redação de valores sensíveis não
   tem teste de contrato.
7. **Cobertura ausente.** Os 18 testes não cobrem respostas HTTP 429/500,
   timeout, redirects/SSRF, conteúdo web hostil, segredo em logs, mensagens
   gigantes, log rotacionado/inválido, reconexão SFTP/RCON ou soak test.

## Escopo do primeiro CI

O workflow executa somente compilação e a suíte offline existente em push e
pull request. Integrações reais permanecem fora do CI; os próximos PRs devem
adicionar mocks antes de testar comportamento de rede.

## Critérios de comparação

Os números de latência e startup continuam **não medidos**. Não considerar
metas de desempenho, proteção SSRF, recuperação de estado ou tratamento de
falhas atendidos até haver testes específicos com evidências.
