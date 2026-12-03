# Diagnóstico do crash-loop — 03/12/2026

## Resumo
O servidor caiu 8 vezes entre 07:11 e 09:52 (horário do servidor). Duas causas
distintas, ambas na mesma farm da Megabase.

## Causa 1 — enxurrada de itens no chão (6 crashes)
`crash-2026-12-03_07.11.09`, `07.15.48`, `07.36.37`, `08.44.48`, `08.47.55`,
`08.51.04` — todos `Watching Server`.

Pilha principal:

```
ItemEntity.tick
  -> CollisionGetter.noCollision
  -> Level.getEntities
  -> EntitySectionStorage.getEntities
```

O crash report de 08:51 registrava **7.058 entidades `minecraft:item`** no
overworld (e o número continuou subindo). O tick travava varrendo as seções de
entidades para resolver colisão de item.

Na hora da intervenção havia **46.944 itens** no overworld, praticamente todos
no raio de 24 blocos da farm (-21440 63 -12998).

Origem: o clicker T2 em `-21435 64 -12998` (scythe supremium, `tickspeed: 2`,
raio 4x4) colhia as plantações de Mystical Agriculture e jogava a essência no
chão. O coletor avançado era o único destino desses itens; com a saída cheia
(báu dimensional de OPsyrnnO, canal 7) a farm passou a acumular tudo no chão.

## Causa 2 — collector travando o tick (crash de 09:52)
`crash-2026-12-03_09.52.04` — `Watching Server`.

```
CollectorBlockEntity.update(CollectorBlockEntity.java:84)
  -> ItemStack.copy
  -> owo DerivedComponentMap.derive
  -> PatchedDataComponentMap.restorePatch
  -> AbstractReference2ObjectMap.putAll
```

O coletor copiava o ItemStack para inserir na saída e travou na cópia dos data
components (mod owo). Watchdog matou o servidor.

## Ações executadas
1. Aviso público enviado (ninguém online no momento).
2. `setblock -21440 66 -12998 air destroy` — coletor avançado removido.
3. `setblock -21435 64 -12998 air destroy` — clicker T2 removido (parou a
   geração de itens).
4. `kill @e[type=minecraft:item,...distance=..64]` — **47.664 itens** limpos.
5. Contagem após limpeza: **0** itens no mundo e **0** no raio da farm.

Observação: o kill também removeu os drops do coletor e do clicker (bloco +
scythe). Podem ser devolvidos com `/give` se o dono pedir.

## Resultado
| Métrica | Antes | Depois |
|---|---|---|
| TPS | 3,2–4,3 | **20,0** |
| ms/tick | 160–385 | **25,8** |
| Entidades | 34–82 ms | **1,0 ms** |
| Block entities | 88–118 ms | **12,5 ms** |
| Itens no mundo | 46.944 | **0** |

## Dono / terreno
- Chunk `[-1340, -813]`: dono **cudearara**, force-loaded.
- Farm na Megabase, saída antiga: báu dimensional de **OPsyrnnO** (canal 7).

## Recomendação ao dono
Não religar o clicker sem uma coleta de verdade (funil + armazenamento grande,
AE2, ou collector com saída que não encha). O padrão que causou o crash foi
colher sem destino para os itens.

## Prevenção
- Aviso de crash fica em `crash_notice.json` e é entregue ao primeiro jogador
  que entrar (`entregar_aviso_crash`), uma vez por jogador.
- O relatório de lag de 30 min continua ativo e mostra `minecraft:item` no topo
  quando houver enxurrada.
