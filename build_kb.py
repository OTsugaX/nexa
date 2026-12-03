#!/usr/bin/env python3
"""Monta pack_kb.json a partir dos jars locais, filtrado pelos mods do servidor.

- remote_meta.json: metadados dos jars do servidor (gerado por remote_meta.py)
- ATM10 local: fonte dos nomes de itens/blocos/entidades
"""
import json, os, re, sys, unicodedata, zipfile

import config

BASE = str(config.DATA_DIR)
MODS_LOCAL = os.environ.get(
    "NEXA_MODS_LOCAL",
    os.path.expanduser(
        "~/.local/share/PrismLauncher/instances/Infinity Legacy II/minecraft/mods"
    ),
)
SAIDA = config.KB_PATH

CURADOS = {
    "fluxnetworks": "Flux Networks e o mod de energia sem fio: cria uma rede, liga os pontos e transfere FE entre dimensoes sem cabo. Em escala, substitui centenas de ender gates.",
    "ae2": "AE2 (Applied Energistics 2) e o armazenamento digital: celulas guardam itens e o terminal acessa tudo pela rede ME. E a opcao mais leve pra storage grande.",
    "mekanism": "Mekanism e o mod de maquinas e processamento: enriquecimento de minerio, geradores, reatores e tubos. Pesa por block entity, entao cuidado com fabrica gigante.",
    "mekanismgenerators": "Mekanism Generators adiciona geradores, paineis solares, turbinas e reatores de fusao. E a parte de energia do Mekanism.",
    "create": "Create e o mod de maquinas mecanicas e rotacao: eixos, engrenagens, prensas, mixers e contraptions. Contraptions grandes movem muitos blocos e pesam no tick.",
    "apotheosis": "Apotheosis adiciona afinidade, gema, encantamento e spawner modificado. Os spawners alterados podem virar fabrica de mob e derrubar o TPS.",
    "justdirethings": "Just Dire Things traz ferramentas e maquinas de energia, incluindo a Time Wand. Time Wand acelera tick; nunca use em fornalha com auto-IO.",
    "justdynathings": "Just Dyna Things e um addon do Just Dire Things: adiciona a Advanced Time Wand e outras ferramentas. Mesma regra da Time Wand: nada de fornalha com auto-IO.",
    "ironfurnaces": "Iron Furnaces adiciona fornalhas de varios tiers. Com auto-IO e aceleracao, o tick pode explodir; foi o crash de 29/11.",
    "powah": "Powah e geracao e transporte de energia (reatores, cabos, ender gates). Ender gate e block entity: em massa, pesa.",
    "allthemodium": "AllTheModium e o mod de minerios e equipamentos do ATM: allthemodium, vibranium e unobtainium. E a progressao principal do pack.",
    "draconicevolution": "Draconic Evolution e endgame de energia e equipamento: geradores, reatores e ferramentas. As estruturas grandes sao pesadas.",
    "functionalstorage": "Functional Storage e o storage de drawers/gavetas. Drawer controller com auto-IO e time wand foi o combo do crash de 29/11.",
    "sophisticatedstorage": "Sophisticated Storage adiciona baus e barris com upgrades. Cada bloco e um block entity; milhares deles pesam.",
    "sophisticatedbackpacks": "Sophisticated Backpacks sao mochilas com upgrades. O custo fica no inventario, nao no mundo.",
    "productivebees": "Productive Bees adiciona abelhas de recursos. A Colmeia Modular simula as abelhas, entao nao solta entidade no mundo.",
    "modularbees": "Modular Bees e a Colmeia Modular 3x3x3 com Nucleo e Apiarios Modulares. As abelhas sao simuladas; nao pesam como mob.",
    "industrialforegoing": "Industrial Foregoing tem laser drill, plantacao e maquinas de processo. Laser drill ocioso continua tickando; desliga quando nao produz.",
    "rftoolsbuilder": "RFTools Builder constroi e minera areas grandes. Um builder ativo pode carregar muitos chunks e pesar.",
    "ae2wtlib": "AE2WTLib adiciona terminais wireless do AE2. O terminal em si e leve; o custo esta na rede ME.",
    "buildinggadgets2": "Building Gadgets 2 tem ferramentas de construcao em massa. Usar em area enorme gera muitos block updates de uma vez.",
    "ars_nouveau": "Ars Nouveau e magia com mana, rituais e familiars. Rituais e entidades podem pesar se ficarem ligados.",
    "ironsspellbooks": "Iron's Spells adiciona escolas de magia e equipamentos. O custo maior e em entidades e particulas, nao em block entity.",
    "cataclysm": "Cataclysm adiciona bosses e estruturas. Bosses e mobs pesam no tick enquanto estao vivos.",
    "twilightforest": "Twilight Forest e a dimensao de aventura com bosses. Dimensao carregada = chunks e entidades ativos.",
    "deeperdarker": "Deeper Darker adiciona a dimensao Otherside. Dimensao aberta carrega chunks e entidades.",
    "ad_astra": "Ad Astra adiciona espaco, planetas e foguetes. Cada dimensao visitada carrega seus chunks.",
    "forbidden_arcanus": "Forbidden Arcanus adiciona magia, artefatos e o Aureal. E mais leve que mods de fabrica.",
    "artifacts": "Artifacts adiciona itens de aventura. O custo e por jogador, nao por bloco.",
    "curios": "Curios e a API de slots de acessorio usada por varios mods. Sozinho, quase nao pesa.",
    "jade": "Jade mostra informacoes do bloco/entidade que voce olha. E client-side e leve.",
    "jei": "JEI e o catalogo de receitas. E client-side; nao pesa no servidor.",
}


def norm(t):
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def limpar(t):
    t = re.sub(r"[§&][0-9a-fk-or]", "", t or "")
    return re.sub(r"\s+", " ", t).strip()


def bonito(nome):
    return " ".join(p.capitalize() for p in nome.replace("-", "_").split("_") if p)


def main():
    meta = json.load(open(os.path.join(BASE, "remote_meta.json"), encoding="utf-8"))
    remotos = {}
    for m in meta:
        if m.get("modId"):
            remotos[m["modId"]] = {
                "nome": limpar(m.get("nome") or m["modId"]),
                "descricao": limpar(m.get("descricao") or ""),
            }
    print("mods remotos:", len(remotos))

    langs = {}       # modid -> {lingua: dict}
    modelos = {}     # modid -> set(nome)
    blocos = {}      # modid -> set(nome)
    for fn in sorted(os.listdir(MODS_LOCAL)):
        if not fn.endswith(".jar"):
            continue
        try:
            z = zipfile.ZipFile(os.path.join(MODS_LOCAL, fn))
            for n in z.namelist():
                m = re.match(r"assets/([^/]+)/lang/(pt_br|en_us)\.json$", n)
                if m:
                    try:
                        langs.setdefault(m.group(1), {})[m.group(2)] = json.loads(
                            z.read(n).decode("utf-8", "replace")
                        )
                    except Exception:
                        pass
                    continue
                m = re.match(r"assets/([^/]+)/models/item/([^/]+)\.json$", n)
                if m:
                    modelos.setdefault(m.group(1), set()).add(m.group(2))
                    continue
                m = re.match(r"assets/([^/]+)/blockstates/([^/]+)\.json$", n)
                if m:
                    blocos.setdefault(m.group(1), set()).add(m.group(2))
        except Exception:
            pass

    itens = {}
    for modid, nomes in modelos.items():
        if modid not in remotos:
            continue
        d = langs.get(modid, {})
        pt = d.get("pt_br", {})
        en = d.get("en_us", {})
        for nome in nomes:
            if "." in nome:
                continue
            iid = f"{modid}:{nome}"
            label_pt = pt.get(f"item.{modid}.{nome}") or pt.get(f"block.{modid}.{nome}")
            label_en = en.get(f"item.{modid}.{nome}") or en.get(f"block.{modid}.{nome}")
            label = label_pt or label_en or bonito(nome)
            itens[iid] = {
                "nome": limpar(label),
                "nome_en": limpar(label_en or label),
                "mod": modid,
                "tipo": "item",
            }

    for modid, nomes in blocos.items():
        if modid not in remotos:
            continue
        d = langs.get(modid, {})
        pt = d.get("pt_br", {})
        en = d.get("en_us", {})
        for nome in nomes:
            if "." in nome:
                continue
            iid = f"{modid}:{nome}"
            label_pt = pt.get(f"block.{modid}.{nome}")
            label_en = en.get(f"block.{modid}.{nome}")
            label = label_pt or label_en or bonito(nome)
            itens[iid] = {
                "nome": limpar(label),
                "nome_en": limpar(label_en or label),
                "mod": modid,
                "tipo": "bloco",
            }

    # entidades e itens que so existem no lang (sem modelo)
    for modid, d in langs.items():
        if modid not in remotos:
            continue
        pt = d.get("pt_br", {})
        en = d.get("en_us", {})
        for lingua in (pt, en):
            for k, v in lingua.items():
                m = re.match(r"entity\.([^.]+)\.([a-z0-9_]+)$", k)
                if m and isinstance(v, str) and v.strip():
                    iid = f"{m.group(1)}:{m.group(2)}"
                    itens.setdefault(iid, {
                        "nome": limpar(v),
                        "nome_en": limpar(v),
                        "mod": m.group(1),
                        "tipo": "entidade",
                    })
                m = re.match(r"(item|block)\.([^.]+)\.([a-z0-9_]+)$", k)
                if m and isinstance(v, str) and v.strip():
                    iid = f"{m.group(2)}:{m.group(3)}"
                    itens.setdefault(iid, {
                        "nome": limpar(v),
                        "nome_en": limpar(v),
                        "mod": m.group(2),
                        "tipo": m.group(1),
                    })

    # descricoes curadas
    for modid, texto in CURADOS.items():
        if modid in remotos:
            remotos[modid]["descricao"] = texto

    # indice de busca
    indice = []
    for iid, it in itens.items():
        indice.append({
            "id": iid,
            "n": norm(it["nome"]),
            "ne": norm(it.get("nome_en", "")),
            "ni": norm(iid.replace(":", " ").replace("_", " ")),
            "nome": it["nome"],
            "mod": it["mod"],
            "tipo": it["tipo"],
        })
    for modid, m in remotos.items():
        indice.append({
            "id": modid,
            "n": norm(m["nome"]),
            "ne": norm(m["nome"]),
            "ni": norm(modid.replace("_", " ")),
            "nome": m["nome"],
            "mod": modid,
            "tipo": "mod",
        })

    kb = {"mods": remotos, "itens": itens, "indice": indice}
    tmp = SAIDA + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(kb, f, ensure_ascii=False)
    os.replace(tmp, SAIDA)
    print("itens:", len(itens), "indice:", len(indice), "bytes:", os.path.getsize(SAIDA))
    for q in ("time wand", "unobtainium", "flux networks", "iron furnace", "advanced time wand"):
        hits = [x for x in indice if norm(q) in x["n"]][:3]
        print(q, "->", [(h["id"], h["nome"], h["tipo"]) for h in hits])


if __name__ == "__main__":
    main()
