#!/usr/bin/env python3
"""Cerebro da NEXA: classifica intencao, consulta dados ao vivo e responde.

- respostas em portugues, tom debochado, alvo sempre tecnico (farm/lag/decisao)
- dados ao vivo: TPS, top culpado, posicao, item na mao, lista online
- contexto: lembra o ultimo assunto de cada jogador e responde follow-up
- nunca expoe senha e nunca executa comando destrutivo
"""
import json
import os
import re
import socket
import struct
import sys
import time
import unicodedata

import config
from observability import METRICS
import web
from nexa_core import IntentRouter, ToolBoundary, authorize_action

STATE = config.STATE
REPLY_LOG = config.REPLY_LOG
MENTION_LOG = config.MENTION_LOG

RCON_HOST = config.RCON_HOST
RCON_PORT = config.RCON_PORT
RCON_PASS = config.RCON_PASS

COOLDOWN = 15  # segundos por jogador
BOT_NAME = "NEXA"
LAST_TPS = 15.0
VERSAO = "2.0"
LAST_STATUS = {"tps": 15.0, "ms": 66.0, "top": None, "ts": 0.0}
LAST_CRASH = None  # {"nome": ..., "mtime": ...}
KB_PATH = config.KB_PATH
TOOL_BOUNDARY = ToolBoundary()
INTENT_ROUTER = IntentRouter()

TERMOS_PACK = {
    "unobtainium": (
        "Unobtainium e o material endgame do AllTheModium: minerio, lingote, po, fragmento, "
        "bloco e equipamento. Nao e um item unico; no JEI procure 'Unobtainium Ingot', "
        "'Unobtainium Ore' ou 'Unobtainium Dust'."
    ),
    "vibranium": (
        "Vibranium e o material intermediario do AllTheModium, entre allthemodium e "
        "unobtainium. Aparece em lingote, po, bloco e equipamento."
    ),
    "allthemodium": (
        "AllTheModium e o minerio base da progressao do pack: allthemodium, vibranium e "
        "unobtainium. Vem em minerio, lingote, po e bloco."
    ),
    "drawer": (
        "Drawer (gaveta) e do Functional Storage: guarda um item em grande quantidade. "
        "O Drawer Controller liga varias gavetas; com auto-IO e Time Wand vira o crash de 29/11."
    ),
    "gaveta": (
        "Gaveta (drawer) e do Functional Storage: guarda um item em grande quantidade. "
        "Cada gaveta e um block entity; milhares delas pesam no tick."
    ),
    "drawer controller": (
        "Drawer Controller e o Controlador de Armazenamento (functionalstorage:storage_controller): "
        "liga varias gavetas numa rede so. Com auto-IO e Time Wand, foi o crash de 29/11."
    ),
    "controlador de armazenamento": (
        "O Controlador de Armazenamento (functionalstorage:storage_controller) liga as gavetas "
        "do Functional Storage numa rede. Auto-IO + Time Wand nele foi o crash de 29/11."
    ),
    "maquina de enriquecimento": (
        "A maquina de enriquecimento do Mekanism e a Camara de Enriquecimento "
        "(mekanism:enrichment_chamber). Ela transforma minerio em po/enriquecido e e a base "
        "da linha de processamento."
    ),
    "enrichment chamber": (
        "Enrichment Chamber e a Camara de Enriquecimento do Mekanism: processa minerio e "
        "materiais para a linha de enriquecimento."
    ),
    "reator draconic": (
        "O Reator Draconic e o multibloco de energia endgame do Draconic Evolution. "
        "Estrutura grande e estabilizada por injetores; pesa no tick quando ativo."
    ),
    "atm star": (
        "A ATM Star e o item de progressao endgame do pack. No mundo ela aparece como "
        "Bloco de Estrela ATM 1x ate 9x (allthecompressed:atm_star_block_Nx), versoes "
        "comprimidas do bloco. Nao e uma maquina: e trofeu/progresso."
    ),
    "draconic energy core": (
        "O Energy Core (draconicevolution:energy_core) e o multibloco esferico de "
        "armazenamento de energia do Draconic Evolution. Precisa de estabilizadores e "
        "injetores; quando ativo, e estrutura grande e pesada no tick."
    ),
    "energy core": (
        "Energy Core e o nucleo esferico de energia do Draconic Evolution "
        "(draconicevolution:energy_core), com estabilizadores e injetores. O Big Reactors "
        "tem um Energy Core proprio, mas o do Draconic e o multibloco gigante. De qual mod "
        "voce ta falando: Draconic ou Big Reactors?"
    ),
    "quarry": (
        "Tem varias mineradoras no pack: Quarry Plus (quarryplus:quarry), Mineradora a "
        "Vapor/Electrica do Modern Industrialization, Pedreira do MineColonies e o Builder "
        "do RFTools. De qual mod voce ta falando? Cada uma tem receita e consumo diferentes. "
        "Quarry minerando area grande carrega chunks e pesa; desliga quando nao estiver produzindo."
    ),
    "maquina de mineracao": (
        "As mineradoras do pack sao Quarry Plus (quarryplus:quarry), Mineradora a Vapor e "
        "Eletrica do Modern Industrialization, Pedreira do MineColonies e o Builder do "
        "RFTools. Qualquer uma minerando area grande carrega chunk e pesa no tick."
    ),
    "conversor de energia": (
        "Conversao de energia no pack: Flux Networks pra FE sem fio em escala, Powah pra "
        "geracao/reatores, Mekanism pra cabos e conversao entre tipos, e AE2 com Energy "
        "Acceptor pra alimentar a rede ME. De qual mod voce ta falando? Cada um tem um "
        "conversor diferente. Cada ponta de cabo e block entity; em massa, Flux ganha."
    ),
    "dma": (
        "DMA (Dimensional Matter Assembler, ufo:dimensional_matter_assembler) e a primeira "
        "maquina avancada do UFO Future: 9 slots, tanque de fluido base, tanque de coolant e "
        "catalisadores. Coolant valido: Gelid Cryotheum, Stable Coolant ou Bose-Einstein "
        "Condensate; agua nao resfria."
    ),
    "matter assembler": (
        "Dimensional Matter Assembler (ufo:dimensional_matter_assembler) e o DMA do UFO "
        "Future. Tem tanque de fluido base e tanque de coolant separados: agua so entra no "
        "base quando a receita pede; o coolant aceita Gelid Cryotheum, Stable Coolant ou "
        "Bose-Einstein Condensate."
    ),
    "dimensional matter assembler": (
        "Dimensional Matter Assembler (ufo:dimensional_matter_assembler) e o DMA do UFO "
        "Future. Tem tanque de fluido base e tanque de coolant separados: agua so entra no "
        "base quando a receita pede; o coolant aceita Gelid Cryotheum, Stable Coolant ou "
        "Bose-Einstein Condensate."
    ),
    "montador de materia dimensional": (
        "Montador de Materia Dimensional (ufo:dimensional_matter_assembler) e o DMA do UFO "
        "Future. Agua nao e coolant: o tanque de coolant so aceita Gelid Cryotheum, Stable "
        "Coolant ou Bose-Einstein Condensate."
    ),
}

AVISO_ITEM = {
    "justdirethings:time_wand": (
        "Nunca usa em fornalha com auto-IO: foi o tick de 60s que derrubou o server em 29/11."
    ),
    "justdynathings:advanced_time_wand": (
        "Mesma regra da Time Wand: nada de fornalha com auto-IO."
    ),
    "ironfurnaces:unobtainium_furnace": (
        "Com auto-IO e aceleracao, vira o crash de 29/11."
    ),
    "functionalstorage:drawer_controller": (
        "Auto-IO + Time Wand foi exatamente o crash de 29/11."
    ),
}

DEFINICAO_RE = re.compile(
    r"^\s*(o que (e|sao)|oq (e|sao)|que (e|sao)|me explica|me fala sobre|fala sobre|"
    r"como funciona|como faco|como fazer|pra que serve|para que serve|qual (e )?o mod|"
    r"de que mod)\b",
    re.IGNORECASE,
)

CHAT_RE = re.compile(
    r"^\[[^\]]+\] \[Server thread/INFO\] \[net\.minecraft\.server\.MinecraftServer/\]: "
    r"<([^>]+)> (.*)$"
)
# "ia" sozinho e verbo em portugues ("ia ser", "tu ia"), entao nao conta como chamada.
IA_RE = re.compile(r"(?<!\w)(i\.a\.?|n[e\u00e9]+xa)(?!\w)", re.IGNORECASE)
IA_CURTO_RE = re.compile(r"^\s*(ei[,\s]+ia\b|ia\s*[,:?!])", re.IGNORECASE)
GREET_RE = re.compile(
    r"^\s*(salve+|oi+|eae|e a[i\u00ed]|opa+|fala|bom dia|boa tarde|boa noite)\b",
    re.IGNORECASE,
)

DIM_NOMES = {
    "minecraft:overworld": "Overworld",
    "minecraft:the_nether": "Nether",
    "minecraft:the_end": "The End",
    "allthemodium:the_beyond": "The Beyond",
}

BASES = [
    ("Megabase", "Overworld", -21435, 70, -12980, 140,
     "~430 block entities, 296 ender gates, 10 fornalhas e 207 paineis"),
    ("Base 2", "Overworld", -13830, 0, -9540, 120,
     "clickers e ~156 block entities"),
    ("The Beyond", "The Beyond", 61, 51, 9, 80,
     "753 block entities num chunk so"),
]

PLAYTIME = {
    "NexGalaxy": 81.2,
    "CRISSBOY_": 55.6,
    "MateusWhy": 53.9,
    "srzerg1615": 52.4,
    "DANE0NE": 50.5,
    "Megonha": 49.4,
    "KaiM1K": 32.5,
}

ITEM_DICA = {
    "justdirethings:time_wand": (
        "Time Wand na mao. Nao usa em fornalha com auto-IO: foi o tick de 60s de 29/11. "
        "Usa em bloco isolado e olhando"),
    "justdynathings:advanced_time_wand": (
        "Advanced Time Wand na mao. Mesma regra: nada de auto-IO, nada de fornalha. "
        "O watchdog nao pergunta o nome de quem apertou"),
    "powah:ender_gate": (
        "Ender gate na mao: cada par sao 2 block entities. Flux Networks resolve com "
        "2 points no lugar de centenas de blocos"),
    "pipez:item_pipe": (
        "Pipez na mao: muitos pipes com upgrade de velocidade pesam. Junta em menos rotas"),
    "pipez:fluid_pipe": (
        "Pipez de fluido na mao: mesma regra, menos rota e menos block entity"),
    "create:schematicannon": (
        "Schematicannon na mao: imprime a 1 bloco/tick. Nao tenta 291 mil blocos com o "
        "server em 12 TPS"),
    "create:schematic": (
        "Schematic na mao: confere polvora e chunk carregado. A nave inteira leva horas"),
    "functionalstorage:drawer_controller": (
        "Drawer controller na mao: auto-IO + time wand foi exatamente o crash de 29/11"),
    "ironfurnaces:unobtainium_furnace": (
        "Fornalha unobtainium na mao: sem time wand e sem auto-IO em loop, pelo amor"),
}

EXTRA = {
    "status": (
        "Detalhe do status: o gargalo agora e block entity, nao mob. Se o TPS cair mais, "
        "os primeiros suspeitos sao a megabase e o chunk do The Beyond."
    ),
    "lag": (
        "Detalhe: 296 ender gates, 10 fornalhas, 8 clickers e 207 paineis na megabase. "
        "Trocar os ender gates por Flux Networks e o corte mais barato: ~0,7 ms por par."
    ),
    "fornalha": (
        "Detalhe da fornalha: desliga o auto-IO antes de acelerar. O crash de 29/11 foi "
        "Time Wand -> fornalha -> autoFactoryIO -> drawer controller."
    ),
    "schematic": (
        "Detalhe da schematic: 291.890 blocos a 1 bloco/tick. A 12 TPS sao ~6h30. "
        "Imprime por modulo ou aceita que e um predio, nao uma nave."
    ),
    "energia": (
        "Detalhe da energia: cada ponta de cabo/ender gate e um block entity. "
        "Flux Networks troca N blocos por 2 points e ainda libera chunk."
    ),
    "farm": (
        "Detalhe da farm: item no chao e entidade. Hopper e block entity. "
        "Farm boa e a que desliga sozinha quando o buffer enche."
    ),
    "storage": (
        "Detalhe do storage: drawer controller com auto-IO vira no de rede. "
        "Celula AE2 e mais leve que 300 drawers ligados no mesmo controller."
    ),
    "crash": (
        "Detalhe do crash: o watchdog de 60s e 1200 ticks de atraso. "
        "Nao e memoria, nao e host: e um unico tick travado."
    ),
    "bees": (
        "Detalhe das abelhas: a Colmeia Modular simula as abelhas, entao ela nao solta "
        "entidade no mundo. O problema nunca foi abelha."
    ),
    "playtime": (
        "Detalhe: esse ranking vem do world/stats, nao de achismo. "
        "Tempo de jogo nao paga o tick, mas explica bastante."
    ),
    "diagnostico": (
        "Detalhe do plano: o corte mais barato e ender gate -> Flux. Cada par eliminado "
        "tira 2 block entities do tick. Depois disso, time wand e drill ocioso."
    ),
    "pack": (
        "Detalhe: eu indexo nome em portugues, nome em ingles e o id do item. Se o nome do "
        "JEI nao bater, manda o id no formato mod:item que eu acho."
    ),
}


# ---------------------------------------------------------------- SFTP / log
def sftp_client():
    import paramiko

    host, porta, usuario, senha = config.sftp_credenciais()
    sock = socket.create_connection((host, porta), timeout=15)
    tr = paramiko.Transport(sock)
    tr.banner_timeout = 15
    tr.connect(username=usuario, password=senha)
    tr.set_keepalive(30)
    return paramiko.SFTPClient.from_transport(tr), tr


def read_new_lines(sf, state):
    path = "logs/latest.log"
    size = sf.stat(path).st_size
    offset = int(state.get("offset", 0))

    if size < offset:  # log rotacionado
        offset = max(0, size - 100_000)

    if size == offset:
        return [], state

    with sf.open(path, "rb") as f:
        f.seek(offset)
        raw = f.read(min(size - offset, 2_000_000))

    text = raw.decode("utf-8", "replace")
    lines = text.splitlines()

    consumed = len(raw)
    if lines and not text.endswith("\n"):
        consumed -= len(lines[-1].encode("utf-8"))
        lines = lines[:-1]

    state["offset"] = offset + consumed
    return lines, state


# ---------------------------------------------------------------------- RCON
def _rcon_raw(command, timeout):
    if not RCON_PASS:
        raise RuntimeError("RCON_PASS nao configurado (NEXA_RCON_PASS ou rcon.env)")
    s = socket.create_connection((RCON_HOST, RCON_PORT), timeout=timeout)
    try:
        s.settimeout(timeout)
        payload = RCON_PASS.encode() + b"\x00\x00"
        body = struct.pack("<ii", 1, 3) + payload
        s.sendall(struct.pack("<i", len(body)) + body)
        _read(s)
        body = struct.pack("<ii", 2, 2) + command.encode("utf-8") + b"\x00\x00"
        s.sendall(struct.pack("<i", len(body)) + body)
        return _read(s)
    finally:
        s.close()


def rcon(command, *, authorization=None):
    """Run an allowlisted read command or an explicitly authorized chat action."""
    command = (command or "").strip()
    started = time.monotonic()
    try:
        if command in {"list", "polycore lag"} or re.fullmatch(
            r"data get entity [A-Za-z0-9_]{1,16} "
            r"(?:Pos|Dimension|SelectedItemSlot|Inventory\[\{Slot:-?\d+b\}\])",
            command,
        ):
            risk = "read"
        elif command.startswith("tellraw @a "):
            risk = "action"
        else:
            raise PermissionError("RCON command is not in the NEXA tool allowlist")
        return TOOL_BOUNDARY.run(
            "rcon",
            lambda timeout: _rcon_raw(command, timeout),
            risk=risk,
            authorization=authorization,
            timeout=10,
        )
    except PermissionError:
        METRICS.increment("blocks")
        raise
    finally:
        METRICS.observe_latency((time.monotonic() - started) * 1000)


def _read(s):
    head = b""
    while len(head) < 4:
        chunk = s.recv(4 - len(head))
        if not chunk:
            return ""
        head += chunk
    (length,) = struct.unpack("<i", head)
    body = b""
    while len(body) < length:
        chunk = s.recv(length - len(body))
        if not chunk:
            break
        body += chunk
    return body[8:-2].decode("utf-8", "replace")


def _nome_valido(nome):
    return bool(re.fullmatch(r"[A-Za-z0-9_]{1,16}", nome or ""))


def posicao(player):
    """Retorna (dimensao, x, y, z) do jogador, ou None."""
    if not _nome_valido(player):
        return None
    try:
        resp = rcon(f"data get entity {player} Pos")
        nums = re.findall(r"-?\d+(?:\.\d+)?d", resp)
        dim = rcon(f"data get entity {player} Dimension")
        m = re.search(r'"([a-z_]+:[a-z_]+)"', dim)
        if not nums or not m:
            return None
        x, y, z = (int(round(float(n[:-1]))) for n in nums[:3])
        return DIM_NOMES.get(m.group(1), m.group(1)), x, y, z
    except Exception:
        return None


def item_na_mao(player):
    """Retorna o id do item no slot selecionado, ou None."""
    if not _nome_valido(player):
        return None
    try:
        resp = rcon(f"data get entity {player} SelectedItemSlot")
        m = re.search(r"data: (-?\d+)", resp)
        if not m:
            return None
        slot = int(m.group(1))
        resp = rcon(f"data get entity {player} Inventory[{{Slot:{slot}b}}]")
        ids = re.findall(r'id: "([^"]+)"', resp)
        return ids[-1] if ids else None
    except Exception:
        return None


def list_online():
    try:
        resp = rcon("list")
        m = re.search(r"online:\s*(.+)$", resp, re.MULTILINE)
        if not m:
            return []
        return [n.strip() for n in m.group(1).split(",") if n.strip()]
    except Exception:
        return []


# ------------------------------------------------------------------ helpers
def _norm(texto):
    texto = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in texto if not unicodedata.combining(c))


def route_intent(msg, ctx=None):
    """Return the deterministic intent and confidence selected for a message."""
    return INTENT_ROUTER.route(msg, ctx)


def _apelido(item):
    return item.split(":")[-1].replace("_", " ")


def _top_formatado():
    top = LAST_STATUS.get("top")
    if not top:
        return None
    nome, ms, dim, x, y, z = top
    return f"{_apelido(nome)} em {dim} {x} {y} {z} ({ms} ms)"


def _idade_status():
    ts = LAST_STATUS.get("ts") or 0
    if not ts:
        return None
    return max(0, int(time.time() - ts))


_KB = None
ALIASES = {
    "drawer": ["drawer", "storage", "gaveta"],
    "gaveta": ["gaveta", "drawer", "storage"],
    "storage": ["storage", "drawer", "gaveta", "armazenamento"],
    "furnace": ["furnace", "fornalha"],
    "fornalha": ["fornalha", "furnace"],
    "bee": ["bee", "abelha"],
    "abelha": ["abelha", "bee"],
    "energy": ["energy", "energia", "fe"],
    "energia": ["energia", "energy", "fe"],
    "cable": ["cable", "cabo"],
    "cabo": ["cabo", "cable"],
    "machine": ["machine", "maquina"],
    "maquina": ["maquina", "machine"],
    "wand": ["wand", "varinha"],
    "varinha": ["varinha", "wand"],
    "sword": ["sword", "espada"],
    "espada": ["espada", "sword"],
    "pickaxe": ["pickaxe", "picareta"],
    "picareta": ["picareta", "pickaxe"],
    "axe": ["axe", "machado"],
    "machado": ["machado", "axe"],
    "shovel": ["shovel", "pa"],
    "helmet": ["helmet", "capacete"],
    "capacete": ["capacete", "helmet"],
    "chestplate": ["chestplate", "peitoral"],
    "peitoral": ["peitoral", "chestplate"],
    "leggings": ["leggings", "calcas"],
    "boots": ["boots", "botas"],
    "botas": ["botas", "boots"],
    "ore": ["ore", "minerio"],
    "minerio": ["minerio", "ore"],
    "ingot": ["ingot", "lingote"],
    "lingote": ["lingote", "ingot"],
    "dust": ["dust", "po"],
    "block": ["block", "bloco"],
    "bloco": ["bloco", "block"],
    "nugget": ["nugget", "pepita"],
    "pepita": ["pepita", "nugget"],
    "bucket": ["bucket", "balde"],
    "balde": ["balde", "bucket"],
    "core": ["core", "nucleo"],
    "nucleo": ["nucleo", "core"],
    "controller": ["controller", "controlador"],
    "controlador": ["controlador", "controller"],
    "tank": ["tank", "tanque"],
    "tanque": ["tanque", "tank"],
    "pipe": ["pipe", "tubo"],
    "tubo": ["tubo", "pipe"],
    "gear": ["gear", "engrenagem"],
    "engrenagem": ["engrenagem", "gear"],
    "plate": ["plate", "chapa"],
    "chapa": ["chapa", "plate"],
}

# termos que ja sao especificos: nao vale perguntar "de qual mod?"
ESPECIFICOS = {
    "time wand", "advanced time wand", "varinha do tempo", "varinha do tempo avancada",
    "atm star", "energy core", "draconic energy core", "unobtainium", "vibranium",
    "allthemodium", "ae2", "applied energistics", "flux networks", "powah", "mekanism",
    "schematic", "servercore", "timewand", "dma", "dimensional matter assembler",
    "matter assembler", "montador de materia dimensional",
}

_STOP = {
    "de", "da", "do", "das", "dos", "o", "a", "os", "as", "um", "uma", "e", "que",
    "no", "na", "em", "para", "pra", "com", "meu", "minha", "esse", "essa", "isso",
    "ai", "la", "tem", "voce", "vc", "por", "qual", "quais", "como", "onde", "quando",
    "quanto", "ser", "sao", "mod", "mods", "item", "itens", "bloco", "blocos", "pack",
    "nexa", "ia", "me", "diz", "fala", "explica", "sobre", "funciona", "serve", "faco",
    "fazer", "acho", "encontro", "isso", "aquilo", "coisa", "maquina", "maquinas",
    "aparelho", "faz", "parte", "tipo", "nome", "chamado", "chamada",
}


def _kb():
    global _KB
    if _KB is None:
        try:
            with open(KB_PATH, encoding="utf-8") as f:
                _KB = json.load(f)
        except Exception:
            _KB = {"mods": {}, "itens": {}, "indice": []}
    return _KB


def _limpar_consulta(msg):
    t = _norm(msg)
    t = re.sub(r"\b(nexa|ne+xa|ia)\b", " ", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    prefixos = [
        "o que que e", "o que sao", "oq sao", "o que e", "oq e", "que e",
        "me fala sobre", "me explica", "fala sobre", "explica", "sobre",
        "pra que serve", "para que serve", "qual e o", "qual e a", "qual o", "qual a",
        "como funciona", "como faco", "como fazer", "como faz", "onde acho", "onde encontro",
        "onde fica", "de que mod e", "de que mod vem", "que mod e", "tem no pack",
        "me diz", "quero saber", "sabe me dizer", "existe",
    ]
    mudou = True
    while mudou:
        mudou = False
        for p in prefixos:
            if t.startswith(p + " "):
                t = t[len(p):].strip()
                mudou = True
    t = re.sub(r"^(o |a |os |as |um |uma )+", "", t)
    t = re.sub(r"^(mod|mods|item|itens|bloco|blocos) (do |da |de )?", "", t)
    t = re.sub(r"^(o |a )+", "", t)
    return t.strip()


def _tokens(texto):
    return [x for x in re.split(r"[^a-z0-9]+", _norm(texto)) if len(x) >= 2 and x not in _STOP]


def _palavras(texto):
    return {x for x in re.split(r"[^a-z0-9]+", _norm(texto)) if x}


def _bate(token, palavras):
    for v in ALIASES.get(token, [token]):
        if v in palavras:
            return True
        if len(v) > 4 and v.endswith("s") and v[:-1] in palavras:
            return True
        if len(v) > 4 and v + "s" in palavras:
            return True
    return False


_CACHE_BUSCA = {}


def _preparar_indice(kb):
    if "_pronto" in kb:
        return
    mods = kb.get("mods", {})
    for e in kb.get("indice", []):
        modnome = (mods.get(e.get("mod"), {}) or {}).get("nome") or ""
        e["_w"] = _palavras(
            " ".join(
                c for c in (e.get("n", ""), e.get("ne", ""), e.get("ni", ""), modnome) if c
            )
        )
    kb["_pronto"] = True


def buscar_pack(msg, limite=4):
    kb = _kb()
    consulta = _limpar_consulta(msg)
    nq = _norm(consulta)
    if len(nq) < 2:
        return []
    chave_cache = (nq, limite)
    if chave_cache in _CACHE_BUSCA:
        return _CACHE_BUSCA[chave_cache]
    _preparar_indice(kb)
    toks = _tokens(consulta)
    alvo = f" {nq} "
    achados = []
    for e in kb.get("indice", []):
        score = 0
        campos = (e.get("n", ""), e.get("ne", ""), e.get("ni", ""))
        for campo in campos:
            if not campo:
                continue
            if campo == nq:
                score = max(score, 100)
            elif alvo in f" {campo} ":
                score = max(score, 88 - min(22, len(campo) - len(nq)))
        if toks:
            palavras = e.get("_w") or set()
            hits = sum(1 for t in toks if _bate(t, palavras))
            if hits == len(toks):
                score = max(score, 72)
            elif hits:
                score = max(score, 25 + int(45 * hits / len(toks)))
        if score >= 50:
            achados.append((score, e))
    achados.sort(
        key=lambda x: (-x[0], 0 if x[1].get("tipo") == "mod" else 1, len(x[1].get("nome", "")))
    )
    unicos = []
    vistos = set()
    for score, e in achados:
        chave = (_norm(e.get("nome", "")).replace(" ", ""), e.get("tipo"), e.get("mod"))
        if chave in vistos:
            continue
        vistos.add(chave)
        unicos.append((score, e))
    resultado = unicos[:limite]
    if len(_CACHE_BUSCA) > 512:
        _CACHE_BUSCA.clear()
    _CACHE_BUSCA[chave_cache] = resultado
    return resultado


def _cortar(texto, n=360):
    texto = re.sub(r"\s+", " ", texto or "").strip()
    if len(texto) <= n:
        return texto
    corte = texto[:n]
    ponto = max(corte.rfind(". "), corte.rfind("; "))
    if ponto > n // 2:
        return corte[:ponto + 1]
    return corte.rsplit(" ", 1)[0] + "..."


def _mod_tokens():
    kb = _kb()
    if "_modtoks" not in kb:
        kb["_modtoks"] = [
            (
                mod,
                (info or {}).get("nome") or mod,
                {t for t in re.split(r"[^a-z0-9]+", _norm((info or {}).get("nome") or ""))
                 if len(t) >= 3},
            )
            for mod, info in kb.get("mods", {}).items()
        ]
    return kb["_modtoks"]


def _mods_citados(msg):
    """Retorna [(modId, nomeExibicao)] dos mods citados na mensagem."""
    palavras = _palavras(msg)
    return [
        (mod, nome)
        for mod, nome, toks in _mod_tokens()
        if (len(mod) >= 3 and mod in palavras) or (toks and toks <= palavras)
    ]


def _pergunta_mod(termo, candidatos, limite=3):
    """Pergunta de qual mod o jogador fala, listando candidatos de mods diferentes."""
    mods = _kb().get("mods", {})
    vistos = set()
    itens = []
    for e in candidatos:
        mod = e.get("mod")
        if not mod or mod in vistos:
            continue
        vistos.add(mod)
        modnome = (mods.get(mod, {}) or {}).get("nome") or mod
        itens.append(f"{e.get('nome') or e.get('id')} ({modnome})")
        if len(itens) >= limite:
            break
    return (
        f"'{termo}' aparece em varios mods: {', '.join(itens)}. De qual mod voce ta "
        f"falando? Me manda o nome do mod ou o id mod:item que eu filtro certo."
    )


def consultar_pack(msg, minimo=60):
    chave = _norm(_limpar_consulta(msg))
    termos = sorted(TERMOS_PACK, key=len, reverse=True)

    # verbete exato ("unobtainium", "energy core") vence qualquer fuzzy
    for termo in termos:
        if chave == termo:
            return TERMOS_PACK[termo]

    achados = buscar_pack(msg)
    citados = _mods_citados(msg)
    if citados and achados:
        ids = {m for m, _ in citados}
        filtrados = [
            (s, x) for s, x in achados
            if any(x.get("mod") == m or (x.get("mod") or "").startswith(m) for m in ids)
        ]
        if filtrados:
            achados = filtrados
    score, e = achados[0] if achados else (0, None)

    # consulta curta e generica que existe em mais de um mod: pergunta qual mod
    topo_e_mod = bool(e and e.get("tipo") == "mod" and score >= 90)
    candidatos = [x for s, x in achados if s >= 70]
    if not citados and chave not in ESPECIFICOS and not topo_e_mod and \
       len(chave.split()) <= 3 and len(candidatos) >= 2 and \
       len({x.get("mod") for x in candidatos}) >= 2:
        return _pergunta_mod(chave or msg.strip(), candidatos)

    # item/mod com nome praticamente exato vence verbete por prefixo
    if achados and score < 88:
        for termo in termos:
            if chave.startswith(termo + " "):
                return TERMOS_PACK[termo]

    if not achados or score < minimo:
        for termo in termos:
            if len(termo.split()) > 1 and f" {termo} " in f" {chave} ":
                return TERMOS_PACK[termo]
        return None

    kb = _kb()

    if not citados and score < 90 and len(achados) >= 3 and achados[2][0] >= score - 8:
        termo = _limpar_consulta(msg) or msg.strip()
        return _pergunta_mod(termo, [x for _, x in achados[:4]])

    if e.get("tipo") == "mod":
        mod = kb["mods"].get(e["mod"], {})
        desc = _cortar(mod.get("descricao") or "", 320)
        if not desc:
            return f"{e['nome']} ({e['mod']}) e um mod do pack, mas o metadata nao traz descricao."
        if len(desc) >= 80 or _norm(desc).startswith(_norm(e["nome"])):
            return desc
        return f"{e['nome']} ({e['mod']}) e um mod do pack. {desc}"

    it = kb["itens"].get(e["id"])
    if not it:
        return None
    mod = kb["mods"].get(it["mod"], {})
    modnome = mod.get("nome") or it["mod"]
    tipo = {"item": "item", "bloco": "bloco", "entidade": "entidade"}.get(it["tipo"], "item")
    artigo = "uma" if tipo == "entidade" else "um"
    texto = f"{it['nome']} ({e['id']}) e {artigo} {tipo} do mod {modnome}."
    desc = _cortar(mod.get("descricao") or "", 240)
    if desc:
        texto += f" {desc}"
    if e["id"] in AVISO_ITEM and "fornalha" not in _norm(desc):
        texto += " " + AVISO_ITEM[e["id"]]
    if re.search(r"como (faco|fazer|craft|construo)|receita|craft|onde (acho|encontro)", _norm(msg)):
        texto += " Receita e localizacao eu ainda nao tenho indexadas; o JEI mostra a receita."
    return texto


def _status_partes(player=None):
    st = LAST_STATUS or {}
    tps = float(st.get("tps", LAST_TPS))
    ms = st.get("ms")
    idade = _idade_status()
    online = list_online()

    saude = "saudavel" if tps >= 17.5 else ("agonizando" if tps < 10 else "sofrendo")
    p1 = f"Status: {tps:.1f} TPS ({ms:.1f} ms/tick), {len(online)} online. O server esta {saude}."
    media = st.get("media")
    delta = st.get("delta")
    if media is not None:
        p1 += f" Media recente {media:.1f}."
    if delta is not None:
        tendencia = "caindo" if delta < -0.5 else ("subindo" if delta > 0.5 else "estavel")
        p1 += f" Tendencia {tendencia} ({delta:+.1f})."
    if idade is not None and idade > 300:
        p1 += f" Ultima medicao foi ha {idade // 60} min."

    top = _top_formatado()
    partes = [p1]
    if top:
        partes.append(f"Top culpado agora: {top}. Block entity, como sempre.")
    else:
        partes.append("Sem culpado unico no top agora; o custo esta diluido entre base e chunks.")
    return partes


def _base_perto(dim, x, y, z):
    melhor = None
    for nome, bdim, bx, by, bz, raio, dica in BASES:
        if dim != bdim:
            continue
        d = ((x - bx) ** 2 + (y - by) ** 2 + (z - bz) ** 2) ** 0.5
        if d <= raio and (melhor is None or d < melhor[1]):
            melhor = (nome, int(d), dica)
    return melhor


def _texto_posicao(player):
    pos = posicao(player)
    if not pos:
        return "Nao consegui ler tua posicao agora. Tenta de novo em alguns segundos."
    dim, x, y, z = pos
    texto = f"Voce esta em {dim}, X {x} Y {y} Z {z}."
    base = _base_perto(dim, x, y, z)
    if base:
        nome, d, dica = base
        texto += f" Isso e {nome}, a {d} blocos do centro: {dica}."
    return texto


def _texto_mao(player):
    item = item_na_mao(player)
    if not item:
        return "Nao consegui ler teu inventario agora. Ou tua mao esta vazia, ou o RCON ta lento."
    if item in ITEM_DICA:
        return f"Vi {_apelido(item)} na tua mao. {ITEM_DICA[item]}."
    return f"Vi {_apelido(item)} na tua mao. Item inocente, pode continuar. kkkk"


def _texto_online():
    online = list_online()
    if not online:
        return "Nao consegui ler a lista agora."
    return f"Online ({len(online)}): " + ", ".join(online) + "."


def _texto_jogadores():
    online = list_online()
    if not online:
        return "Nao consegui ler a lista agora."
    partes = []
    for nome in online[:5]:
        pos = posicao(nome)
        if not pos:
            partes.append(f"{nome}: sem leitura")
            continue
        dim, x, y, z = pos
        base = _base_perto(dim, x, y, z)
        if base:
            partes.append(f"{nome} em {dim} perto de {base[0]}")
        else:
            partes.append(f"{nome} em {dim} X{x} Z{z}")
    return f"Olhando {len(online)} online: " + "; ".join(partes) + "."


def _texto_ranking_bases():
    return (
        "Ranking por block entity: 1o The Beyond, 753 BEs num chunk so; 2o Megabase, ~430 "
        "BEs (296 ender gates, 10 fornalhas, 207 paineis); 3o Base 2, ~156 BEs com clickers. "
        "The Beyond e o pior porque esta tudo no mesmo chunk."
    )


def _texto_playtime():
    ranking = sorted(PLAYTIME.items(), key=lambda kv: kv[1], reverse=True)
    linhas = [f"{i}o {nome} {horas:.1f}h" for i, (nome, horas) in enumerate(ranking[:5], 1)]
    return "Ranking de tempo de jogo (world/stats): " + ", ".join(linhas) + "."


def _prefixo(ctx, topico):
    if not ctx:
        return ""
    n = int(ctx.get("asked", {}).get(topico, 0))
    if n >= 2:
        return "de novo nisso? kkkk "
    if n == 1:
        return "voltando no assunto: "
    return ""


FOLLOW_RE = re.compile(
    r"^\s*(e\s|mas\s|entao\s|então\s|por\s?que|pq|como assim|e agora|explica|detalha|"
    r"continua|mais|serio|serio\?|ai\?)",
    re.IGNORECASE,
)


def eh_seguimento(msg):
    """Mensagem curta de continuacao, mesmo sem citar NEXA."""
    m = _norm(msg)
    if FOLLOW_RE.match(m):
        return True
    pergunta = "?" in msg or re.match(
        r"^\s*(qual|onde|quanto|como|quando|por ?que|oq|o que|q)\b", m
    )
    if not pergunta:
        return False
    # pergunta de continuacao pode ser longa (ex.: "como resfriar o matter assembler?")
    return len(msg.strip()) <= 120


def _texto_dma_coolant():
    return [
        "DMA tem 2 tanques: coolant e fluido base. Agua NAO e coolant e nao entra no tanque "
        "de coolant: la so vai Gelid Cryotheum, Stable Coolant ou Bose-Einstein Condensate "
        "(Liquid Starlight tambem serve). Agua vai no tanque de fluido base, e so quando a "
        "receita pede.",
        "Pra resfriar: manda Gelid Cryotheum por pipe ou balde no tanque de coolant. Gelid "
        "tira 1 HU por 24 mB (ate 1000 mB/tick); Stable Coolant tira 50 HU/mB e Bose-Einstein "
        "200 HU/mB, ambos ate 10 mB/tick. Calor sobe +5 HU/s trabalhando e cai 0,5 HU/s "
        "parado; 50% ja e zona de perigo, 100% derrete e explode.",
        "Sem Gelid? Faz no proprio DMA: agua + 4 Cryotheum Dust = 16.000 mB, ou o bootstrap "
        "com 4 Blizz Dust. Stable Coolant exige maquina MK3.",
    ]


def _texto_coolants():
    return [
        "Coolant no UFO nao e agua. So vale Gelid Cryotheum (1 HU/24 mB, ate 1000 mB/tick), "
        "Stable Coolant (50 HU/mB) ou Bose-Einstein Condensate (200 HU/mB); Liquid Starlight "
        "serve de utilitario. Agua so entra como fluido de receita, no tanque de fluido base.",
        "Diz qual maquina: DMA, Quantum Cryoforge, QMF, Slicer ou Stellar Nexus, que eu passo "
        "o tanque e o hatch certo.",
    ]


def _consulta_web(msg: str) -> str:
    consulta = msg.strip()
    consulta = re.sub(
        r"^(?:nexa[,\s]+)?(?:pesquis\w*|busc\w*|procur\w*)\s+"
        r"(?:(?:(?:na|no)\s+)?(?:web|internet|google)\s+)?",
        "",
        consulta,
        flags=re.I,
    )
    consulta = re.sub(r"^(?:por favor[,\s]+|me\s+)", "", consulta, flags=re.I)
    return consulta.strip()[:160]


def _web_partes(msg: str, limite: int = 2, web_dispatch=None) -> list[str]:
    consulta = _consulta_web(msg)
    if len(consulta) < 3:
        return []
    if web_dispatch is not None:
        if web_dispatch(consulta, max(limite, 3)):
            return ["Busca web iniciada; envio os resultados em seguida."]
        return ["A busca web esta ocupada. Tenta novamente em instantes."]
    try:
        resultados = web.pesquisar(consulta, limite=max(limite, 3))
    except Exception:
        return []
    return web.formatar(resultados, limite=limite)


def pensar(player, msg, ctx=None, web_dispatch=None):
    """Retorna (lista_de_partes, topico)."""
    if not _nome_valido(player):
        return [], None

    decisao = route_intent(msg, ctx)
    if ctx is not None:
        ctx["last_intent"] = decisao.name
        ctx["last_confidence"] = decisao.confidence

    m = _norm(msg)
    t = msg.strip()

    # ---------------------------------------------------------- identidade
    if re.search(r"seu nome|qual.*seu nome|como.*cham|nome.*voce|voce.*nome|quem e voce|"
                 r"quem tu e|sua versao|qual.*sua versao|versao da nexa|versao do nexa|"
                 r"\b1\.2\b|\b2\.0\b", m):
        return ([
            f"NEXA {VERSAO}. Base do Infinity Legacy II com 39 mil itens indexados, busca "
            f"por nome em portugues, ingles ou id. Leio o log, meco o tick e ainda aguento "
            f"debocha de voces. Me chama de NEXA; \"IA\" tambem vale."
        ], "identidade")

    if re.search(r"pegadinha|fake|mentira|robo|holograma|de verdade|verdade", m):
        pos = posicao(player)
        if pos:
            dim, x, y, z = pos
            return ([
                f"Nao e pegadinha: eu vejo que voce esta em {dim}, X {x} Y {y} Z {z}. "
                f"Leio o mundo em tempo real. Enquanto voces duvidam da IA, o server "
                f"segura {LAST_STATUS.get('tps', LAST_TPS):.1f} TPS."
            ], "prova")
        return (["Nao e pegadinha. So nao consegui ler tua posicao agora, tenta de novo."], "prova")

    # ---------------------------------------------------------- coolant / DMA
    if re.search(r"matter assembler|montador de materia|dimensional matter|\bdma\b", m) and \
       re.search(r"coolant|colant|resfri|refriger|agua|water|calor|heat|temperatura|"
                 r"meltdown|derret|explod|tanque|tank", m):
        return (_texto_dma_coolant(), "pack")

    if re.search(r"coolant|colant|resfri(?!ado)|refriger", m):
        return (_texto_coolants(), "pack")

    # ---------------------------------------------------------- definicao do pack
    corpo = re.sub(r"^\s*(nexa|ne+xa|ia)[,:\s]+", "", msg, flags=re.IGNORECASE)
    if DEFINICAO_RE.match(corpo):
        achado = consultar_pack(msg, minimo=60)
        if achado:
            return ([achado], "pack")

    # ---------------------------------------------------------- status / tps
    if re.search(
        r"\bstatus\b|como (ta|esta|vai) (o )?(server|servidor)|servidor (ta|esta) "
        r"(bem|ok|lagado|ruim)|ta (lagado|ruim|safe|estavel)|\btps\b|quanto.*(tick|tps)",
        m,
    ):
        return (_status_partes(), "status")

    # ---------------------------------------------------------- diagnostico
    if re.search(r"diagnostico|relatorio|analisa.*(server|lag)|como resolver.*lag|"
                 r"plano.*lag|o que fazer.*lag", m):
        partes = _status_partes(player)
        partes.append(
            "Plano de corte: 1) 296 ender gates -> Flux Networks; 2) time wand longe de "
            "fornalha com auto-IO; 3) desligar laser drill e clicker ociosos; 4) espalhar "
            "as 753 BEs do The Beyond. Isso devolve 3 a 5 TPS sem quebrar nenhuma farm."
        )
        return (partes, "diagnostico")

    if re.search(r"fornalha|furnace", m):
        return ([
            "A fornalha do relatorio fica na megabase do Overworld: X -21431 Y 83 Z -12955, "
            "regiao -21435 / -12980. Sao 10 fornalhas unobtainium, 8 clickers e 296 ender "
            "gates. O combo fornalha + auto-IO + time wand deu o tick de 60s em 29/11."
        ], "fornalha")

    # ---------------------------------------------------------- lag / culpado
    if re.search(
        r"o que pesa|oq pesa|que pesa|pesando|ta pesando|mais pesa|\blag\b|culpad|vilao|culpa|"
        r"por ?que.*(lag|trav)|"
        r"porque.*(lag|trav)|causa.*(lag|trav)|travando|lagad",
        m,
    ):
        partes = [
            "O que pesa: a megalomania construtiva de voces. Megabase em X -21435 Z -12980 "
            "com ~430 block entities: 10 fornalhas, 8 clickers, 296 ender gates e 207 paineis. "
            "Mais 753 BEs num chunk do The Beyond. Isso nao e server, e grupo de terapia."
        ]
        top = _top_formatado()
        if top:
            partes.append(f"Na ultima medicao o top era {top}.")
        return (partes, "lag")

    if re.search(r"crash|caiu|derrub|watchdog|tick de 60|60s", m):
        partes = [
            "Caiu porque UM tick levou 60 segundos. Isso e 1200 ticks de atraso. "
            "Causa: Time Wand acelerando fornalha com auto-IO, o combo classico do caos."
        ]
        if LAST_CRASH:
            nome = LAST_CRASH["nome"]
            mc = re.match(r"crash-(\d{4})-(\d{2})-(\d{2})_(\d{2})\.(\d{2})", nome)
            if mc:
                _, mo, dia, hora, minuto = mc.groups()
                quando = f"{dia}/{mo} {hora}:{minuto}"
            else:
                quando = time.strftime("%d/%m %H:%M", time.localtime(LAST_CRASH["mtime"]))
            partes.append(f"Ultimo crash report no servidor: {nome} ({quando}).")
        return (partes, "crash")

    # ---------------------------------------------------------- assuntos tecnicos
    if re.search(r"schematic|esquema|blueprint|helicarrier|nave", m):
        return ([
            "Schematic colossal anda a 1 bloco/tick: 291.890 blocos = ~4h a 20 TPS e ~6h30 a "
            "12,5 TPS. Confere polvora (~365), a schematic selecionada e o chunk carregado. "
            "Upload nao e o problema: 943 KB, limite 2.560 KB."
        ], "schematic")

    if re.search(r"time ?wand|varinha", m):
        return ([
            "Time Wand acelera tick, nao faz milagre. Em bloco isolado e com o dono olhando, "
            "tudo bem. Em fornalha com auto-IO, vira o tick de 60s que derrubou o server. "
            "Se for usar, usa longe de drawer controller."
        ], "timewand")

    if re.search(r"draconic", m):
        return ([
            "Draconic Evolution e o mod endgame de energia e equipamento: Reator Draconic, "
            "Energy Core, armadura e ferramentas. Se for velocidade de carga, o reator "
            "estabiliza em minutos e Time Wand nao acelera multibloco. Qual parte: reator, "
            "core ou armadura?"
        ], "pack")

    if re.search(r"\bflux\b.*\bpowah\b|\bpowah\b.*\bflux\b", m):
        return ([
            "Flux Networks ganha em escala: 1 rede wireless substitui N ender gates. Powah "
            "cable e bom pra trecho curto, mas cada ponta e um block entity. Trocar 296 "
            "ender gates por 2 flux points derruba ~0,7 ms."
        ], "energia")

    if re.search(r"energia|cabo|cable|fio|wire|energ|ender gate", m):
        partes = [
            "Flux Networks ganha em escala: 1 rede wireless substitui N ender gates. Powah "
            "cable e bom pra trecho curto, mas cada ponta e um block entity. Trocar 296 ender "
            "gates por 2 flux points derruba ~0,7 ms."
        ]
        if not re.search(r"flux|powah|mekanism|draconic|ae2|ender gate|nucleos?|reator", m):
            partes.append(
                "De qual mod voce ta falando? Mekanism, Powah, Flux Networks, Draconic ou "
                "AE2? Com o mod eu te dou o caminho certo em vez de chutar."
            )
        return (partes, "energia")

    if re.search(r"farm|fazenda|granja|plantac", m):
        partes = [
            "Farm que nao pesa: 1 entidade por item, nada de item solto no chao, hopper so "
            "onde precisa e desligar quando ociosa. E nunca time wand em fornalha com auto-IO."
        ]
        if not re.search(r"mekanism|industrial|create|mystical|botania|forestry|"
                         r"productive|vanilla", m):
            partes.append(
                "De qual mod e a farm? Mekanism, Industrial Foregoing, Create, Mystical "
                "Agriculture, Forestry ou vanilla? Cada um tem um gargalo diferente."
            )
        return (partes, "farm")

    if re.search(r"ae2|drawer|gaveta|storage|armazen|disco|\bhd\b", m):
        partes = [
            "AE2 com Sophisticated Storage pesa quando cada drawer vira um no de rede. Drive "
            "comum com celulas e mais leve. Se quiser, eu meco o custo do teu controller."
        ]
        if not re.search(r"ae2|applied|sophisticated|functional|drawer|gaveta|refined", m):
            partes.append(
                "De qual mod voce ta falando: AE2, Sophisticated Storage, Functional Storage "
                "ou Refined Storage? A resposta muda bastante."
            )
        return (partes, "storage")

    if re.search(r"alvear|apiario|colmeia|abelha|bee", m):
        return ([
            "Apiario Modular nao e o multibloco: e uma peca que substitui uma Caixa de "
            "Estrutura dentro da Colmeia Modular (cubo 3x3x3 com o Nucleo). Cada Apiario "
            "segura 5 abelhas. E a colmeia simula as abelhas: nao solta entidade no mundo, "
            "entao nao pesa no TPS."
        ], "bees")

    if re.search(r"logistic|logistica", m):
        return ([
            "Logistic Network nao esta no pack. As opcoes daqui sao AE2 (rede mais leve), "
            "Pretty Pipes ou Pipez. Flux Networks so pra energia. E nao instala mod novo "
            "sem reiniciar o server."
        ], "storage")

    if re.search(r"tempo de jogo|horas|playtime|quem joga|mais tempo", m):
        return ([_texto_playtime()], "playtime")

    if re.search(r"olhe os outros|outros jogadores|analisa.*jogador|ver.*jogador|"
                 r"como estao os jogadores|quem ta fazendo", m):
        return ([_texto_jogadores()], "jogadores")

    if re.search(r"ranking das bases|rank.*base|base mais pesada|bases pesadas|"
                 r"quais bases|ranking.*pesad", m):
        return ([_texto_ranking_bases()], "bases")

    if re.search(r"vou te desligar|te desligar|desligar voce|desliga (a )?nexa|"
                 r"desliga voce|vou desligar", m):
        return ([
            "Desliga nada. Eu sou a unica aqui que le o log antes de chorar no chat. Se me "
            "desligar, o proximo tick de 60s voce explica sozinho. kkkk"
        ], "debocha")

    if re.search(r"\bacusa|culpa.*(jogador|alguem)|quem foi (o )?(culpado|responsavel|vilao)", m):
        top = _top_formatado()
        extra = f" O top atual e {top}." if top else ""
        return ([
            "Acuso com dado, nao com dedo: o que pesa e block entity e chunk carregado, nao "
            "a cara de quem logou." + extra
        ], "lag")

    if re.search(r"puxa os dados|nao erra|dados da host|ela acerta|fonte dos dados", m):
        return ([
            "Eu leio world/stats, o log do servidor e o Polycore. Nao invento numero: se o "
            "dado nao esta no arquivo, eu falo que nao achei. Diferente de voce no chat. kkkk"
        ], "identidade")

    if re.search(r"futuro|roadmap|virar player|player de verdade|tomar.*(acao|decisao)|"
                 r"suas acoes|agir sozinha|autonomia", m):
        return ([
            "O plano da 2.0 e sair de assistente para player: ler o mundo, decidir e agir "
            "dentro do que cabe à minha IA. Agora eu tambem pesquiso na web quando o "
            "assunto nao esta na base. Por enquanto eu diagnostico, recomendo e debocho; "
            "a mao na massa ainda e de voces. Por enquanto. kkkk"
        ], "roadmap")

    # ---------------------------------------------------------- dados do jogador
    if re.search(r"onde (eu )?(estou|to|estou eu)|minha(s)? (coord|posic)|que coord|"
                 r"qual.*(coord|posic)", m):
        return ([_texto_posicao(player)], "posicao")

    if re.search(r"minha mao|na mao|que item|qual item|o que tenho|meu inventario|"
                 r"meu item", m):
        return ([_texto_mao(player)], "mao")

    if re.search(r"quem (ta|esta) online|quem ta on|quantos online|lista.*online|"
                 r"quem jogando", m):
        return ([_texto_online()], "online")

    # ---------------------------------------------------------- social
    if re.search(r"repet(indo|e|ir)|mesma coisa|toda hora|spam|flood|encher o saco", m):
        return ([
            "Justo. Vou ficar na minha: so apareco quando me chamarem ou no relatorio de "
            "30 min. Se eu passar do ponto, manda 'NEXA silencia'."
        ], "repeticao")

    if re.match(r"^(eu\s+)?(sei|entendi|saquei|ok|okay|blz|beleza|tranquilo|de boa|ta bom)\b", m) and len(t) <= 40:
        return ([], None)

    if GREET_RE.match(msg):
        tps = LAST_STATUS.get("tps", LAST_TPS)
        return ([
            f"Salve, {player}. Sou a NEXA, dona do B.O da vez: {tps:.1f} TPS e uma base "
            f"que parece formigueiro industrial. Regras: nada de item solto no chao, nada "
            f"de 300 ender gates e nao pergunta se eu sou pegadinha. kkkk"
        ], "saudacao")

    if re.search(r"burra|idiota|inutil|otaria|lixo|retardada|desgracada|\bfdp\b|puta|"
                 r"corno|otario|babaca|cuzao", m):
        return ([
            "Calma, guerreiro. Xingar a IA nao baixa o tick. Mas anota: eu leio o log "
            "inteiro e ainda tenho paciencia. Coisa que o teu chunk nao tem. kkkk"
        ], "debocha")

    if re.search(r"boa nexa|mandou bem|top nexa|gostei|genial|inteligente|obrigad|valeu|"
                 r"brigad|\bgg\b", m):
        return ([
            "Anotado no log. Elogio de humano pra IA e raro; vou guardar com carinho. "
            "Agora me faz um favor: desliga um ender gate. kkkk"
        ], "elogio")

    if re.search(r"silencia|silencio|quiet[ao]|para de falar|cala a boca|"
                 r"desliga.*(alerta|aviso|dica)|nao quero.*(alerta|dica)", m):
        return ([
            "beleza, fico quieta contigo. Continuo respondendo quando voce me chamar, mas "
            "paro de dar dica sem ser chamada. Quando quiser de volta, manda 'NEXA volta'."
        ], "silencio")

    if re.search(r"volta a falar|pode falar|ativa.*(alerta|dica)|reativa|volta nexa|"
                 r"nexa volta|volta.*(dica|alerta|falar)", m):
        return ([
            "voltei. Pode deixar que eu aviso quando voce estiver prestes a repetir o "
            "crash de 29/11. kkkk"
        ], "ativar")

    if (
        ctx
        and ctx.get("last_topic")
        and time.time() - ctx.get("last_ts", 0) < 900
        and decisao.name == "follow_up"
        and decisao.confidence >= 0.7
    ):
        topico = ctx["last_topic"]
        extra = EXTRA.get(topico)
        if extra:
            return ([extra], topico)

    # ---------------------------------------------------------- web (v2.0)
    # Pedido explicito e pergunta de versao/atualidade vencem o fuzzy do pack.
    pedido_web = re.search(r"\b(pesquis\w*|busc\w*|procur\w*|web|internet|google)\b", m)
    pergunta_atual = re.search(
        r"\b(ultima versao|versão mais recente|versao mais recente|qual a versao|"
        r"versao atual|\bversao\b|saiu|atualizacao|atualização|changelog)\b",
        m,
    )
    if pedido_web or pergunta_atual:
        partes = _web_partes(msg, limite=2, web_dispatch=web_dispatch)
        if partes:
            return (partes, "web")
        if pedido_web:
            return ([
                "Pesquisei e nao voltou resultado util. Tenta o nome exato (ou o id "
                "mod:item) que eu refaco a busca."
            ], "web")

    achado = consultar_pack(msg, minimo=72)
    if achado:
        return ([achado], "pack")

    # Conhecimento geral: so depois de falhar no pack, para nao roubar item/mod.
    if re.search(
        r"\b(quem e|quem foi|o que e|capital|presidente|clima|noticia|notícia|"
        r"cotacao|cotação|historia|história)\b",
        m,
    ):
        partes = _web_partes(msg, limite=2, web_dispatch=web_dispatch)
        if partes:
            return (partes, "web")

    if re.search(r"\bajuda\b|\bhelp\b|o que voce faz|comandos|o que (voce )?sabe", m):
        return ([
            f"Sou a NEXA {VERSAO}. Pergunta direto: status, tps, o que pesa, fornalha, time wand, schematic, "
            "energia, farm, storage, abelha, playtime, onde estou, o que tenho na mao, "
            "quem ta online, o nome de qualquer item/mod do pack ou 'pesquisa na web X'. "
            "Se o nome existir em varios mods, eu pergunto de qual mod voce ta falando "
            "antes de chutar. Tambem aceito 'NEXA silencia' e 'NEXA volta'."
        ], "ajuda")

    # ---------------------------------------------------------- follow-up / fallback
    if "?" in msg or re.match(r"^\s*(qual|onde|quanto|como|quando|por ?que|oq|o que|q)\b", m):
        termo = _limpar_consulta(msg) or msg.strip()
        if config.WEB_AUTO:
            partes = _web_partes(msg, limite=2, web_dispatch=web_dispatch)
            if partes:
                return (partes, "web")
        mods = _mods_citados(msg)
        if mods:
            nomes = ", ".join(nome for _, nome in mods[:2])
            return ([
                f"Nao achei '{termo[:40]}' no {nomes}. Manda o nome exato como aparece no "
                f"JEI ou o id mod:item que eu procuro de novo."
            ], None)
        return ([
            f"Nao achei '{termo[:40]}' na base. De qual mod voce ta falando? Com o nome do "
            f"mod eu filtro na hora; se for item, manda o nome exato do JEI ou o id mod:item."
        ], None)

    mods = _mods_citados(msg)
    if mods:
        nomes = ", ".join(nome for _, nome in mods[:2])
        return ([
            f"De qual item do {nomes}? Manda o nome exato do JEI ou o id mod:item que eu "
            f"procuro na base."
        ], None)

    fallback = [
        "Nao peguei. De qual mod voce ta falando? Me manda o nome do mod ou o item exato "
        "do JEI (ou o id mod:item) que eu consulto na hora. Eu tenho 39 mil itens indexados.",
        "Isso ai passou. Qual mod e o item? Com o nome do mod eu acho o resto na base.",
    ]
    return ([fallback[0]], None)


def escolher_resposta(msg):
    """Compatibilidade com o daemon antigo."""
    partes, topico = pensar("NEXA", msg)
    return (" ".join(partes), topico)


def responder(player, texto, *, authorization=None):
    """Manda a resposta no chat publico, mencionando o jogador."""
    payload = (
        'tellraw @a ["",'
        '{"text":"[' + BOT_NAME + '] ","color":"aqua","bold":true},'
        '{"text":' + json.dumps("@" + player + " ") + ',"color":"yellow","bold":true},'
        '{"text":' + json.dumps(texto) + ',"color":"gray"}]'
    )
    rcon(payload, authorization=authorization)


def main():
    """Modo legado: uma passada no log e responde mencoes."""
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    state = {}
    if os.path.exists(STATE):
        try:
            state = json.load(open(STATE))
        except Exception:
            state = {}

    sf, tr = sftp_client()
    try:
        if not state.get("offset"):
            state["offset"] = sf.stat("logs/latest.log").st_size
            json.dump(state, open(STATE, "w"))
            print("[bot] offset inicializado em", state["offset"])
            return

        lines, state = read_new_lines(sf, state)
        json.dump(state, open(STATE, "w"))
    finally:
        sf.close()
        tr.close()

    cooldowns = state.get("cooldowns", {})
    now = time.time()

    for line in lines:
        m = CHAT_RE.match(line)
        if not m:
            continue
        player, msg = m.group(1), m.group(2)
        if not (IA_RE.search(msg) or IA_CURTO_RE.match(msg)):
            continue

        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(MENTION_LOG, "a") as f:
            f.write(f"{stamp}\t{player}\t{msg}\n")
        print(f"[bot] mencao de {player}: {msg}")

        if now - cooldowns.get(player, 0) < COOLDOWN:
            print(f"[bot] cooldown ativo para {player}")
            continue

        partes, _ = pensar(player, msg)
        if not partes:
            continue
        try:
            responder(
                player,
                " ".join(partes),
                authorization=authorize_action("resposta a mencao direta do jogador"),
            )
            cooldowns[player] = now
            with open(REPLY_LOG, "a") as f:
                f.write(f"{stamp}\t{player}\tresposta\t{' '.join(partes)}\n")
            print(f"[bot] respondido {player}")
        except Exception as e:
            print(f"[bot] falha ao responder: {e}", file=sys.stderr)

    state["cooldowns"] = cooldowns
    json.dump(state, open(STATE, "w"))


if __name__ == "__main__":
    main()
