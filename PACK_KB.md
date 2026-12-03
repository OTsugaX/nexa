# Base de conhecimento do pack (NEXA)

Versão atual: **NEXA 2.0**.

Pack do servidor: **Infinity Legacy II** (NeoForge 1.21.1).
Fonte local: `~/.local/share/PrismLauncher/instances/Infinity Legacy II/minecraft/mods`
(configurável em `NEXA_MODS_LOCAL`).
Servidor: 427 jars, 425 mods indexados, **39.346 itens/blocos/entidades**.

## Arquivos

- `data/remote_meta.json` — modId, nome e descrição de cada jar do servidor.
- `data/pack_kb.json` — índice usado em tempo real por `watch_bot.py`.
- `build_kb.py` — monta o `pack_kb.json` a partir do pack local, filtrado pelos mods do servidor.
- `remote_meta.py` — lê o `mods.toml`/`fabric.mod.json` direto dos jars remotos via SFTP (lento, ~3 min; não vem no pacote).

## Como reconstruir

```bash
cd "$NEXA_HOME"        # ou a pasta onde a NEXA foi instalada
# 1) se os mods do servidor mudaram:
python remote_meta.py
# 2) sempre que o pack local mudar:
python build_kb.py
systemctl --user restart nexa-chat.service
```

O `build_kb.py` lê `data/remote_meta.json` e grava `data/pack_kb.json`.
Ajuste `NEXA_MODS_LOCAL` se o pack não estiver no caminho padrão do PrismLauncher.

## Como a NEXA busca

- Casa nome em **português**, nome em **inglês** e o **id** (`mod:item`).
- Aliases PT/EN: `varinha/wand`, `fornalha/furnace`, `gaveta/drawer`, `lingote/ingot` etc.
- Verbete curado vence fuzzy para termos genéricos (`unobtainium`, `energy core`, `quarry`, `atm star`).
- Casamento por **palavra inteira** (evita `chest` casar com `chestpiece`).
- Se não achar, pede o nome exato do JEI ou o id `mod:item`; não devolve lista de perguntas prontas.
- Desempenho: preparo único ~0,8 s; ~11 ms por busca; cache de 512 consultas.

## Desambiguação por mod (política da 1.2)

- Se a pergunta não cita o mod e o termo existe em **mais de um mod**, a NEXA pergunta
  `de qual mod você está falando?` e lista até 3 candidatos com o nome do mod.
- Isso vale para itens genéricos como `painel solar`, `conversor`, `reator`, `tanque`,
  `cabo`, `aço`, `flux`.
- Se o jogador **cita o mod**, a busca filtra por ele (incluindo addons, ex.:
  `mekanism` também acha `mekanismgenerators`) e não pergunta de novo.
- Se o item não existe no mod citado, ela responde
  `não achei X no <mod>, manda o nome exato do JEI ou o id mod:item`.
- Termos específicos ficam numa lista `ESPECIFICOS` (Time Wand, ATM Star, AE2, DMA…)
  para não perguntar mod à toa.
- O fallback genérico agora sempre pede o mod ou o nome exato do JEI, nunca lista
  perguntas prontas.

## Verbetes curados recentes

- **DMA / Dimensional Matter Assembler** (`ufo:dimensional_matter_assembler`):
  água **não** é coolant. O tanque de coolant só aceita Gelid Cryotheum,
  Stable Coolant, Bose-Einstein Condensate (e Liquid Starlight como utilitário).
  Água vai no tanque de fluido base, só quando a receita pede.
  - Gelid Cryotheum: 1 HU/24 mB, até 1000 mB/tick.
  - Stable Coolant: 50 HU/mB, até 10 mB/tick (exige MK3).
  - Bose-Einstein: 200 HU/mB, até 10 mB/tick.
  - Gelid caseiro: água + 4 Cryotheum Dust = 16.000 mB (ou bootstrap com Blizz Dust).
- Intenções `coolant`, `colant`, `resfriar`, `refrigerar` respondem a tabela de coolants
  do UFO e perguntam qual máquina (DMA, Cryoforge, QMF, Slicer, Stellar Nexus).
- Perguntas de continuação agora podem ter até 120 caracteres (antes 28), então
  "como resfriar dimension matter assembler?" é respondida mesmo sem citar NEXA.

## Discord (alertas e relatórios)

A NEXA publica no Discord por **webhook**, sem bot e sem token:

- Relatório de lag a cada 30 min (mesmo sem ninguém online no servidor).
- Alertas de lag severo e alerta de tendência.
- Avisos de crash (resumo do motivo, dono e o que foi feito).

Como ligar:

1. No Discord: Configurações do servidor → Integrações → Webhooks → Novo webhook,
   escolha o canal e copie a URL.
2. Cole a URL em `$NEXA_HOME/discord_webhook.txt` (uma linha, nada mais).
   O arquivo não vem no pacote; crie com permissão `600` e não versionar nem colar em chat.
3. Teste: `cd "$NEXA_HOME" && .venv/bin/python chat_daemon.py --discord-teste`
4. `systemctl --user restart nexa-chat.service` (o daemon relê o arquivo sozinho).

Avatar do webhook: `assets/nexa_avatar.png` (512x512, 151 KB) ou `assets/nexa_avatar@1024.png`.
Depois de colar a URL, aplique com:

```bash
.venv/bin/python chat_daemon.py --discord-avatar assets/nexa_avatar.png
```

A arte é o SVG `assets/nexa_avatar.svg` (dá para editar cor/texto e re-renderizar com
`rsvg-convert -w 512 -h 512 assets/nexa_avatar.svg -o assets/nexa_avatar.png`).

### @everyone

- **Aviso de crash** e **alerta de lag grave** (TPS < 10) marcam `@everyone`.
- Relatório de 30 min e alerta por culpado **não** marcam (evita dezenas de pings/dia).
- Anúncio manual: `.venv/bin/python chat_daemon.py --discord-anuncio "texto"`.
- O webhook precisa da permissão *Mention @everyone* no canal; sem ela o texto
  aparece, mas sem ping.

Sem o arquivo (ou vazio), o Discord fica desligado e o resto continua igual.
O webhook só publica: não lê mensagens do Discord e não responde lá.

## Comportamento autônomo (modo quieto)

- A NEXA só inicia conversa quando **necessário**: alerta de lag severo (TPS < 16,5 e
  culpado acima de 1 ms) ou relatório periódico. Dicas de item e de base foram
  **desligadas** (`OBSERVADOR_ATIVO = False`) porque repetiam e incomodavam.
- Saudações sem o nome dela não são mais respondidas. `ia` sozinho também não conta
  como chamada (em português é verbo); só `nexa`, `i.a.` ou `ia,`/`ia?`.
- Reconhecimentos curtos (`eu sei`, `ok`, `beleza`, `entendi`) não geram resposta.
- Quem reclamar de repetição recebe uma resposta curta e a NEXA volta ao modo quieto.
- A cada **30 minutos** o daemon roda `polycore lag`, salva
  `relatorios/lag-AAAAMMDD-HHMM.md` com TPS, MSPT, categoria mais pesada, top 3
  culpados e a saída completa, e publica um resumo de 2 linhas no chat **se houver
  alguém online**. Sem jogador online, só grava o arquivo (e manda no Discord, se
  configurado).
- O top 3 identifica jogador por coordenada (`minecraft:player`) e mostra a base
  quando o pico cai dentro de Megabase, Base 2 ou The Beyond.

## Análise de base com Observable

Quando um jogador pedir para analisar a base dele (ex.: "analisa minha base",
"o que está lagando no meu claim"), usar o **Observable** com perfil de 30 s,
não só o `polycore lag`: o Observable dá o custo por bloco/entidade e a
coordenada exata.

- `observable run 30` mede o servidor inteiro; o relatório filtra a área da
  base e mostra custo por chunk, por tipo e por BE individual.
- O upload oficial (`observable.tas.sh`) pode voltar HTTP 500. Fallback usado:
  receptor local + túnel, `observable set uploadURL <url>`, rodar o perfil,
  baixar o JSON e **restaurar** o uploadURL para
  `https://observable.tas.sh/v1/add` no fim.
- Relatório em `relatorios/base-<jogador>-AAAAMMDD-HHMM.md`.
- É só leitura: não editar, teleportar nem remover blocos da base nessa análise.
- Entidades com menos de ~100 ticks são ruído (rate alto medido em 1–15 ticks);
  usar só as de 300+ ticks para concluir.

## Limitações atuais

- Receitas de craft ainda **não** estão indexadas; para "como faço X" a NEXA explica o item
  e manda olhar o JEI. Indexar `data/*/recipe/*.json` é o próximo passo natural.
- Receita/localização de estruturas e loot tables também não estão indexadas.
- Itens de mods client-only não aparecem (o índice é filtrado pelos mods do servidor).

## Busca web (v2.0)

A NEXA não depende só da memória local. Quando o assunto não está no pack, ou quando o
jogador pede explicitamente (`pesquisa na web X`, `busca X`, `procura X`), ela consulta
fontes públicas e responde em 1–2 linhas com a fonte entre parênteses.

Ordem dos provedores:

1. **Modrinth** — mods, versão mais recente e compatibilidade (MC/loader).
2. **SearXNG** — busca geral, se `NEXA_SEARX_URL` estiver configurado.
3. **Brave Search** — busca geral, se `NEXA_BRAVE_KEY` estiver configurado.
4. **Wikipedia** (pt, depois en) — conhecimento geral.
5. **GitHub** — repositórios e issues.
6. **DuckDuckGo HTML** — último recurso; pode pedir captcha e falhar em silêncio.

Regras:

- Cache em `data/cache/web.json`, TTL de 6 h (`NEXA_WEB_CACHE_TTL`).
- Timeout curto (6 s) e limite de resultados (3) para não travar o chat.
- Resultado com fonte e link; sem inventar resposta quando nada volta.
- Sem chave obrigatória. Para busca geral confiável, configure Brave ou SearXNG.
- `NEXA_WEB_AUTO=1` permite busca automática em perguntas que não estão no pack;
  o padrão é `0` e a busca só acontece em pedido explícito ou tema de atualidade.

## Modo dev autônomo (v2.0)

`devmode.py` dá ferramentas de manutenção sem virar shell livre:

```bash
python devmode.py status          # serviço, disco, config (sem segredos)
python devmode.py test            # compileall + unittest
python devmode.py selfcheck       # status + testes + git
python devmode.py read arquivo    # leitura dentro da raiz
python devmode.py write arquivo --from origem --yes   # backup + gravação
python devmode.py run python -m compileall -q .       # allowlist
python devmode.py deploy --yes    # testa e reinicia o serviço
python devmode.py autopilot --yes # reinicia só se o teste passar e o serviço cair
```

Limites:

- Tudo confinado em `NEXA_DEV_ROOT` (default: a raiz do projeto).
- Segredos bloqueados: `discord_webhook.txt`, `config.env`, `sftp.env`, `rcon.env`, chaves.
- Escrita sempre faz backup em `devmode-backups/` e mostra o diff.
- `--yes` é obrigatório para gravar, `git add/commit` e reiniciar.
- Comandos usam allowlist e `shell=False`; `python -c` é bloqueado.
- Reinício exige `NEXA_DEV_ALLOW_RESTART=1`.
- Cada ação vira uma linha JSON em `logs/devmode.log`.

## Configs aplicadas

- `config/justdirethings-server.toml`: `time_wand_max_multiplier` **256 → 8**
  (backup `*.bak-20261202-223526`). **Só vale após Restart do servidor.**
- `config/servercore/config.yml`: `dynamic-settings` deduplicado; simulação limitada a 6
  (piso 5), chunk-tick 2–6, mobcap 30–50% (backup `*.bak-20261202-223650`).
  Recarregado com `/servercore reload` (sem restart).
