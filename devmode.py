#!/usr/bin/env python3
"""Modo dev da NEXA 2.0: ferramentas autonomas e seguras.

Nao e um shell livre. Tudo roda dentro de ``NEXA_DEV_ROOT`` (default: a raiz do
projeto), com allowlist de comandos, backup antes de escrever, diff visivel e
confirmacao explicita (``--yes``) para acoes que mudam estado.

Uso:
    python devmode.py status
    python devmode.py selfcheck
    python devmode.py read watch_bot.py
    python devmode.py write notas.txt --from /tmp/notas.txt --yes
    python devmode.py run python -m compileall -q .
    python devmode.py test
    python devmode.py deploy --yes
    python devmode.py autopilot          # diagnostico, nao muda nada
    python devmode.py autopilot --yes    # reinicia so se o teste passar e o servico cair

Regras:
- leitura/escrita bloqueada em segredos (webhook, env, chaves)
- escrita sempre faz backup em ``devmode-backups/``
- comandos com ``shell=False`` e timeout
- cada acao vira uma linha JSON em ``logs/devmode.log``
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import config

SENSIVEIS = {
    "discord_webhook.txt",
    "config.env",
    "sftp.env",
    "rcon.env",
    ".env",
    "id_rsa",
    "id_ed25519",
}
SENSIVEIS_SUFIXO = (".key", ".pem", ".p12", ".pfx")
# Diretorios que nunca podem ser lidos/escritos pelo modo dev.
DIRS_BLOQUEADOS = {"devmode-backups", "logs", ".git", ".venv", ".ssh", ".config"}

ALLOW_PREFIX = {
    "python": set(),
    "python3": set(),
    "pytest": set(),
    "ruff": set(),
    "black": set(),
    "mypy": set(),
    "git": {"status", "diff", "log", "show", "rev-parse", "add", "commit"},
    "systemctl": {"--user", "status", "is-active", "restart", "show"},
    "journalctl": {"--user", "-u", "-n", "--no-pager", "-p"},
}


class DevError(RuntimeError):
    pass


class DevMode:
    def __init__(self, root: Path | str | None = None, service: str | None = None,
                 allow_restart: bool | None = None):
        self.root = Path(root or config.DEV_ROOT).resolve()
        self.service = service or config.DEV_SERVICE
        self.allow_restart = config.DEV_ALLOW_RESTART if allow_restart is None else allow_restart
        self.backup_dir = self.root / "devmode-backups"
        self.log_path = Path(config.DEVMODE_LOG)

    # ------------------------------------------------------------ segurança
    def _caminho(self, nome: str) -> Path:
        p = (self.root / nome).resolve()
        try:
            rel = p.relative_to(self.root)
        except ValueError:
            raise DevError(f"fora da raiz: {nome}") from None
        partes = rel.parts
        if not partes:
            raise DevError(f"caminho invalido: {nome}")
        # Qualquer componente oculto e bloqueado (.git, .venv, .ssh, ...).
        # Excecao unica: o .gitignore da raiz, que e um arquivo de projeto.
        for parte in partes:
            if parte.startswith("."):
                if len(partes) == 1 and parte == ".gitignore":
                    continue
                raise DevError(f"componente oculto/bloqueado: {nome}")
        if partes[0] in DIRS_BLOQUEADOS:
            raise DevError(f"diretorio bloqueado: {nome}")
        if len(partes) >= 2 and partes[0] == "data" and partes[1] == "cache":
            raise DevError(f"cache bloqueado: {nome}")
        if p.name in SENSIVEIS or p.name.startswith(".") and p.name not in (".gitignore",):
            raise DevError(f"arquivo sensivel/bloqueado: {nome}")
        if p.name.endswith(SENSIVEIS_SUFIXO):
            raise DevError(f"arquivo sensivel/bloqueado: {nome}")
        return p

    def _log(self, acao: str, ok: bool, detalhe: str = "") -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "acao": acao,
                    "ok": ok,
                    "detalhe": config.redigir(detalhe)[:500],
                }, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ------------------------------------------------------------ leitura
    def read(self, nome: str, limite: int = 200_000) -> str:
        p = self._caminho(nome)
        if not p.is_file():
            raise DevError(f"nao existe: {nome}")
        dados = p.read_bytes()[:limite]
        self._log("read", True, nome)
        return dados.decode("utf-8", "replace")

    # ------------------------------------------------------------ escrita
    def write(self, nome: str, conteudo: str, yes: bool = False) -> str:
        p = self._caminho(nome)
        antigo = p.read_text(encoding="utf-8") if p.exists() else ""
        if antigo == conteudo:
            return "sem mudancas"
        diff = "".join(difflib.unified_diff(
            antigo.splitlines(keepends=True),
            conteudo.splitlines(keepends=True),
            fromfile=f"a/{nome}",
            tofile=f"b/{nome}",
        ))
        if not yes:
            self._log("write-dry", True, nome)
            return "DRY-RUN (use --yes para gravar)\n" + diff[:6000]
        carimbo = time.strftime("%Y%m%d-%H%M%S")
        backup = self.backup_dir / carimbo / nome
        backup.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            shutil.copy2(p, backup)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(conteudo, encoding="utf-8")
        tmp.replace(p)
        self._log("write", True, nome)
        return f"gravado: {nome}\nbackup: {backup}\n" + diff[:6000]

    # ------------------------------------------------------------ comandos
    def run(self, argv: list[str], yes: bool = False, timeout: int = 120) -> str:
        if not argv:
            raise DevError("comando vazio")
        exe = Path(argv[0]).name
        if re.fullmatch(r"python3(?:\.\d+)?", exe):
            exe = "python3"
        if exe not in ALLOW_PREFIX:
            raise DevError(f"comando nao permitido: {exe}")
        if exe in ("python", "python3"):
            if "-c" in argv:
                raise DevError("python -c bloqueado; use um arquivo do projeto")
            if "-m" in argv:
                modulo = argv[argv.index("-m") + 1] if argv.index("-m") + 1 < len(argv) else ""
                if modulo not in {"compileall", "unittest", "py_compile", "pytest"}:
                    raise DevError(f"modulo python nao permitido: {modulo}")
            elif len(argv) > 1 and not argv[1].startswith("-"):
                self._caminho(argv[1])
        if exe == "git" and len(argv) > 1 and argv[1] not in ALLOW_PREFIX["git"]:
            raise DevError(f"subcomando git nao permitido: {argv[1]}")
        if exe in ("systemctl",) and "restart" in argv and not self.allow_restart:
            raise DevError("restart bloqueado: defina NEXA_DEV_ALLOW_RESTART=1")
        if exe in ("git",) and any(a in argv for a in ("add", "commit")) and not yes:
            raise DevError("git add/commit exige --yes")
        if exe in ("systemctl",) and "restart" in argv and not yes:
            raise DevError("restart exige --yes")

        # bloqueia metacaracteres de shell; nao usamos shell=True de qualquer forma
        for arg in argv:
            if re.search(r"[;&|`$><\n]", arg):
                raise DevError(f"argumento suspeito: {arg!r}")

        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", str(Path.home())),
            "LANG": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
            "NEXA_HOME": str(self.root),
        }
        for chave in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "TZ"):
            if os.environ.get(chave):
                env[chave] = os.environ[chave]
        self._log("run", True, " ".join(argv)[:300])
        try:
            proc = subprocess.run(
                argv,
                cwd=self.root,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
            )
        except subprocess.TimeoutExpired:
            self._log("run", False, "timeout")
            return f"TIMEOUT ({timeout}s)"
        saida = (proc.stdout or "") + (proc.stderr or "")
        self._log("run", proc.returncode == 0, f"rc={proc.returncode}")
        return f"rc={proc.returncode}\n{saida[-12000:]}"

    # ------------------------------------------------------------ testes
    def test_resultado(self) -> tuple[bool, str]:
        partes = []
        ok = True
        partes.append("== compileall")
        alvos = [str(p) for p in sorted(self.root.glob("*.py"))]
        testes_dir = self.root / "tests"
        if testes_dir.is_dir():
            alvos += [str(p) for p in sorted(testes_dir.glob("*.py"))]
        saida = self.run([sys.executable, "-m", "compileall", "-q", *alvos])
        partes.append(saida)
        ok = ok and saida.startswith("rc=0")
        testes = self.root / "tests"
        if testes.is_dir():
            partes.append("== unittest")
            saida = self.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"])
            partes.append(saida)
            ok = ok and saida.startswith("rc=0")
        return ok, "\n".join(partes)

    def test(self) -> str:
        return self.test_resultado()[1]

    # ------------------------------------------------------------ status
    def status(self) -> dict:
        svc = self.run(["systemctl", "--user", "is-active", self.service]).strip()
        disco = shutil.disk_usage(self.root)
        return {
            "root": str(self.root),
            "python": sys.version.split()[0],
            "servico": svc.splitlines()[-1] if svc else "?",
            "disco_livre_gb": round(disco.free / 1e9, 2),
            "arquivos": len(list(self.root.glob("*.py"))),
            "config": config.resumo(),
        }

    def selfcheck(self) -> str:
        linhas = ["== status", json.dumps(self.status(), ensure_ascii=False, indent=2)]
        linhas.append("== testes")
        linhas.append(self.test())
        linhas.append("== git")
        linhas.append(self.run(["git", "status", "--short"]))
        return "\n".join(linhas)

    def autopilot(self, yes: bool = False) -> str:
        st = self.status()
        ativo = st.get("servico") == "active"
        testes_ok, testes = self.test_resultado()
        acao = "nada"
        if not ativo and testes_ok and yes and self.allow_restart:
            acao = self.run(["systemctl", "--user", "restart", self.service], yes=True)
        elif not ativo:
            acao = "servico inativo; use --yes (e NEXA_DEV_ALLOW_RESTART=1) para reiniciar"
        return json.dumps({
            "status": st,
            "testes_ok": testes_ok,
            "acao": acao,
        }, ensure_ascii=False, indent=2)

    # ------------------------------------------------------------ deploy
    def deploy(self, yes: bool = False) -> str:
        if not yes:
            return "DRY-RUN: rode os testes e reinicie o servico com --yes"
        testes_ok, testes = self.test_resultado()
        if not testes_ok:
            return "DEPLOY ABORTADO: teste falhou\n" + testes[-4000:]
        if not self.allow_restart:
            return "DEPLOY ABORTADO: NEXA_DEV_ALLOW_RESTART=1 nao configurado"
        return testes + "\n" + self.run(
            ["systemctl", "--user", "restart", self.service], yes=True
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="NEXA dev mode")
    ap.add_argument("--root", default=None)
    ap.add_argument("--service", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")
    sub.add_parser("selfcheck")
    sub.add_parser("test")

    p_read = sub.add_parser("read")
    p_read.add_argument("arquivo")

    p_write = sub.add_parser("write")
    p_write.add_argument("arquivo")
    p_write.add_argument("--from", dest="origem", required=True)
    p_write.add_argument("--yes", action="store_true")

    p_run = sub.add_parser("run")
    p_run.add_argument("argv", nargs=argparse.REMAINDER)
    p_run.add_argument("--yes", action="store_true")

    p_dep = sub.add_parser("deploy")
    p_dep.add_argument("--yes", action="store_true")

    p_auto = sub.add_parser("autopilot")
    p_auto.add_argument("--yes", action="store_true")

    args = ap.parse_args()
    dev = DevMode(root=args.root, service=args.service)

    if args.cmd == "status":
        print(json.dumps(dev.status(), ensure_ascii=False, indent=2))
    elif args.cmd == "selfcheck":
        print(dev.selfcheck())
    elif args.cmd == "test":
        print(dev.test())
    elif args.cmd == "read":
        print(dev.read(args.arquivo))
    elif args.cmd == "write":
        conteudo = Path(args.origem).read_text(encoding="utf-8")
        print(dev.write(args.arquivo, conteudo, yes=args.yes))
    elif args.cmd == "run":
        argv = list(args.argv)
        if argv and argv[0] == "--":
            argv = argv[1:]
        print(dev.run(argv, yes=args.yes))
    elif args.cmd == "deploy":
        print(dev.deploy(yes=args.yes))
    elif args.cmd == "autopilot":
        print(dev.autopilot(yes=args.yes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
