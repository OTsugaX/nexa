#!/usr/bin/env python3
"""Configuracao central da NEXA 2.0.

Tudo que era caminho/segredo fixo no codigo agora vem daqui:

- ``NEXA_HOME``: raiz do projeto (default: pasta deste arquivo)
- ``config.env``: arquivo opcional KEY=VALUE na raiz (nao versionar)
- ``sftp.env`` / ``rcon.env``: segredos em arquivos separados (chmod 600)
- variaveis de ambiente tem prioridade sobre os arquivos

Nenhum segredo e impresso em log. Use ``config.resumo()`` para diagnostico.
"""
from __future__ import annotations

import base64
import os
import xml.etree.ElementTree as ET
from pathlib import Path

# ------------------------------------------------------------------ caminhos
BASE_DIR = Path(os.environ.get("NEXA_HOME", Path(__file__).resolve().parent)).resolve()
DATA_DIR = Path(os.environ.get("NEXA_DATA", BASE_DIR / "data")).resolve()
CACHE_DIR = Path(os.environ.get("NEXA_CACHE", DATA_DIR / "cache")).resolve()
LOG_DIR = Path(os.environ.get("NEXA_LOG", BASE_DIR / "logs")).resolve()
REL_DIR = Path(os.environ.get("NEXA_RELATORIOS", BASE_DIR / "relatorios")).resolve()

STATE = str(DATA_DIR / ".chat_state.json")
AGENT_STATE = str(DATA_DIR / "agent_state.json")
REPLY_LOG = str(LOG_DIR / "chat_replies.log")
MENTION_LOG = str(LOG_DIR / "chat_mentions.log")
CHAT_LIVE = str(LOG_DIR / "chat_live.log")
PIDFILE = str(BASE_DIR / "chat_daemon.pid")
HEARTBEAT = str(BASE_DIR / "heartbeat")
OUT_FILE = str(LOG_DIR / "chat_daemon.out")
CRASH_NOTICE = str(DATA_DIR / "crash_notice.json")
DISCORD_WEBHOOK = str(BASE_DIR / "discord_webhook.txt")
KB_PATH = str(DATA_DIR / "pack_kb.json")
WEB_CACHE = str(CACHE_DIR / "web.json")
DEVMODE_LOG = str(LOG_DIR / "devmode.log")

# ------------------------------------------------------------------ env files
def _ler_env(caminho: Path) -> dict[str, str]:
    """Le KEY=VALUE simples. Ignora comentarios e nao expande shell."""
    dados: dict[str, str] = {}
    try:
        texto = caminho.read_text(encoding="utf-8")
    except OSError:
        return dados
    for linha in texto.splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        chave = chave.strip()
        valor = valor.strip().strip('"').strip("'")
        if chave:
            dados[chave] = valor
    return dados


def _aplicar_env(caminho: Path) -> None:
    for chave, valor in _ler_env(caminho).items():
        os.environ.setdefault(chave, valor)


for _nome in ("config.env", "sftp.env", "rcon.env"):
    _aplicar_env(BASE_DIR / _nome)

# ------------------------------------------------------------------ rcon
RCON_HOST = os.environ.get("NEXA_RCON_HOST", "127.0.0.1")
RCON_PORT = int(os.environ.get("NEXA_RCON_PORT", "25575"))
RCON_PASS = os.environ.get("NEXA_RCON_PASS", "")

# ------------------------------------------------------------------ sftp
SFTP_HOST = os.environ.get("NEXA_SFTP_HOST", "")
SFTP_PORT = int(os.environ.get("NEXA_SFTP_PORT", "22"))
SFTP_USER = os.environ.get("NEXA_SFTP_USER", "")
SFTP_PASS = os.environ.get("NEXA_SFTP_PASS", "")
SFTP_XML = os.environ.get(
    "NEXA_SFTP_XML", str(Path.home() / ".config/filezilla/sitemanager.xml")
)

# ------------------------------------------------------------------ web
WEB_TIMEOUT = float(os.environ.get("NEXA_WEB_TIMEOUT", "6"))
WEB_TOTAL_TIMEOUT = float(os.environ.get("NEXA_WEB_TOTAL_TIMEOUT", "8"))
WEB_CACHE_TTL = int(os.environ.get("NEXA_WEB_CACHE_TTL", "21600"))  # 6 h
WEB_MAX_RESULTS = int(os.environ.get("NEXA_WEB_MAX_RESULTS", "3"))
WEB_MAX_PROVIDERS = int(os.environ.get("NEXA_WEB_MAX_PROVIDERS", "3"))
WEB_WORKERS = int(os.environ.get("NEXA_WEB_WORKERS", "2"))
WEB_QUEUE_SIZE = int(os.environ.get("NEXA_WEB_QUEUE_SIZE", "8"))
WEB_AUTO = os.environ.get("NEXA_WEB_AUTO", "0") == "1"
SEARX_URL = os.environ.get("NEXA_SEARX_URL", "").rstrip("/")
ALLOW_PRIVATE_SEARX = os.environ.get("NEXA_ALLOW_PRIVATE_SEARX", "0") == "1"
BRAVE_KEY = os.environ.get("NEXA_BRAVE_KEY", "")
MODRINTH_URL = os.environ.get("NEXA_MODRINTH_URL", "https://api.modrinth.com/v2")
GITHUB_TOKEN = os.environ.get("NEXA_GITHUB_TOKEN", "")

# ------------------------------------------------------------------ dev mode
DEV_ROOT = Path(os.environ.get("NEXA_DEV_ROOT", BASE_DIR)).resolve()
DEV_ALLOW_RESTART = os.environ.get("NEXA_DEV_ALLOW_RESTART", "0") == "1"
DEV_SERVICE = os.environ.get("NEXA_DEV_SERVICE", "nexa-chat.service")


def garantir_dirs() -> None:
    for pasta in (DATA_DIR, CACHE_DIR, LOG_DIR, REL_DIR):
        pasta.mkdir(parents=True, exist_ok=True)


def rcon_ok() -> bool:
    return bool(RCON_HOST and RCON_PASS)


def sftp_ok() -> bool:
    if SFTP_HOST and SFTP_USER:
        return True
    return bool(SFTP_XML and Path(SFTP_XML).exists())


def sftp_credenciais() -> tuple[str, int, str, str]:
    """Retorna (host, porta, usuario, senha).

    Prioridade: env > sftp.env > FileZilla sitemanager.xml (compatibilidade).
    """
    if SFTP_HOST and SFTP_USER:
        return SFTP_HOST, SFTP_PORT, SFTP_USER, SFTP_PASS

    xml = Path(SFTP_XML)
    if xml.exists():
        try:
            srv = ET.parse(xml).find(".//Server")
            if srv is not None:
                return (
                    srv.findtext("Host") or "",
                    int(srv.findtext("Port") or 22),
                    srv.findtext("User") or "",
                    base64.b64decode(srv.findtext("Pass") or "").decode(),
                )
        except Exception:
            pass
    raise RuntimeError(
        "SFTP nao configurado: defina NEXA_SFTP_HOST/USER/PASS ou aponte NEXA_SFTP_XML"
    )


def resumo() -> str:
    """Diagnostico sem segredos."""
    return (
        f"home={BASE_DIR} data={DATA_DIR} log={LOG_DIR} "
        f"rcon={'ok' if rcon_ok() else 'faltando'} "
        f"sftp={'ok' if sftp_ok() else 'faltando'} "
        f"web={'searx' if SEARX_URL else ('brave' if BRAVE_KEY else 'publico')}"
    )
