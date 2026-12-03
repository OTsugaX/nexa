#!/usr/bin/env python3
"""Daemon de chat: le o log do servidor a cada 2s e responde mencoes na hora.

- mantem 1 conexao SFTP aberta (reconecta se cair)
- grava todo o chat em logs/chat_live.log (leitura instantanea)
- responde via RCON em ~2s, em publico, mencionando o jogador
"""
import base64
import json
import os
import random
import re
import socket
import struct
import sys
import time
from queue import Empty, Full, Queue
import urllib.error
import urllib.request

import config
from observability import JsonLogger, METRICS, redact_text
import web
import watch_bot as wb  # reaproveita respostas, posicao e rcon
from nexa_core import PlayerContextStore, authorize_action

LOG = "logs/latest.log"
CHAT_LIVE = config.CHAT_LIVE
REPLY_LOG = config.REPLY_LOG
MENTION_LOG = config.MENTION_LOG
PIDFILE = config.PIDFILE
STATE_FILE = config.AGENT_STATE
HEARTBEAT = config.HEARTBEAT
OUT_FILE = config.OUT_FILE
REL_DIR = str(config.REL_DIR)
REL_INTERVALO = 1800
CRASH_NOTICE = config.CRASH_NOTICE
DISCORD_WEBHOOK = config.DISCORD_WEBHOOK
BOAS_VINDAS_ATIVO = False

POLL = 2.0
COOLDOWN = 1.5
LOG_READ_LIMIT = 256_000
LOG_LINE_LIMIT = 64_000
SFTP_RECONNECT_BASE = 1.0
SFTP_RECONNECT_MAX = 60.0
CHAT_RE = wb.CHAT_RE
IA_RE = wb.IA_RE
LOG_WRITER = JsonLogger(OUT_FILE)


def log(msg, *, player=None, latency_ms=None, result="info", **details):
    return LOG_WRITER.write(
        msg, player=player, latency_ms=latency_ms, result=result, **details
    )


# ---------------------------------------------------------------- discord (webhook)
_discord_cache = {"url": None, "mtime": None}
_discord_ultimo_erro = [0.0]


def discord_url():
    """Le a URL do webhook em arquivo separado (600). Vazio/ausente = desligado."""
    try:
        st = os.stat(DISCORD_WEBHOOK)
    except OSError:
        return None
    if _discord_cache["url"] is None or st.st_mtime != _discord_cache["mtime"]:
        try:
            with open(DISCORD_WEBHOOK, encoding="utf-8") as f:
                url = f.read().strip()
        except OSError:
            return None
        _discord_cache["url"] = url or None
        _discord_cache["mtime"] = st.st_mtime
    return _discord_cache["url"]


def discord_enviar(texto, titulo=None, anuncio=False):
    """Publica um aviso no Discord. Nunca levanta excecao e nunca loga a URL.

    anuncio=True marca @everyone (avisos de crash e anuncios manuais).
    """
    url = discord_url()
    if not url:
        return False
    texto = (texto or "").strip()
    if not texto:
        return False
    if titulo:
        texto = f"**{titulo}**\n{texto}"
    if anuncio and "@everyone" not in texto:
        texto = "@everyone\n" + texto
    if len(texto) > 1900:
        texto = texto[:1897] + "..."

    payload = json.dumps(
        {
            "content": texto,
            "allowed_mentions": {"parse": ["everyone"] if anuncio else []},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "NEXA/1.2"},
    )
    for tentativa in range(2):
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return 200 <= r.status < 300
        except urllib.error.HTTPError as e:
            if e.code == 429 and tentativa == 0:
                try:
                    espera = float(json.loads(e.read().decode("utf-8")).get("retry_after", 1))
                except Exception:
                    espera = 1.0
                time.sleep(min(5.0, max(0.5, espera)))
                continue
            if time.time() - _discord_ultimo_erro[0] > 600:
                _discord_ultimo_erro[0] = time.time()
                log(f"discord: falha HTTP {e.code}")
            return False
        except Exception as e:
            if time.time() - _discord_ultimo_erro[0] > 600:
                _discord_ultimo_erro[0] = time.time()
                log(f"discord: falha ({type(e).__name__}: {e})")
            return False
    return False


def connect():
    import paramiko

    host, porta, usuario, senha = config.sftp_credenciais()
    sock = socket.create_connection((host, porta), timeout=15)
    tr = paramiko.Transport(sock)
    tr.banner_timeout = 15
    tr.connect(username=usuario, password=senha)
    tr.set_keepalive(30)
    return paramiko.SFTPClient.from_transport(tr), tr


class ReconnectBackoff:
    """Bounded exponential reconnect delay with injectable full jitter."""

    def __init__(self, base=SFTP_RECONNECT_BASE, maximum=SFTP_RECONNECT_MAX, jitter=None):
        self.base = base
        self.maximum = maximum
        self._jitter = jitter or random.uniform
        self.attempt = 0

    def reset(self):
        self.attempt = 0

    def next_delay(self):
        ceiling = self.base
        for _ in range(self.attempt):
            ceiling = min(self.maximum, ceiling * 2)
            if ceiling >= self.maximum:
                break
        self.attempt += 1
        return max(0.0, min(ceiling, float(self._jitter(0.0, ceiling))))


def read_log_chunk(
    sf, offset, pending=b"", discarding_line=False, limit=LOG_READ_LIMIT
):
    """Read a bounded chunk, dropping oversized lines and retaining only short tails."""
    limit = min(LOG_READ_LIMIT, max(1, int(limit)))
    size = sf.stat(LOG).st_size
    if size < offset:
        offset = 0
        pending = b""
        discarding_line = False
    if size == offset:
        return [], offset, pending, discarding_line

    with sf.open(LOG, "rb") as f:
        f.seek(offset)
        raw = f.read(min(size - offset, limit))
    offset += len(raw)
    lines = []
    segments = raw.split(b"\n")
    for index, segment in enumerate(segments):
        complete = index < len(segments) - 1
        if discarding_line:
            if complete:
                discarding_line = False
            continue

        line = pending + segment
        pending = b""
        if len(line) > LOG_LINE_LIMIT:
            discarding_line = not complete
        elif complete:
            lines.append(line.removesuffix(b"\r").decode("utf-8", "replace"))
        else:
            pending = line

    return lines, offset, pending, discarding_line


def append_live(jogador, msg, stamp):
    if os.path.exists(CHAT_LIVE) and os.path.getsize(CHAT_LIVE) > 2_000_000:
        os.replace(CHAT_LIVE, CHAT_LIVE + ".old")
    with open(CHAT_LIVE, "a", encoding="utf-8") as f:
        f.write(f"{redact_text(stamp)}\t{redact_text(jogador)}\t{redact_text(msg)}\n")



def backfill(sf, size):
    """Grava as ultimas mensagens no chat_live (sem responder)."""
    inicio = max(0, size - LOG_READ_LIMIT)
    with sf.open(LOG, "rb") as f:
        f.seek(inicio)
        raw = f.read(min(size - inicio, LOG_READ_LIMIT))
    n = 0
    for linha in raw.decode("utf-8", "replace").splitlines():
        m = CHAT_RE.match(linha)
        if not m:
            continue
        stamp = linha[1:20]
        append_live(m.group(1), m.group(2), stamp)
        n += 1
    log(f"backfill: {n} mensagens")



# ---------------------------------------------------------------- monitor proativo
RECS = {
    "powah:ender_gate": (
        "Ender gate demais",
        "cada par e uma conexao e cada ponta e um block entity. Troca por Flux Networks: "
        "1 rede wireless no lugar de centenas de blocos"),
    "justdirethings:clickert2": (
        "Clicker acelerando bloco",
        "clicker em fornalha com auto-IO vira loop de tick; foi isso que derrubou o "
        "servidor duas vezes. Desliga um dos dois"),
    "industrialforegoing:laser_drill": (
        "Laser drill ocioso",
        "drill sem minerio continua tickando. Desliga quando nao estiver produzindo"),
    "industrialforegoingsouls:soul_surge": (
        "Soul surge",
        "cada unidade e barata, mas 97 juntas somam ~1,8 ms. Consolida em menos maquinas"),
    "ironfurnaces:unobtainium_furnace": (
        "Fornalha unobtainium com auto-IO",
        "fornalha + auto-IO + aceleracao = tick de 60s. Nunca deixa time wand perto"),
    "pipez:item_pipe": (
        "Pipez",
        "muitos pipes com upgrade de velocidade pesam. Junta em menos rotas"),
}

TOP_RE = re.compile(
    r"^\s*\d+\.\s+([\d.]+) ms\s+(?:(?:block entity|entity)\s+)?(\S+)\s+at\s+(\S+)\s+"
    r"(-?\d+)\s+(-?\d+)\s+(-?\d+)",
    re.MULTILINE,
)
TPS_RE = re.compile(r"([\d.]+) TPS")
WORST_RE = re.compile(r"\(worst ([\d.]+) ms\)")
CAT_RE = re.compile(r"^\s{2}(.+?)\s{2,}([\d.]+) ms\s*$", re.MULTILINE)
LIST_RE = re.compile(r"online:\s*(.+)$")
alertados = {}
ultimo_alerta = [0.0]
ESTATISTICAS = {"respostas": 0, "alertas": 0, "desde": time.time()}
TPS_HISTORY = []
ULTIMA_QUEDA = [0.0]
SILENCIO = set()
JOIN_RE = re.compile(
    r"\[net\.minecraft\.server\.MinecraftServer/\]:\s+([A-Za-z0-9_]{2,16}) joined the game"
)
LEAVE_RE = re.compile(
    r"\[net\.minecraft\.server\.MinecraftServer/\]:\s+([A-Za-z0-9_]{2,16}) left the game"
)
BOAS_VINDAS = {
    "opsyrnno": (
        "chegou o chefe. Bem-vindo, OpsyrnnO. Sou a NEXA 1.2: leio o chat e o TPS em tempo real. "
        "O server ta oscilando entre 12 e 15 TPS, entao entra devagar. Se quiser diagnostico "
        "da tua base ou do server, so chamar. E nada de Time Wand em fornalha, o watchdog "
        "nao perdoa. kkkk"
    ),
}
BOAS_VINDAS_GENERICA = (
    "salve, {nome}. Bem-vindo. Sou a NEXA 1.2. Se precisar de dica de lag, farm, energia ou "
    "storage, me chama que eu meco antes de voce quebrar o server. kkkk"
)


def jogador_perto(dim, x, y, z, limite=64):
    try:
        saida = wb.rcon("list")
        m = LIST_RE.search(saida)
        if not m:
            return None
        nomes = [n.strip() for n in m.group(1).split(",") if n.strip()]
        melhor, melhor_d = None, limite
        for nome in nomes:
            pos = wb.posicao(nome)
            if not pos:
                continue
            d, px, py, pz = pos
            if d != dim:
                continue
            dist = ((px - x) ** 2 + (py - y) ** 2 + (pz - z) ** 2) ** 0.5
            if dist < melhor_d:
                melhor, melhor_d = nome, dist
        return melhor
    except Exception:
        return None


def monitor():
    global TPS_HISTORY
    agora = time.time()
    try:
        saida = wb.rcon("polycore lag")
    except Exception as e:
        log(f"monitor: falha rcon ({e})")
        return

    m = TPS_RE.search(saida)
    mm = re.search(r"([\d.]+) ms per tick", saida)
    parsed_tps = parsed_ms = None
    try:
        if m:
            parsed_tps = float(m.group(1))
        if mm:
            parsed_ms = float(mm.group(1))
    except ValueError:
        parsed_tps = parsed_ms = None
    tps = parsed_tps if parsed_tps is not None else 20.0
    ms = parsed_ms if parsed_ms is not None else 0.0
    if parsed_tps is not None and parsed_ms is not None:
        METRICS.set_server_metrics(parsed_tps, parsed_ms)
    else:
        METRICS.set_server_metrics(None, None)
    wb.LAST_TPS = tps

    tops = []
    for mt in TOP_RE.finditer(saida):
        ms_t, nome, dim, x, y, z = mt.groups()
        tops.append((nome, float(ms_t), dim, int(x), int(y), int(z)))
    top = tops[0] if tops and tops[0][1] >= 0.5 else None
    wb.LAST_STATUS = {"tps": tps, "ms": ms, "top": top, "ts": agora}

    TPS_HISTORY.append([int(agora), round(tps, 2), round(ms, 1)])
    TPS_HISTORY = TPS_HISTORY[-120:]
    if len(TPS_HISTORY) >= 2:
        recentes = [x[1] for x in TPS_HISTORY[-10:]]
        wb.LAST_STATUS["media"] = round(sum(recentes) / len(recentes), 1)
        wb.LAST_STATUS["delta"] = round(tps - recentes[0], 1)

    liberado = agora - ultimo_alerta[0] >= 900  # no maximo 1 alerta a cada 15 min

    # tendencia: server engasgando feio
    if liberado and tps < 10 and agora - ULTIMA_QUEDA[0] > 900:
        texto = (f"alerta: TPS em {tps:.1f} ({ms:.0f} ms/tick). O server ta engasgando. "
                 f"Segura farm, clicker e time wand ate eu achar o pico.")
        try:
            wb.rcon(
                'tellraw @a ["",{"text":"[' + wb.BOT_NAME + '] ","color":"red","bold":true},'
                '{"text":' + json.dumps(texto) + ',"color":"gray"}]',
                authorization=authorize_action("alerta proativo de lag"),
            )
            ULTIMA_QUEDA[0] = agora
            ultimo_alerta[0] = agora
            ESTATISTICAS["alertas"] += 1
            log(f"alerta de tendencia: {tps:.1f} TPS")
            discord_enviar(texto, "Alerta de lag", anuncio=True)
        except Exception as e:
            log(f"monitor: erro no alerta de tendencia ({e})")
        return

    if tps >= 16.5 or not liberado:
        return

    for nome, ms_t, dim, x, y, z in tops:
        if ms_t < 1.0:
            break
        if nome == "minecraft:player":
            continue  # relatorio cobre jogador; alerta proativo nao acusa pessoa
        if nome not in RECS:
            continue
        chave = (nome, str(x), str(z))
        if chave in alertados and agora - alertados[chave] < 10800:
            continue

        titulo, dica = RECS[nome]
        alvo = jogador_perto(dim, x, y, z)
        if alvo and alvo.lower() in SILENCIO:
            alvo = None
        texto = (f"{titulo} em {dim} {x} {y} {z} ({ms_t} ms/tick). {dica}.")
        try:
            if alvo:
                wb.responder(
                    alvo,
                    texto,
                    authorization=authorize_action("aviso proativo de lag"),
                )
            else:
                wb.rcon(
                    'tellraw @a ["",{"text":"[' + wb.BOT_NAME + '] ","color":"aqua","bold":true},'
                    '{"text":' + json.dumps(texto) + ',"color":"gray"}]',
                    authorization=authorize_action("aviso proativo de lag"),
                )
            alertados[chave] = agora
            ultimo_alerta[0] = agora
            ESTATISTICAS["alertas"] += 1
            log(f"alerta proativo: {nome} {x} {z} -> {alvo}")
            discord_enviar(texto, "Alerta de lag")
        except Exception as e:
            log(f"monitor: erro ao responder ({e})")
        break


# ---------------------------------------------------------------- observador de acoes
ITENS_DICA = {
    "justdirethings:time_wand": (
        "fornalha com auto-IO + time wand = tick de 60s. Usa em bloco isolado, com o dono olhando"),
    "justdynathings:advanced_time_wand": (
        "mesma regra da comum: nada de auto-IO, nada de fornalha. O server ja caiu duas vezes por isso"),
    "powah:ender_gate": (
        "cada par sao 2 block entities. Flux Networks resolve com 2 points no lugar de centenas de blocos"),
    "pipez:item_pipe": (
        "muitos pipes com upgrade de velocidade pesam. Junta em menos rotas"),
    "pipez:fluid_pipe": (
        "mesma regra: menos rota e menos block entity"),
    "create:schematicannon": (
        "imprime a 1 bloco/tick. Nao tenta 291 mil blocos com 6 online"),
    "create:schematic": (
        "confere polvora e chunk carregado. Schematic grande leva horas"),
    "functionalstorage:drawer_controller": (
        "auto-IO + time wand foi exatamente o crash de 29/11"),
    "ironfurnaces:unobtainium_furnace": (
        "sem time wand e sem auto-IO em loop, pelo amor"),
}

observado = {}
OBS_INTERVALO = 300
OBSERVADOR_ATIVO = False  # dicas de item/base foram desligadas: repetiam e incomodavam


def item_na_mao(nome):
    return wb.item_na_mao(nome)


def observar(dry_run=False):
    """Dica proativa desligada por padrao (OBSERVADOR_ATIVO=False).

    O relatorio de 30 min e os alertas de lag severo cobrem o necessario sem
    repetir dica de base/item no chat.
    """
    if not OBSERVADOR_ATIVO:
        return []
    agora = time.time()
    tps = wb.LAST_STATUS.get("tps", wb.LAST_TPS)
    if tps >= 18.5 or agora - ultimo_alerta[0] < 1800:
        return []
    try:
        nomes = wb.list_online()
    except Exception as e:
        log(f"observar: list falhou ({e})")
        return []

    candidatos = []  # (prioridade, nome, texto, chave)
    for nome in nomes:
        if nome.lower() in SILENCIO:
            continue
        try:
            item = item_na_mao(nome)
        except Exception:
            item = None
        if item not in ITENS_DICA:
            continue
        chave = (nome, "item:" + item)
        if agora - observado.get(chave, 0) <= 21600:  # 6h por jogador/item
            continue
        apelido = item.split(":")[-1].replace("_", " ")
        dica = ITENS_DICA[item]
        dica = dica[0].upper() + dica[1:]
        candidatos.append(
            (0, nome, f"vi que voce esta com {apelido} na mao. {dica}.", chave)
        )

    if not candidatos:
        return []

    candidatos.sort(key=lambda c: c[0])
    prioridade, nome, texto, chave = candidatos[0]
    if dry_run:
        log(f"[dry] observador: {nome} -> {texto[:70]}")
        return [("dry", nome, texto)]
    try:
        wb.responder(
            nome,
            texto,
            authorization=authorize_action("aviso proativo ao jogador"),
        )
        observado[chave] = agora
        ultimo_alerta[0] = agora
        ESTATISTICAS["alertas"] += 1
        log(f"observador: {nome} -> {texto[:60]}")
        return [(nome, texto)]
    except Exception as e:
        log(f"observador: erro ao responder ({e})")
        return []


# ---------------------------------------------------------------- relatorio de 30 min
def _dim_nome(dim):
    nome = wb.DIM_NOMES.get(dim)
    if nome:
        return nome
    if ":" not in dim:
        return wb.DIM_NOMES.get("minecraft:" + dim, dim)
    return dim


def _quem_no_top(dim_nome, x, y, z, raio=24):
    """Identifica o jogador dono de um pico 'minecraft:player' pelas coordenadas."""
    for jogador in wb.list_online():
        pos = wb.posicao(jogador)
        if not pos:
            continue
        d, px, py, pz = pos
        if d != dim_nome:
            continue
        if abs(px - x) <= raio and abs(py - y) <= raio and abs(pz - z) <= raio:
            return jogador
    return None


def _rotulo_top(nome, dim, x, y, z, curto=False):
    dim_nome = _dim_nome(dim)
    if nome == "minecraft:player":
        quem = _quem_no_top(dim_nome, x, y, z)
        rot = f"jogador {quem}" if quem else "jogador"
    else:
        rot = wb._apelido(nome)
        rot = rot[0].upper() + rot[1:]
    base = wb._base_perto(dim_nome, x, y, z)
    local = dim_nome
    if base and base[0] != dim_nome:
        local = f"{dim_nome}/{base[0]}"
    if curto:
        return f"{rot} @ {local}"
    return f"{rot} @ {local} {x} {y} {z}"


def tellraw_publico(texto, cor="gray", espelhar=True):
    wb.rcon(
        'tellraw @a ["",{"text":"[' + wb.BOT_NAME + '] ","color":"aqua","bold":true},'
        '{"text":' + json.dumps(texto) + ',"color":"' + cor + '"}]',
        authorization=authorize_action("publicacao do daemon"),
    )
    if espelhar:
        discord_enviar(texto)


def relatorio(dry_run=False):
    """Analisa TPS/MSPT/top3, salva em relatorios/ e publica um resumo no chat."""
    agora = time.time()
    try:
        saida = wb.rcon("polycore lag")
    except Exception as e:
        log(f"relatorio: falha rcon ({e})")
        return None

    m = TPS_RE.search(saida)
    tps = float(m.group(1)) if m else 0.0
    mm = re.search(r"([\d.]+) ms per tick", saida)
    ms = float(mm.group(1)) if mm else 0.0
    mw = WORST_RE.search(saida)
    pior = float(mw.group(1)) if mw else ms

    tops = []
    for mt in TOP_RE.finditer(saida):
        ms_t, nome, dim, x, y, z = mt.groups()
        tops.append((nome, float(ms_t), dim, int(x), int(y), int(z)))

    cats = sorted(
        ((nome.strip(), float(val)) for nome, val in CAT_RE.findall(saida)),
        key=lambda kv: -kv[1],
    )
    cat_nome, cat_ms = cats[0] if cats else ("?", 0.0)

    janela = [h for h in TPS_HISTORY if h[0] >= agora - REL_INTERVALO]
    if janela:
        vals = [h[1] for h in janela]
        media = sum(vals) / len(vals)
        minimo, maximo = min(vals), max(vals)
    else:
        media = minimo = maximo = tps

    online = wb.list_online()
    top3 = tops[:3]
    rotulos = [
        _rotulo_top(t[0], t[2], t[3], t[4], t[5], curto=True) for t in top3
    ]

    linhas = [
        f"# NEXA - relatorio de lag ({time.strftime('%d/%m/%Y %H:%M')})",
        "",
        f"- TPS agora: {tps:.1f} (media 30min {media:.1f}, min {minimo:.1f}, max {maximo:.1f})",
        f"- Tick: {ms:.1f} ms (pior {pior:.1f} ms)",
        f"- Categoria mais pesada: {cat_nome} {cat_ms:.1f} ms",
        f"- Online ({len(online)}): {', '.join(online) if online else 'ninguem'}",
        "",
        "## Top 3 culpados",
    ]
    if top3:
        for i, t in enumerate(top3, 1):
            nome, ms_t, dim, x, y, z = t
            linhas.append(f"{i}. {ms_t:.2f} ms - {_rotulo_top(nome, dim, x, y, z)}")
    else:
        linhas.append("Nada acima de 0,5 ms/tick.")
    linhas += ["", "## Saida completa", "```text", saida.strip(), "```", ""]

    os.makedirs(REL_DIR, exist_ok=True)
    caminho = os.path.join(REL_DIR, time.strftime("lag-%Y%m%d-%H%M.md"))
    try:
        with open(caminho, "w", encoding="utf-8") as f:
            f.write("\n".join(linhas))
    except OSError as e:
        log(f"relatorio: falha ao salvar ({e})")
        caminho = None

    log(
        f"relatorio: {tps:.1f} TPS / {ms:.0f} ms / "
        f"top {rotulos[0] if rotulos else 'nada'} -> {caminho}"
    )

    top_txt = " | ".join(
        f"{i}) {rot} {t[1]:.2f}ms"
        for i, (rot, t) in enumerate(zip(rotulos, top3), 1)
    ) or "nada acima de 0,5 ms/tick"

    if not dry_run:
        discord_enviar(
            f"TPS {tps:.1f} | {ms:.0f} ms/tick (pior {pior:.0f}) | "
            f"media {media:.1f} (min {minimo:.1f}, max {maximo:.1f})\n"
            f"{cat_nome}: {cat_ms:.1f} ms | online: {len(online)}\n"
            f"top3: {top_txt}",
            f"Relatorio de lag - {time.strftime('%d/%m %H:%M')}",
        )

    if dry_run or not online:
        return caminho

    try:
        tellraw_publico(
            f"relatorio 30min: {tps:.1f} TPS | {ms:.0f} ms/tick (pior {pior:.0f}) | "
            f"media {media:.1f} | {cat_nome} {cat_ms:.1f} ms | {len(online)} online",
            espelhar=False,
        )
        if rotulos:
            tellraw_publico(
                "top3: " + " | ".join(
                    f"{i}) {rot} {t[1]:.2f}ms"
                    for i, (rot, t) in enumerate(zip(rotulos, top3), 1)
                ),
                espelhar=False,
            )
        else:
            tellraw_publico("top3: nada acima de 0,5 ms/tick. O server ta limpo.", espelhar=False)
    except Exception as e:
        log(f"relatorio: falha ao publicar ({e})")
    return caminho


def carregar_aviso_crash():
    try:
        with open(CRASH_NOTICE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def salvar_aviso_crash(dados):
    tmp = CRASH_NOTICE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CRASH_NOTICE)
    except OSError as e:
        log(f"aviso de crash: falha ao salvar ({e})")


def entregar_aviso_crash(fila, nome, agora):
    aviso = carregar_aviso_crash()
    if not aviso:
        return
    entregues = aviso.setdefault("entregues", [])
    if nome.lower() in entregues:
        return
    partes = aviso.get("partes") or []
    if not partes:
        return
    enfileirar(fila, nome, partes, agora)
    entregues.append(nome.lower())
    salvar_aviso_crash(aviso)
    log(f"aviso de crash entregue para {nome}")


def preparar_aviso_crash(sf, nome, fila=None):
    """Le o crash report e monta um aviso curto para o proximo jogador que entrar."""
    try:
        raw = sf.open("crash-reports/" + nome, "rb").read().decode("utf-8", "replace")
    except Exception as e:
        log(f"aviso de crash: falha ao ler {nome} ({e})")
        return
    m = re.search(r"Description:\s*(.+)", raw)
    desc = m.group(1).strip() if m else "crash do servidor"
    mods = re.findall(r"at TRANSFORMER/([^@\s]+)@", raw)
    causa = next((x for x in mods if x not in ("minecraft", "neoforge")), "desconhecida")

    anterior = carregar_aviso_crash() or {}
    mesmo_crash = anterior.get("arquivo") == nome
    entregues = anterior.get("entregues", []) if mesmo_crash else []

    if mesmo_crash and anterior.get("partes"):
        # mantem o texto ja apurado (inclusive edicoes manuais) em reinicios
        partes = anterior["partes"]
        causa = anterior.get("causa", causa)
    elif "itemcollectors" in raw and "CollectorBlockEntity.update" in raw:
        causa = "itemcollectors (Advanced Item Collector)"
        partes = [
            "o server caiu por watchdog: o Advanced Item Collector da Megabase "
            "(-21440 66 -12998) travou o tick copiando item.",
            "O coletor ja foi removido. O chunk e de cudearara e a saida era o bau "
            "dimensional de OPsyrnnO. Se voce usa essa farm, troca a saida por um bau normal.",
        ]
    else:
        partes = [
            f"o server caiu ({desc}). Causa provavel: {causa}.",
            "Se foi sua maquina, desliga antes de ligar de novo. O resto do lag eu sigo medindo.",
        ]

    dados = {
        "arquivo": nome,
        "quando": time.strftime("%d/%m/%Y %H:%M"),
        "descricao": desc,
        "causa": causa,
        "partes": partes,
        "entregues": entregues,
    }
    salvar_aviso_crash(dados)
    log(f"aviso de crash preparado: {nome} ({causa})")
    if not mesmo_crash:
        discord_enviar(
            "\n".join(partes) + f"\n\nArquivo: {nome}",
            "Aviso de crash",
            anuncio=True,
        )
    if fila:
        for jogador in wb.list_online():
            entregar_aviso_crash(fila, jogador, time.time())


def carregar_estado():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            dados = json.load(f)
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        dados = None

    if not isinstance(dados, dict):
        quarantine = f"{STATE_FILE}.corrupt-{time.time_ns()}"
        os.replace(STATE_FILE, quarantine)
        log(
            "estado: JSON corrompido; arquivo preservado em "
            + os.path.basename(quarantine)
        )
        return {}
    return dados


def salvar_estado(cooldowns, vistos, ctxs, ultima_saida):
    dados = {
        "cooldowns": cooldowns,
        "vistos": [[k[0], k[1], v] for k, v in vistos.items()],
        "observado": [[k[0], k[1], v] for k, v in observado.items()],
        "alertados": [[k[0], k[1], k[2], v] for k, v in alertados.items()],
        "ctx": ctxs,
        "ultima_saida": ultima_saida,
        "stats": ESTATISTICAS,
        "tps_history": TPS_HISTORY,
        "ultima_queda": ULTIMA_QUEDA[0],
        "silencio": sorted(SILENCIO),
    }
    tmp = STATE_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False)
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        log(f"estado: falha ao salvar ({e})")


def enfileirar(fila, jogador, partes, quando):
    for i, parte in enumerate(partes):
        fila.append([quando + i * 1.6, jogador, parte])


def main():
    global TPS_HISTORY

    config.garantir_dirs()
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))

    log(f"NEXA {wb.VERSAO} iniciando")

    st = carregar_estado()
    cooldowns = st.get("cooldowns", {})
    vistos = {tuple(x[:2]): float(x[2]) for x in st.get("vistos", []) if len(x) == 3}
    observado.clear()
    observado.update({(a, b): c for a, b, c in st.get("observado", [])})
    alertados.clear()
    alertados.update({(a, b, c): d for a, b, c, d in st.get("alertados", [])})
    contextos = PlayerContextStore(st.get("ctx", {}))
    ctxs = contextos.contexts
    ultima_saida = st.get("ultima_saida", {})
    ESTATISTICAS.update(st.get("stats", {}))
    ESTATISTICAS.setdefault("desde", time.time())
    TPS_HISTORY = st.get("tps_history", [])[-120:]
    ULTIMA_QUEDA[0] = st.get("ultima_queda", 0.0)
    SILENCIO.clear()
    SILENCIO.update(n.lower() for n in st.get("silencio", []))

    sf = tr = None
    offset = None
    pending_line = b""
    discarding_line = False
    reconnect_backoff = ReconnectBackoff()
    fila = []
    web_respostas = Queue(maxsize=40)
    rajadas = {}
    ultimo_monitor = [time.time()]
    ultimo_relatorio = [time.time()]
    ultimo_crash_check = [0.0]
    ultimo_observar = [time.time()]
    ultimo_salvar = [0.0]

    while True:
        try:
            with open(HEARTBEAT, "w") as f:
                f.write(str(int(time.time())))

            if sf is None:
                sf, tr = connect()
                reconnect_backoff.reset()
                size = sf.stat(LOG).st_size
                if offset is None:
                    backfill(sf, size)
                    offset = size
                    pending_line = b""
                    discarding_line = False

            # le o crash report mais recente a cada 10 min (so metadados)
            if time.time() - ultimo_crash_check[0] > 600:
                ultimo_crash_check[0] = time.time()
                try:
                    attrs = sf.listdir_attr("crash-reports")
                    crs = [a for a in attrs if a.filename.endswith(".txt")]
                    if crs:
                        novo = max(crs, key=lambda a: a.st_mtime)
                        antigo = wb.LAST_CRASH
                        wb.LAST_CRASH = {"nome": novo.filename, "mtime": novo.st_mtime}
                        if not antigo or antigo.get("nome") != novo.filename:
                            log(f"crash report: {novo.filename}")
                            preparar_aviso_crash(sf, novo.filename, fila)
                except Exception as e:
                    log(f"crash report: falha ao listar ({e})")

            linhas, offset, pending_line, discarding_line = read_log_chunk(
                sf, offset, pending_line, discarding_line
            )
            if linhas:
                for linha in linhas:
                    # ---- entrada de jogador
                    mj = JOIN_RE.search(linha)
                    if mj:
                        nome = mj.group(1)
                        chave_join = ("join", nome.lower())
                        agora = time.time()
                        if BOAS_VINDAS_ATIVO and agora - vistos.get(chave_join, 0) > 21600:
                            vistos[chave_join] = agora
                            texto_bv = BOAS_VINDAS.get(
                                nome.lower(), BOAS_VINDAS_GENERICA.format(nome=nome)
                            )
                            saida = ultima_saida.get(nome.lower())
                            if saida and 0 < agora - saida < 86400:
                                mins = max(1, int((agora - saida) / 60))
                                texto_bv = f"voltou depois de {mins} min. " + texto_bv
                            enfileirar(fila, nome, [texto_bv], agora)
                            log("welcome queued", player=nome, result="success")
                        entregar_aviso_crash(fila, nome, agora)
                        continue

                    # ---- saida de jogador
                    ml = LEAVE_RE.search(linha)
                    if ml:
                        ultima_saida[ml.group(1).lower()] = time.time()
                        continue

                    m = CHAT_RE.match(linha)
                    if not m:
                        continue
                    jogador, msg = m.group(1), m.group(2)
                    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
                    append_live(jogador, msg, stamp)

                    if jogador == wb.BOT_NAME:
                        continue

                    agora = time.time()
                    ctx_antigo = contextos.get(jogador, now=agora) or {}
                    tem_contexto = bool(
                        ctx_antigo.get("last_topic")
                        and agora - ctx_antigo.get("last_ts", 0) < 300
                        and wb.eh_seguimento(msg)
                    )
                    if not (
                        IA_RE.search(msg)
                        or wb.IA_CURTO_RE.match(msg)
                        or tem_contexto
                    ):
                        continue

                    chave = (jogador, msg)
                    if agora - vistos.get(chave, 0) < 15:
                        continue
                    vistos[chave] = agora

                    with open(MENTION_LOG, "a", encoding="utf-8") as f:
                        f.write(
                            f"{redact_text(stamp)}\t{redact_text(jogador)}\t"
                            f"{redact_text(msg)}\n"
                        )

                    if agora - cooldowns.get(jogador, 0) < COOLDOWN:
                        METRICS.increment("blocks")
                        log("cooldown", player=jogador, result="blocked")
                        continue

                    rajada = rajadas.setdefault(jogador, [])
                    rajada[:] = [x for x in rajada if agora - x < 60]
                    if len(rajada) >= 8:
                        METRICS.increment("blocks")
                        log("rate limit", player=jogador, result="blocked")
                        continue
                    rajada.append(agora)

                    ctx = contextos.get(jogador, create=True, now=agora)

                    def agendar_web(consulta, limite, jogador=jogador):
                        def concluir(resultados):
                            try:
                                web_respostas.put_nowait((jogador, resultados))
                            except Full:
                                METRICS.increment("blocks")
                                log("web response queue full", player=jogador, result="blocked")

                        return web.pesquisar_async(consulta, concluir, limite=limite)

                    partes, topico = wb.pensar(
                        jogador, msg, ctx, web_dispatch=agendar_web
                    )

                    if not partes:
                        log("no response", player=jogador, result="empty")
                        continue

                    if topico == "silencio":
                        SILENCIO.add(jogador.lower())
                    elif topico == "ativar":
                        SILENCIO.discard(jogador.lower())

                    if topico:
                        n = int(ctx.setdefault("asked", {}).get(topico, 0))
                        prefixo = ""
                        if n == 1:
                            prefixo = "voltando no assunto: "
                        elif n >= 2:
                            prefixo = "de novo nisso? kkkk "
                        if prefixo and partes:
                            partes[0] = prefixo + partes[0]

                    contextos.remember(jogador, msg, topico, agora)

                    cooldowns[jogador] = agora
                    enfileirar(fila, jogador, partes, agora)
                    with open(REPLY_LOG, "a", encoding="utf-8") as f:
                        f.write(
                            f"{redact_text(stamp)}\t{redact_text(jogador)}\t"
                            f"{redact_text(' | '.join(partes))}\n"
                        )
                    log("response queued", player=jogador, result="success", topic=topico)

            if len(vistos) > 1000:
                vistos = dict(sorted(vistos.items(), key=lambda kv: kv[1])[-500:])

        except Exception as e:
            log("SFTP connection lost", result="failure", error=type(e).__name__)
            try:
                if sf:
                    sf.close()
                if tr:
                    tr.close()
            except Exception:
                pass
            sf = tr = None
            espera = reconnect_backoff.next_delay()
            METRICS.increment("reconnections")
            log(
                "SFTP reconnection scheduled",
                latency_ms=espera * 1000,
                result="retry",
            )
            time.sleep(espera)

        while True:
            try:
                jogador_web, resultados_web = web_respostas.get_nowait()
            except Empty:
                break
            partes_web = web.formatar(resultados_web, limite=2)
            if not partes_web:
                partes_web = [
                    "A busca web expirou ou falhou. Tenta novamente em instantes."
                ]
            agora = time.time()
            enfileirar(fila, jogador_web, partes_web, agora)
            try:
                with open(REPLY_LOG, "a", encoding="utf-8") as f:
                    f.write(
                        f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{jogador_web}\t"
                        f"{redact_text(' | '.join(partes_web))}\n"
                    )
            except OSError as e:
                log(f"web: falha ao registrar resposta ({type(e).__name__})")
            log("web result delivered", player=jogador_web, result="success")

        # ---- fila de respostas (permite resposta em 2 partes)
        agora = time.time()
        for item in list(fila):
            if agora >= item[0]:
                try:
                    wb.responder(
                        item[1],
                        item[2],
                        authorization=authorize_action("mensagem agendada pelo daemon"),
                    )
                    ESTATISTICAS["respostas"] += 1
                except Exception as e:
                    log(
                        "RCON reply failed",
                        player=item[1],
                        result="failure",
                        error=type(e).__name__,
                    )
                fila.remove(item)

        if time.time() - ultimo_monitor[0] >= 90:
            ultimo_monitor[0] = time.time()
            monitor()

        if time.time() - ultimo_relatorio[0] >= REL_INTERVALO:
            ultimo_relatorio[0] = time.time()
            try:
                relatorio()
            except Exception as e:
                log(f"relatorio: erro inesperado ({type(e).__name__}: {e})")

        if time.time() - ultimo_observar[0] >= OBS_INTERVALO:
            ultimo_observar[0] = time.time()
            observar()

        if time.time() - ultimo_salvar[0] >= 10:
            ultimo_salvar[0] = time.time()
            salvar_estado(cooldowns, vistos, ctxs, ultima_saida)

        time.sleep(POLL)


if __name__ == "__main__":
    if "--discord-teste" in sys.argv:
        print("webhook:", "configurado" if discord_url() else "ausente")
        ok = discord_enviar("teste da NEXA no Discord", "Teste")
        print("envio:", "ok" if ok else "falhou")
        sys.exit(0 if ok else 1)
    if "--discord-anuncio" in sys.argv:
        i = sys.argv.index("--discord-anuncio")
        texto = " ".join(sys.argv[i + 1:]).strip()
        if not texto:
            print('uso: --discord-anuncio "texto do anuncio"')
            sys.exit(1)
        ok = discord_enviar(texto, anuncio=True)
        print("envio:", "ok" if ok else "falhou")
        sys.exit(0 if ok else 1)
    if "--discord-aviso" in sys.argv:
        aviso = carregar_aviso_crash() or {}
        partes = aviso.get("partes") or []
        if not partes:
            print("sem aviso de crash salvo")
            sys.exit(1)
        ok = discord_enviar(
            "\n".join(partes) + f"\n\nArquivo: {aviso.get('arquivo', '?')}",
            "Aviso de crash",
            anuncio=True,
        )
        print("envio:", "ok" if ok else "falhou")
        sys.exit(0 if ok else 1)
    if "--discord-avatar" in sys.argv:
        url = discord_url()
        if not url:
            print("webhook nao configurado em", DISCORD_WEBHOOK)
            sys.exit(1)
        i = sys.argv.index("--discord-avatar")
        arq = sys.argv[i + 1] if len(sys.argv) > i + 1 else str(config.BASE_DIR / "assets" / "nexa_avatar.png")
        try:
            with open(arq, "rb") as f:
                dados = f.read()
        except OSError as e:
            print("nao consegui ler", arq, "->", e)
            sys.exit(1)
        if len(dados) > 256 * 1024:
            print(f"aviso: {len(dados)//1024} KB; o Discord aceita ate 256 KB no avatar")
        ext = os.path.splitext(arq)[1].lower()
        mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(ext, "image/png")
        payload = json.dumps(
            {"avatar": f"data:{mime};base64," + base64.b64encode(dados).decode()}
        ).encode("utf-8")
        req = urllib.request.Request(
            url, data=payload, method="PATCH",
            headers={"Content-Type": "application/json", "User-Agent": "NEXA/1.2"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                print("avatar:", "ok" if 200 <= r.status < 300 else f"HTTP {r.status}")
                sys.exit(0 if 200 <= r.status < 300 else 1)
        except urllib.error.HTTPError as e:
            print("avatar: falha HTTP", e.code, e.read(200).decode("utf-8", "replace"))
            sys.exit(1)
        except Exception as e:
            print("avatar: falha", type(e).__name__, e)
            sys.exit(1)
    main()
