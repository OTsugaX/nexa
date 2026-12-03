# Diagnóstico NEXA 1.2 — 02/12/2026 ~23:53 (horário remoto)

Amostra Polycore: 30 s, 469 ticks, 20.838 entidades/block entities, pior tick 90 ms.
**Resultado: 58,1 ms/tick = 15,6 TPS** (faixa das amostras: 15,6–16,8 TPS).
Causa principal: **block entities (30,9 ms/tick)**.

## Top 1 — Megabase Overworld (X≈-21432 / Z≈-12952)
- 3 chunks, **663 block entities**, **6,37 ms/tick**.
- Dentro: 9 fornalhas `ironfurnaces:unobtainium_furnace` (2,17 ms),
  7 `justdirethings:clickert2` (1,14 ms), 351 ender gates (0,79 ms),
  26 laser drills (0,77 ms).
- Fonte isolada mais cara: fornalha em `-21431 83 -12955` = **0,983 ms**.
- Player tick em `-21418 67 -12977` = **1,169 ms** (jogador parado na base).

## Top 2 — The Beyond (dimensão)
- **4,42 ms/tick**.
- Chunk 2,0 com **2.295 BEs**; complexo Mekanism com **6.194 BEs** de reator
  (1,42 ms diretos).

## Top 3 — Base 2 do CRISSBOY_
- 2 chunks, **158 BEs**, **2,17 ms/tick**.
- 97 soul surges (1,69 ms); player tick 0,94 ms.

## Bônus
- **295 painéis solares** (152 SolarFlux + 143 Eclipse) = **3,27 ms** — tipo de bloco
  mais caro do servidor.
- Wither vivo em `-21426 77 -12979` = 0,24 ms.

## Aviso publicado
Se o padrão se mantiver, a NEXA vai **interceptar para melhora geral** assim que a
autonomia de player entrar: reduzir fornalha/clicker/ender gate, espalhar o The Beyond
e desligar o que estiver ocioso.
