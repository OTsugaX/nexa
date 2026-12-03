# Migração 1.2 → 2.0

A 2.0 muda os caminhos: estado, KB e cache passam para `data/`, logs para `logs/`,
relatórios para `relatorios/`. O código não tem mais senha nem caminho absoluto.

## Opção A — instalação nova (recomendada)

```bash
# 1) backup do que importa (sem o venv de 100 MB)
tar -czf ~/nexa-backup-$(date +%F-%H%M).tar.gz \
  -C ~ nexa --exclude=nexa/sftpenv --exclude=nexa/__pycache__

# 2) extraia a 2.0 em paralelo, sem parar o serviço antigo
mkdir -p ~/nexa-2.0
tar -xzf nexa-2.0-src.tar.gz -C ~/nexa-2.0 --strip-components=1
cd ~/nexa-2.0
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

# 3) traga segredos e estado (não copie o sftpenv antigo)
cp ~/nexa/discord_webhook.txt .
chmod 600 discord_webhook.txt
cp ~/nexa/.chat_state.json data/
cp ~/nexa/agent_state.json data/
cp ~/nexa/crash_notice.json data/
cp ~/nexa/pack_kb.json data/
cp ~/nexa/remote_meta.json data/
```

Crie `rcon.env` com os dados que estavam no topo do `watch_bot.py` antigo:

```bash
cat > rcon.env <<'EOF'
NEXA_RCON_HOST=SEU_HOST
NEXA_RCON_PORT=SEU_PORTO
NEXA_RCON_PASS=SUA_SENHA
EOF
chmod 600 rcon.env
```

SFTP: as credenciais do FileZilla não são importadas automaticamente. Copie host,
porta, usuário e senha do site para `sftp.env` (a partir de `sftp.env.example`) ou
configure as variáveis `NEXA_SFTP_HOST`, `NEXA_SFTP_PORT`, `NEXA_SFTP_USER` e
`NEXA_SFTP_PASS` no ambiente. Proteja o arquivo com `chmod 600 sftp.env`.

Teste antes de trocar o serviço:

```bash
python devmode.py test
python devmode.py status
python rcon.py "list"
python web.py "jei versao"
```

Atualize o unit (`~/.config/systemd/user/nexa-chat.service`) para apontar para a nova
pasta e reinicie:

```bash
systemctl --user stop nexa-chat.service
# edite WorkingDirectory/ExecStart/NEXA_HOME para ~/nexa-2.0
systemctl --user daemon-reload
systemctl --user start nexa-chat.service
systemctl --user status nexa-chat.service
```

O `stop` do serviço antigo é obrigatório: dois daemons ao mesmo tempo respondem em
duplicidade no chat.

## Opção B — sobrepor na pasta atual

Mantenha `~/nexa` como `NEXA_HOME`, mas mova os arquivos para os novos lugares antes
de subir o código:

```bash
cd ~/nexa
mkdir -p data logs assets
git init 2>/dev/null || true          # opcional, para diff/rollback
mv pack_kb.json remote_meta.json .chat_state.json agent_state.json crash_notice.json data/
mv chat_replies.log chat_mentions.log chat_live.log logs/ 2>/dev/null || true
mv nexa_avatar*.png nexa_avatar.svg assets/ 2>/dev/null || true
```

Depois copie os `.py`, `README.md`, `PACK_KB.md`, `tests/`, `scripts/` e `systemd/` da
2.0 por cima e siga os testes da Opção A. O `sftpenv/` pode continuar sendo usado
como interpretador (tem `paramiko`), mas o ideal é criar `.venv`.

## Rollback

```bash
systemctl --user stop nexa-chat.service
# restaure o unit antigo e a pasta antiga (o backup do passo 1)
tar -xzf ~/nexa-backup-AAAAMMDD-HHMM.tar.gz -C ~
systemctl --user daemon-reload
systemctl --user start nexa-chat.service
```

Para validar uma revisão antes da ativação, execute a suíte offline e a avaliação
golden (`python -m unittest discover -s tests -v` e
`python scripts/evaluate_golden.py`). A avaliação não conecta a SFTP, RCON, web ou
Discord e não substitui uma validação operacional controlada. Consulte
[`QUANTUM/RUNBOOK.md`](QUANTUM/RUNBOOK.md) para ativação, monitoramento,
troubleshooting e rollback detalhados. Preserve os arquivos de configuração e
estado local ao trocar a versão; nunca mantenha dois daemons ativos ao mesmo
tempo.

## Checklist pós-migração

- [ ] `python devmode.py test` sem falhas.
- [ ] `python rcon.py "list"` responde.
- [ ] Chat responde a uma menção (`NEXA status`) em ~2 s.
- [ ] `heartbeat` atualiza; `scripts/health.sh` retorna `ok`.
- [ ] Relatório de 30 min aparece em `relatorios/`.
- [ ] Discord de teste publicado (`--discord-teste`), se configurado.
- [ ] Nenhum segredo em `git status` / no tar.
