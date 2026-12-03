# NEXA Quantum — fase 7: avaliação e entrega

## Resumo executivo

A fase entrega uma avaliação reproduzível e offline do roteamento determinístico
e da classificação de respostas da NEXA. O conjunto tem 59 perguntas sintéticas
em português, cobrindo itens do pack, lag/status, crash, web/atualidade e
social/identidade/fallback. Não contém logs de jogadores ou valores de segredo.
O evaluator substitui estado por doubles sintéticos, bloqueia a busca web real e
registra resultado por pergunta e métricas agregadas.

Esta medição não avalia um modelo de linguagem, qualidade semântica em tráfego
aberto, latência de produção, disponibilidade de provedores ou chamadas ao vivo.
Os resultados web são somente aceitação por um dispatcher falso. Nenhuma
configuração de produção nova foi adicionada.

## Evidência antes/depois

| Medida | Baseline disponível | Fase 7 medida |
|---|---:|---:|
| Perguntas golden | Não havia conjunto operacional equivalente | 59 sintéticas |
| Testes offline | 18 passaram no baseline (Python 3.14.10) | 93 passaram localmente em 10,502 s (Python 3.14.10) |
| Precisão de roteamento no golden set | Não medida | 59/59 (100%) |
| Acurácia funcional de tópico/comportamento | Não medida | 59/59 (100%) |
| Cobertura do roteador | Não medida | 54/59 (91,5254%); cobertura = rota diferente de `unknown` |
| Fallback honesto | Não medido | 3/3 esperados classificados; precisão 100%, recall 100% |
| Latência local p50 / p95 | Não medida | 0,309435 ms / 208,517899 ms |
| Máximo observado | Não medido | 3101,209856 ms (caso sintético `web-ada`) |
| Chamadas web reais durante avaliação | Não aplicável | 0 |

Resultado capturado por `python scripts/evaluate_golden.py` em Python 3.14.10:

```text
mode=offline-deterministic
questions=59
routing=59/59; accuracy=1.000000; coverage=54/59 (0.915254)
behavior=59/59; accuracy=1.000000
honest_fallback=3 expected; 3 classified; precision=1.000000; recall=1.000000
local_latency_ms: mean=68.271248; p50_nearest_rank=0.309435;
                  p95_nearest_rank=208.517899; max=3101.209856
all_cases_passed=true
web=synthetic dispatcher; real provider/network calls=0
```

Latências são uma única execução local por caso e podem variar entre máquinas e
execuções. A amostra inclui roteamento e resposta local, inclusive busca na base
do pack; p50/p95 não são uma promessa operacional nem um limite de latência.
P95 usa método nearest-rank (`ceil(0.95 * N)`). A alta máxima observada é
preservada no relatório, não descartada como outlier.

### Histórico de testes e soak

- O baseline da fase 1 registra 18 testes em Python 3.14.10 e compilação
  concluída. A confirmação de CI da fase 1 limita-se ao que foi reportado para
  aquela fase.
- A fase 6 reportou soak sintético de 1.807,401 s e CI aprovado em Python 3.10 e
  3.12. Este trabalho não repetiu o soak de 30 minutos.
- Handoffs posteriores reportaram contagens de 30, 39, 45, 49, 50, 56, 65, 81
  e 91 testes em diferentes fases. Esses números são históricos e não foram
  reexecutados nem atribuídos aqui a status de CI. CI só é afirmado para as
  fases 1 e 6 com base nos relatórios disponíveis.
- A execução local da fase 7, da suíte completa e da compilação é registrada
  abaixo; isso não implica execução do workflow de CI no GitHub.

Validação local desta revisão:

```text
python -m unittest discover -s tests -v
Ran 93 tests in 10.502s
OK

python -m compileall -q .
exit 0

git diff --check
exit 0
```

O evaluator também passou pelos testes focados e executou os 59 casos com
`all_cases_passed=true`. Não foi repetido o soak de 30 minutos.

## O que o evaluator verifica

Comandos:

```bash
python scripts/evaluate_golden.py
python -m unittest discover -s tests -v
python -m compileall -q .
git diff --check
```

Cada registro inclui texto sintético, categoria, rota e comportamento esperados,
rota/tópico observados, classificação do fallback e tempo local. A precisão de
roteamento compara o nome da intenção com a etiqueta do conjunto. A acurácia
funcional compara tópico e comportamento esperado, incluindo resposta vazia,
fallback honesto e aceitação por dispatcher web sintético. “Fallback honesto”
significa resposta `Nao peguei` ou `Nao achei` sem tópico; precisão/recall aqui
medem somente concordância com os três exemplos rotulados, não garantem que toda
incerteza em produção seja reconhecida.

## Riscos e lacunas residuais

- As perguntas são representativas, mas finitas e escritas para regras atuais;
  100% no conjunto não prova compreensão de linguagem natural nem generalização.
- O evaluator usa a base local de itens para exercitar respostas do pack. Não
  edita `data/pack_kb.json` nem `data/remote_meta.json`; mudanças na base podem
  alterar respostas e latência.
- A cobertura calculada é cobertura de classificação (`route != unknown`), não
  cobertura de funcionalidades ou de todos os intents do produto.
- As perguntas web passam por um dispatcher falso; nenhum p95 web ao vivo é
  medido ou alegado. RCON, SFTP e Discord não são testados por esta avaliação.
- Medidas funcionais determinísticas não são medidas de qualidade de modelo.
- O soak da fase 6 é sintético e não prova estabilidade de uma instalação real.

## Ativação e rollback

O evaluator não precisa ser ativado em produção e não introduz flags de runtime.
Antes de qualquer release, execute os comandos da seção anterior na revisão
candidata. Para operar a NEXA, use a configuração existente descrita no README e
no [runbook](RUNBOOK.md); mantenha busca automática desligada (`NEXA_WEB_AUTO=0`)
até que haja decisão operacional explícita. Não inclua credenciais ou valores
secretos nos artefatos de validação.

Para rollback, pare `nexa-chat.service`, restaure a revisão e o unit anteriores,
preserve configuração/estado/logs locais, execute `systemctl --user daemon-reload`
e inicie somente a instância anterior. Detalhes e troubleshooting:
[runbook](RUNBOOK.md#rollback) e [migração](../MIGRACAO-2.0.md#rollback).
