# NEXA 2.0 — changelog

## Resumo

A 2.0 tira a NEXA de "bot preso ao servidor de origem" e a torna um pacote portátil:
configuração por ambiente, busca web com fallback e modo dev com limites. O
comportamento no jogo continua o mesmo (chat, TPS, lag, relatórios, Discord).

## Adicionado

- **`config.py`**: raiz, dados, logs, relatórios e segredos vêm de `NEXA_*` ou de
  `config.env` / `rcon.env` / `sftp.env`. Variável de ambiente vence arquivo.
- **`web.py`**: busca web com cache de 6 h e fallback ordenado:
  Modrinth → SearXNG → Brave → Wikipedia → GitHub → DuckDuckGo.
  - Modrinth responde versão mais recente e compatibilidade de MC/loader.
  - Wikipedia limpa prefixos ("quem foi", "o que é") antes de buscar.
  - Cache não grava falha de provedor (evita "não achei" por 6 h).
  - Timeout curto e limite de resultados para não segurar o chat.
- **`devmode.py`**: status, selfcheck, testes, leitura/escrita com backup,
  allowlist de comandos e autopilot.
  - Sandbox em `NEXA_DEV_ROOT`, bloqueio de segredos e path traversal.
  - Escrita em dry-run por padrão; `--yes` grava e faz backup em `devmode-backups/`.
  - `systemctl restart` exige `--yes` e `NEXA_DEV_ALLOW_RESTART=1`.
  - `python -c` e metacaracteres de shell bloqueados.
- **Testes**: `tests/test_web.py` e `tests/test_devmode.py` (13 casos).
- **Pacote**: `README.md`, `requirements.txt`, `.gitignore`, exemplos de `.env`,
  unit systemd com caminhos relativos ao home e `assets/`.

## Mudado

- `watch_bot.py` e `chat_daemon.py` não têm mais caminho absoluto nem senha.
- `VERSAO` passou de `1.2` para `2.0`.
- `rcon.py` lê host/porta/senha de `config.py`.
- `build_kb.py` grava em `data/pack_kb.json` e lê `data/remote_meta.json`.
- Perguntas de versão/atualidade vão para a web antes do fuzzy do pack.
- `jei versao` não cai mais em "qual o seu nome"; identidade só reconhece
  "sua versão"/"versão da NEXA".
- `quem foi Einstein?` não é mais confundido com "quem foi o culpado do lag".
- Avatar e webhook agora apontam para `assets/` e `discord_webhook.txt` na raiz.

## Segurança

- Removidos do pacote: `sftpenv/`, `discord_webhook.txt`, credenciais do FileZilla,
  logs, estado, PIDs, `__pycache__` e relatórios antigos de produção.
- Nenhuma senha RCON ou URL de webhook no código, nos docs ou no tar.
- A única ação destrutiva autorizada continua sendo a interceptação de lag,
  sempre com aviso no chat antes.

## Compatibilidade

- Python 3.10+ e `paramiko`.
- `pack_kb.json` da 1.2 é compatível; não precisa reconstruir para subir a 2.0.
- Para busca geral confiável, configure `NEXA_BRAVE_KEY` ou `NEXA_SEARX_URL`.
  Sem isso, a NEXA usa Modrinth/Wikipedia/GitHub e avisa quando não há provedor.

## Fase 7 — avaliação e operação

- Adicionado `tests/golden_questions.json`, com 59 perguntas sintéticas em
  português, e `scripts/evaluate_golden.py` para avaliar rota, tópico/comportamento,
  cobertura, fallback honesto e latência local p50/p95.
- A busca da avaliação usa apenas um dispatcher falso. Estado do jogador também é
  substituído por dados sintéticos; a chamada de rede web é bloqueada.
- O relatório `docs/QUANTUM/RELATORIO.md` registra os resultados medidos desta
  revisão, evidências anteriores, limites, ativação e rollback.
- `docs/QUANTUM/RUNBOOK.md` descreve operação segura e diagnóstico. Nenhuma
  configuração de produção nova foi introduzida por esta fase.
- As medidas locais e determinísticas não representam qualidade de modelo,
  latência de produção, disponibilidade de provedores ou tráfego real.
