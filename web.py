#!/usr/bin/env python3
"""Busca web da NEXA 2.0.

A ideia e nao depender da memoria local para tudo. A NEXA consulta fontes
publicas e devolve um resumo curto com a fonte. Ordem:

1. Modrinth  -> mods, versoes e compatibilidade (Minecraft)
2. SearXNG   -> busca web geral, se NEXA_SEARX_URL estiver configurado
3. Brave     -> busca web geral, se NEXA_BRAVE_KEY estiver configurado
4. Wikipedia -> conhecimento geral (pt, depois en)
5. GitHub    -> repositorios e issues
6. DuckDuckGo HTML -> ultimo recurso (pode pedir captcha; falha em silencio)

Sem chave obrigatoria. Tudo tem timeout, cache e limite de taxa. Nenhuma
credencial e registrada em log.
"""
from __future__ import annotations

import html
import ipaddress
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

import config

UA = "NEXA/2.0 (+https://github.com/nexa-mc/nexa)"
_CACHE_LOCK = threading.Lock()
_RATE_LOCK = threading.Lock()
_ULTIMO: dict[str, float] = {}
_CACHE: dict[str, dict] | None = None
# Prazo total (monotonic) da busca no thread atual; usado por _get.
_PRAZO = threading.local()
MAX_REDIRECTS = 5


@dataclass
class Resultado:
    titulo: str
    resumo: str
    url: str
    fonte: str

    def linha(self) -> str:
        resumo = re.sub(r"\s+", " ", self.resumo or "").strip()
        if len(resumo) > 260:
            resumo = resumo[:257].rsplit(" ", 1)[0] + "..."
        return f"{self.titulo}: {resumo} ({self.fonte})"


# ------------------------------------------------------------------ utilidades
def _get(url: str, timeout: float | None = None, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout or config.WEB_TIMEOUT) as r:
        return r.read(2_500_000)


def _get_json(url: str, timeout: float | None = None, headers: dict | None = None):
    return json.loads(_get(url, timeout=timeout, headers=headers).decode("utf-8", "replace"))


def _limpar(texto: str) -> str:
    texto = html.unescape(texto or "")
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = re.sub(r"\s+", " ", texto)
    return texto.strip()


def _rate(provider: str, minimo: float = 1.5) -> None:
    with _RATE_LOCK:
        agora = time.monotonic()
        espera = minimo - (agora - _ULTIMO.get(provider, 0.0))
        if espera > 0:
            time.sleep(espera)
        _ULTIMO[provider] = time.monotonic()


def _cache_ler() -> dict:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    try:
        _CACHE = json.loads(Path(config.WEB_CACHE).read_text(encoding="utf-8"))
    except Exception:
        _CACHE = {}
    return _CACHE


def _cache_gravar() -> None:
    if _CACHE is None:
        return
    try:
        Path(config.WEB_CACHE).parent.mkdir(parents=True, exist_ok=True)
        if len(_CACHE) > 300:
            for chave in sorted(_CACHE, key=lambda k: _CACHE[k].get("ts", 0))[:-250]:
                _CACHE.pop(chave, None)
        tmp = Path(config.WEB_CACHE).with_suffix(".tmp")
        tmp.write_text(json.dumps(_CACHE, ensure_ascii=False), encoding="utf-8")
        tmp.replace(config.WEB_CACHE)
    except OSError:
        pass


def _normalizar(consulta: str) -> str:
    return re.sub(r"\s+", " ", consulta.strip().lower())[:180]


# ------------------------------------------------------------------ provedores
def _modrinth(consulta: str, limite: int) -> list[Resultado]:
    _rate("modrinth")
    limpa = re.sub(
        r"\b(versao|versão|version|atualizacao|atualização|atualiz|ultima|última|"
        r"mais recente|recente|do mod|de mod|mod|mods|neoforge|forge|fabric)\b",
        " ",
        consulta,
        flags=re.I,
    )
    limpa = re.sub(r"\s+", " ", limpa).strip() or consulta
    q = urllib.parse.quote_plus(limpa)
    dados = _get_json(f"{config.MODRINTH_URL}/search?query={q}&limit={max(1, limite)}")
    hits = (dados or {}).get("hits") or []
    resultados: list[Resultado] = []
    for indice, hit in enumerate(hits[:limite]):
        titulo = _limpar(hit.get("title") or hit.get("slug") or "mod")
        desc = _limpar(hit.get("description") or "")
        slug = hit.get("slug") or ""
        verso = ""
        if indice == 0 and slug and any(
            p in consulta.lower() for p in ("versao", "versão", "version", "atualiz", "saiu")
        ):
            try:
                versoes = _get_json(f"{config.MODRINTH_URL}/project/{urllib.parse.quote(slug)}/version")
                if versoes:
                    v = versoes[0]
                    mc = ", ".join((v.get("game_versions") or [])[:2])
                    loaders = ", ".join((v.get("loaders") or [])[:2])
                    verso = f" Ultima: {v.get('version_number', '?')}"
                    if mc:
                        verso += f" para MC {mc}"
                    if loaders:
                        verso += f" ({loaders})"
            except Exception:
                pass
        resultados.append(
            Resultado(
                titulo=titulo,
                resumo=(desc + verso).strip() or "mod encontrado no Modrinth",
                url=f"https://modrinth.com/mod/{slug}" if slug else "https://modrinth.com",
                fonte="Modrinth",
            )
        )
    return resultados


def _searx(consulta: str, limite: int) -> list[Resultado]:
    if not config.SEARX_URL:
        return []
    _rate("searx")
    q = urllib.parse.quote_plus(consulta)
    dados = _get_json(f"{config.SEARX_URL}/search?q={q}&format=json")
    resultados = []
    for item in (dados or {}).get("results", [])[:limite]:
        resultados.append(
            Resultado(
                titulo=_limpar(item.get("title") or ""),
                resumo=_limpar(item.get("content") or ""),
                url=item.get("url") or "",
                fonte="SearXNG",
            )
        )
    return resultados


def _brave(consulta: str, limite: int) -> list[Resultado]:
    if not config.BRAVE_KEY:
        return []
    _rate("brave")
    q = urllib.parse.quote_plus(consulta)
    dados = _get_json(
        f"https://api.search.brave.com/res/v1/web/search?q={q}&count={limite}",
        headers={"X-Subscription-Token": config.BRAVE_KEY, "Accept": "application/json"},
    )
    resultados = []
    for item in ((dados or {}).get("web") or {}).get("results", [])[:limite]:
        resultados.append(
            Resultado(
                titulo=_limpar(item.get("title") or ""),
                resumo=_limpar(item.get("description") or ""),
                url=item.get("url") or "",
                fonte="Brave",
            )
        )
    return resultados


def _wikipedia(consulta: str, limite: int) -> list[Resultado]:
    limpa = re.sub(
        r"^(?:quem\s+(?:foi|e)|o\s+que\s+(?:e|sao|é|são)|o\s+que\s+significa)\s+",
        "",
        consulta,
        flags=re.I,
    ).strip() or consulta
    for lang in ("pt", "en"):
        try:
            _rate(f"wikipedia-{lang}")
            q = urllib.parse.quote_plus(limpa)
            busca = _get_json(
                f"https://{lang}.wikipedia.org/w/api.php?action=query&list=search"
                f"&srsearch={q}&format=json&srlimit={max(1, limite)}"
            )
            itens = ((busca or {}).get("query") or {}).get("search") or []
            if not itens:
                continue
            titulo = itens[0].get("title") or ""
            resumo = _get_json(
                "https://"
                + lang
                + ".wikipedia.org/api/rest_v1/page/summary/"
                + urllib.parse.quote(titulo.replace(" ", "_"), safe="")
            )
            extract = _limpar(resumo.get("extract") or "")
            if not extract:
                continue
            return [
                Resultado(
                    titulo=_limpar(resumo.get("title") or titulo),
                    resumo=extract,
                    url=(resumo.get("content_urls") or {}).get("desktop", {}).get("page")
                    or f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(titulo.replace(' ', '_'))}",
                    fonte=f"Wikipedia {lang}",
                )
            ]
        except Exception:
            continue
    return []


def _github(consulta: str, limite: int) -> list[Resultado]:
    if not re.search(r"github|repositorio|repositório|issue|projeto", consulta, re.I):
        return []
    _rate("github")
    q = urllib.parse.quote_plus(consulta)
    headers = {"Accept": "application/vnd.github+json"}
    if config.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
    dados = _get_json(
        f"https://api.github.com/search/repositories?q={q}&per_page={max(1, limite)}",
        headers=headers,
    )
    resultados = []
    for item in (dados or {}).get("items", [])[:limite]:
        resultados.append(
            Resultado(
                titulo=item.get("full_name") or "",
                resumo=_limpar(item.get("description") or ""),
                url=item.get("html_url") or "",
                fonte="GitHub",
            )
        )
    return resultados


def _ddg(consulta: str, limite: int) -> list[Resultado]:
    if os.environ.get("NEXA_DDG", "1") != "1":
        return []
    _rate("ddg")
    q = urllib.parse.quote_plus(consulta)
    try:
        bruto = _get(f"https://html.duckduckgo.com/html/?q={q}")
    except Exception:
        return []
    texto = bruto.decode("utf-8", "replace")
    if "anomaly-modal" in texto or "challenge" in texto.lower():
        return []
    resultados = []
    padrao = re.compile(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S
    )
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</(?:a|td|div)>', texto, re.S)
    for i, m in enumerate(padrao.finditer(texto)):
        if len(resultados) >= limite:
            break
        url = html.unescape(m.group(1))
        if url.startswith("//duckduckgo.com/l/?uddg="):
            url = urllib.parse.unquote(url.split("uddg=", 1)[1].split("&", 1)[0])
        resumo = _limpar(snippets[i]) if i < len(snippets) else ""
        resultados.append(
            Resultado(
                titulo=_limpar(m.group(2)),
                resumo=resumo,
                url=url,
                fonte="DuckDuckGo",
            )
        )
    return resultados


# ------------------------------------------------------------------ api publica
def pesquisar(consulta: str, limite: int | None = None, usar_cache: bool = True) -> list[Resultado]:
    """Busca na web e devolve uma lista curta de resultados."""
    consulta = (consulta or "").strip()
    if len(consulta) < 3:
        return []
    limite = limite or config.WEB_MAX_RESULTS
    chave = _normalizar(consulta)

    if usar_cache:
        with _CACHE_LOCK:
            cache = _cache_ler()
            item = cache.get(chave)
            if item and time.time() - item.get("ts", 0) < config.WEB_CACHE_TTL:
                return [Resultado(**r) for r in item.get("resultados", [])]

    provedores = []
    mod_query = bool(
        re.search(
            r"\bmod\b|\bmods\b|modpack|modrinth|versao|versão|version|atualiz|saiu|"
            r"neoforge|forge|fabric|allthemods|\batm\s*\d",
            consulta,
            re.I,
        )
    )
    pergunta = bool(
        re.search(r"^(qual|onde|quando|como|por ?que|quanto|q)\b", consulta, re.I)
    )
    tem_busca_geral = bool(config.SEARX_URL or config.BRAVE_KEY)

    if mod_query:
        provedores.append(_modrinth)
    if config.SEARX_URL:
        provedores.append(_searx)
    if config.BRAVE_KEY:
        provedores.append(_brave)
    if mod_query:
        provedores.extend([_ddg, _github])
    elif pergunta and not tem_busca_geral:
        provedores.extend([_github])  # Wikipedia nao responde pergunta factual
    else:
        provedores.extend([_wikipedia, _github, _ddg])

    resultados: list[Resultado] = []
    for provedor in provedores:
        try:
            achados = provedor(consulta, limite)
        except Exception:
            achados = []
        if achados:
            resultados = achados
            break

    if not resultados and mod_query:
        resultados = [
            Resultado(
                titulo="Busca web",
                resumo=(
                    f"Nao achei '{consulta}' no Modrinth. Abre a busca para ver a versao "
                    f"mais recente e a compatibilidade."
                ),
                url=url_busca(consulta),
                fonte="DuckDuckGo",
            )
        ]
    elif not resultados and pergunta and not tem_busca_geral:
        resultados = [
            Resultado(
                titulo="Busca web",
                resumo=(
                    "Nao tenho provedor de busca geral configurado. Defina NEXA_BRAVE_KEY "
                    "ou NEXA_SEARX_URL para eu responder perguntas da web."
                ),
                url=url_busca(consulta),
                fonte="NEXA",
            )
        ]

    if usar_cache and resultados and not any(r.fonte == "NEXA" for r in resultados):
        with _CACHE_LOCK:
            cache = _cache_ler()
            cache[chave] = {
                "ts": time.time(),
                "resultados": [asdict(r) for r in resultados],
            }
            _cache_gravar()

    return resultados


def formatar(resultados: list[Resultado], limite: int = 2) -> list[str]:
    """Formata para o chat: 1-2 linhas curtas, com fonte."""
    if not resultados:
        return []
    linhas = []
    for r in resultados[:limite]:
        linhas.append(r.linha())
    if len(resultados) > limite:
        linhas.append(f"(+{len(resultados) - limite} resultado(s); pergunta o resto se precisar)")
    return linhas


def url_busca(consulta: str) -> str:
    return "https://duckduckgo.com/?q=" + urllib.parse.quote_plus(consulta)


def main() -> int:
    import sys

    if len(sys.argv) < 2:
        print('uso: python web.py "consulta"')
        return 1
    consulta = " ".join(sys.argv[1:])
    achados = pesquisar(consulta, usar_cache=False)
    if not achados:
        print("sem resultados")
        return 2
    for r in achados:
        print(f"- {r.titulo}\n  {r.resumo[:300]}\n  {r.url} [{r.fonte}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
