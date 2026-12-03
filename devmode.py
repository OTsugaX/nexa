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
    python devmode.py run --yes -- python -m compileall -q .
    python devmode.py test
    python devmode.py deploy --yes
    python devmode.py autopilot          # diagnostico, nao muda nada
    python devmode.py autopilot --yes    # reinicia so se o teste passar e o servico cair

Regras:
- leitura/escrita bloqueada em caminhos internos e segredos (exceto ``.gitignore``)
- escrita sempre faz backup em ``devmode-backups/``
- comandos com ``shell=False`` e timeout
- cada acao vira uma linha JSON em ``logs/devmode.log``
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import config
import observability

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

COMMAND_ALLOWLIST = frozenset({
    "status", "selfcheck", "test", "read", "write", "run", "deploy",
    "autopilot", "health", "incident", "rollback",
})


class DevError(RuntimeError):
    pass


class DevMode:
    def __init__(self, root: Path | str | None = None, service: str | None = None,
                 allow_restart: bool | None = None):
        self.root = Path(root or config.DEV_ROOT).resolve()
        self.service = service or config.DEV_SERVICE
        self.allow_restart = config.DEV_ALLOW_RESTART if allow_restart is None else allow_restart
        self.backup_dir = self.root / "devmode-backups"
        if self.root == Path(config.DEV_ROOT):
            self.log_path = Path(config.DEVMODE_LOG)
        else:
            self.log_path = self.root / "logs" / "devmode.log"
        self.autopilot_state_path = self.root / "logs" / "autopilot-state.json"

    # ------------------------------------------------------------ segurança
    def _caminho(self, nome: str) -> Path:
        p = (self.root / nome).resolve()
        try:
            relativo = p.relative_to(self.root)
        except ValueError:
            raise DevError(f"fora da raiz: {nome}") from None

        entrada = Path(nome)
        if entrada.is_absolute():
            try:
                componentes_entrada = entrada.relative_to(self.root).parts
            except ValueError:
                componentes_entrada = ()
        else:
            componentes_entrada = entrada.parts
        componentes = componentes_entrada + relativo.parts
        if any(parte.startswith(".") and parte != ".gitignore"
               for parte in componentes if parte not in (".", "..")):
            raise DevError(f"arquivo sensivel/bloqueado: {nome}")
        if (relativo.parts[:1] in ((".git",), ("devmode-backups",), ("logs",))
                or relativo.parts[:2] == ("data", "cache")):
            raise DevError(f"diretorio bloqueado: {nome}")
        if p.name in SENSIVEIS:
            raise DevError(f"arquivo sensivel/bloqueado: {nome}")
        if p.name.endswith(SENSIVEIS_SUFIXO):
            raise DevError(f"arquivo sensivel/bloqueado: {nome}")
        return p

    def _assert_safe_log_path(self, path: Path) -> None:
        root = self.root.resolve()
        logs = (root / "logs").resolve()
        try:
            lexical = path.absolute()
            lexical.relative_to(root)
        except ValueError:
            raise DevError(f"log fora da raiz: {path}") from None
        try:
            lexical.relative_to(logs)
        except ValueError:
            raise DevError(f"log fora do diretorio permitido: {path}") from None

        current = root
        try:
            for component in lexical.relative_to(root).parts:
                current = current / component
                if current.is_symlink():
                    raise DevError(f"log symlink bloqueado: {path}")
        except ValueError:
            raise DevError(f"log fora da raiz: {path}") from None

        try:
            resolved = lexical.resolve()
            resolved.relative_to(root)
        except (OSError, RuntimeError, ValueError):
            raise DevError(f"log redireciona fora da raiz: {path}") from None
        if lexical.exists() and (not lexical.is_file() or lexical.is_dir()):
            raise DevError(f"log nao e arquivo regular: {path}")

    def _log(self, acao: str, ok: bool, detalhe: str = "") -> None:
        try:
            self._assert_safe_log_path(self.log_path)
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "acao": acao,
                    "ok": ok,
                    "detalhe": observability.redact_text(detalhe)[:500],
                }, ensure_ascii=False) + "\n")
        except OSError as error:
            raise DevError(f"falha na auditoria ({type(error).__name__})") from error

    def _write_bytes_atomic(self, path: Path, conteudo: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporario = path.with_name(
            f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp"
        )
        try:
            with temporario.open("wb") as stream:
                stream.write(conteudo)
                stream.flush()
                os.fsync(stream.fileno())
            temporario.replace(path)
        except OSError:
            temporario.unlink(missing_ok=True)
            raise

    def _create_backup(self, target: Path, conteudo: bytes | None) -> str:
        backup_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000_000:09d}"
        pasta = self.backup_dir / backup_id
        pasta.mkdir(parents=True, exist_ok=False)
        rel = target.relative_to(self.root).as_posix()
        digest = hashlib.sha256(conteudo).hexdigest() if conteudo is not None else None
        if conteudo is not None:
            arquivo = pasta / "snapshot" / rel
            arquivo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, arquivo)
            if arquivo.read_bytes() != conteudo:
                raise DevError("backup nao confere; escrita cancelada")
        manifest = {
            "version": 1,
            "target": rel,
            "exists": conteudo is not None,
            "sha256": digest,
        }
        manifesto = pasta / "manifest.json"
        self._write_bytes_atomic(
            manifesto, json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        )
        if json.loads(manifesto.read_text(encoding="utf-8")) != manifest:
            raise DevError("manifesto do backup nao confere; escrita cancelada")
        self._log("backup-verified", True, f"backup_id={backup_id} target={rel}")
        return backup_id

    # ------------------------------------------------------------ leitura
    def read(self, nome: str, limite: int = 200_000) -> str:
        self._log("read-request", True, nome)
        p = self._caminho(nome)
        if not p.is_file():
            self._log("read", False, nome)
            raise DevError(f"nao existe: {nome}")
        try:
            dados = p.read_bytes()[:limite]
            self._log("read", True, nome)
            return dados.decode("utf-8", "replace")
        except OSError as error:
            self._log("read", False, nome)
            raise DevError(f"falha na leitura ({type(error).__name__})") from error

    # ------------------------------------------------------------ escrita
    def write(self, nome: str, conteudo: str, yes: bool = False) -> str:
        self._log("write-request", True, nome)
        p = self._caminho(nome)
        if p.exists() and not p.is_file():
            self._log("write", False, nome)
            raise DevError("destino nao e arquivo regular")
        try:
            antigo = p.read_bytes() if p.is_file() else None
            novo = conteudo.encode("utf-8")
        except OSError as error:
            self._log("write", False, nome)
            raise DevError(f"falha ao preparar escrita ({type(error).__name__})") from error
        if antigo == novo:
            self._log("write-noop", True, nome)
            return "sem mudancas"
        diff = "".join(difflib.unified_diff(
            antigo.decode("utf-8", "replace").splitlines(keepends=True)
            if antigo is not None else [],
            conteudo.splitlines(keepends=True),
            fromfile=f"a/{nome}",
            tofile=f"b/{nome}",
        ))
        if not yes:
            self._log("write-dry", True, nome)
            return "DRY-RUN (use --yes para gravar)\n" + diff[:6000]
        self._log("write-start", True, nome)
        try:
            backup_id = self._create_backup(p, antigo)
            self._write_bytes_atomic(p, novo)
        except (OSError, DevError) as error:
            self._log("write", False, f"{nome}: {type(error).__name__}")
            if isinstance(error, DevError):
                raise
            raise DevError(f"falha na escrita ({type(error).__name__})") from error
        self._log("write", True, f"{nome} backup_id={backup_id}")
        return f"gravado: {nome}\nbackup_id: {backup_id}\n" + diff[:6000]

    def rollback(self, nome: str, backup_id: str, yes: bool = False) -> str:
        self._log("rollback-request", True, f"{nome} backup_id={backup_id}")
        target = self._caminho(nome)
        if not re.fullmatch(r"\d{8}-\d{6}-\d{9}", backup_id):
            raise DevError("backup_id invalido")
        pasta = (self.backup_dir / backup_id).resolve()
        if pasta.parent != self.backup_dir.resolve() or not pasta.is_dir():
            raise DevError("backup nao encontrado")
        manifesto = pasta / "manifest.json"
        if manifesto.is_symlink() or not manifesto.is_file():
            raise DevError("manifesto do backup indisponivel")
        try:
            data = json.loads(manifesto.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DevError(f"backup invalido ({type(error).__name__})") from error
        rel = target.relative_to(self.root).as_posix()
        if (not isinstance(data, dict) or data.get("version") != 1
                or data.get("target") != rel or not isinstance(data.get("exists"), bool)):
            raise DevError("backup nao corresponde ao destino")

        conteudo = None
        if data["exists"]:
            arquivo = pasta / "snapshot" / rel
            if arquivo.is_symlink() or not arquivo.is_file():
                raise DevError("arquivo do backup indisponivel")
            try:
                conteudo = arquivo.read_bytes()
            except OSError as error:
                raise DevError(f"backup indisponivel ({type(error).__name__})") from error
            if hashlib.sha256(conteudo).hexdigest() != data.get("sha256"):
                raise DevError("backup corrompido; rollback cancelado")

        if target.exists() and not target.is_file():
            raise DevError("destino nao e arquivo regular")
        try:
            atual = target.read_bytes() if target.is_file() else None
        except OSError as error:
            raise DevError(f"destino indisponivel ({type(error).__name__})") from error
        if atual == conteudo:
            self._log("rollback-noop", True, f"{rel} backup_id={backup_id}")
            return "sem mudancas"
        if not yes:
            self._log("rollback-dry", True, f"{rel} backup_id={backup_id}")
            return f"DRY-RUN (use --yes para restaurar backup {backup_id})"

        self._log("rollback-start", True, f"{rel} backup_id={backup_id}")
        if target.exists() and not target.is_file():
            self._log("rollback", False, f"{rel}: destino nao regular")
            raise DevError("destino nao e arquivo regular")
        try:
            recovery_id = self._create_backup(target, atual)
            if conteudo is None:
                target.unlink(missing_ok=True)
            else:
                self._write_bytes_atomic(target, conteudo)
        except (OSError, DevError) as error:
            self._log("rollback", False, f"{rel}: {type(error).__name__}")
            if isinstance(error, DevError):
                raise
            raise DevError(f"falha no rollback ({type(error).__name__})") from error
        self._log(
            "rollback", True,
            f"{rel} backup_id={backup_id} recovery_backup_id={recovery_id}",
        )
        return f"restaurado: {rel}\nbackup_atual: {recovery_id}"

    # ------------------------------------------------------------ comandos
    def _validate_git_read_arguments(self, argv: list[str]) -> bool:
        if "--no-index" in argv or any(
            arg.startswith("--no-index=") for arg in argv
        ):
            raise DevError("git diff --no-index bloqueado")
        if any(arg in {"--ext-diff", "--textconv"}
               or arg.startswith("--output=") for arg in argv):
            return False

        subcommand = argv[1]
        if subcommand not in {"status", "diff", "log", "show", "rev-parse"}:
            return False
        for arg in argv[2:]:
            if arg in {"-C", "--git-dir", "--work-tree", "--output", "-o",
                       "--paginate", "--no-pager"}:
                return False
            if arg.startswith("--output="):
                return False
            if arg.startswith("-"):
                continue
            if subcommand in {"log", "show", "rev-parse"}:
                if arg.startswith(("HEAD", "origin/", "refs/")):
                    continue
            try:
                resolved = (self.root / arg).resolve()
                resolved.relative_to(self.root)
            except (OSError, RuntimeError, ValueError):
                raise DevError(f"git path operand fora da raiz: {arg}") from None
            if ".." in Path(arg).parts:
                raise DevError(f"git path operand fora da raiz: {arg}")
            if resolved.is_symlink():
                raise DevError(f"git path operand symlink bloqueado: {arg}")
        return True

    def _read_only_command(self, exe: str, argv: list[str]) -> bool:
        normalized = [exe, *argv[1:]]
        if exe == "git" and len(argv) > 1:
            try:
                return self._validate_git_read_arguments(argv)
            except DevError:
                raise
        if exe == "systemctl" and len(argv) == 4:
            return normalized in (
                ["systemctl", "--user", "status", self.service],
                ["systemctl", "--user", "is-active", self.service],
                ["systemctl", "--user", "show", self.service],
            )
        if exe != "journalctl":
            return False
        index = 1
        while index < len(argv):
            arg = argv[index]
            if arg in {"--user", "--no-pager"}:
                index += 1
                continue
            if arg in {"-u", "-n", "-p"} and index + 1 < len(argv):
                value = argv[index + 1]
                if arg == "-u" and value != self.service:
                    return False
                if arg == "-n":
                    try:
                        if not 1 <= int(value) <= 1000:
                            return False
                    except ValueError:
                        return False
                if arg == "-p" and value not in {
                    "emerg", "alert", "crit", "err", "warning", "notice", "info", "debug",
                }:
                    return False
                index += 2
                continue
            return False
        return True

    def run(self, argv: list[str], yes: bool = False, timeout: int = 120) -> str:
        if not argv:
            raise DevError("comando vazio")
        exe = Path(argv[0]).name
        if re.fullmatch(r"python3(?:\.\d+)?", exe):
            exe = "python3"
        if exe not in ALLOW_PREFIX:
            self._log("run-denied", False, f"comando={exe}")
            raise DevError(f"comando nao permitido: {exe}")
        if exe in ("python", "python3"):
            if "-c" in argv:
                self._log("run-denied", False, "python -c")
                raise DevError("python -c bloqueado; use um arquivo do projeto")
            if "-m" in argv:
                modulo = argv[argv.index("-m") + 1] if argv.index("-m") + 1 < len(argv) else ""
                if modulo not in {"compileall", "unittest", "py_compile", "pytest"}:
                    self._log("run-denied", False, f"modulo={modulo}")
                    raise DevError(f"modulo python nao permitido: {modulo}")
            elif len(argv) > 1 and not argv[1].startswith("-"):
                try:
                    self._caminho(argv[1])
                except DevError:
                    self._log("run-denied", False, "python script fora da raiz")
                    raise
        if exe == "git" and len(argv) > 1 and argv[1] not in ALLOW_PREFIX["git"]:
            self._log("run-denied", False, f"git={argv[1]}")
            raise DevError(f"subcomando git nao permitido: {argv[1]}")
        if exe in ("systemctl",) and "restart" in argv and not self.allow_restart:
            self._log("run-denied", False, "restart bloqueado pela configuracao")
            raise DevError("restart bloqueado: defina NEXA_DEV_ALLOW_RESTART=1")
        if exe == "systemctl" and "restart" in argv and argv != [
            "systemctl", "--user", "restart", self.service,
        ]:
            self._log("run-denied", False, "restart fora do servico configurado")
            raise DevError("restart permitido somente para o servico configurado")
        if exe == "systemctl" and "restart" not in argv and not self._read_only_command(exe, argv):
            self._log("run-denied", False, "systemctl fora da allowlist")
            raise DevError("comando systemctl nao permitido")
        if exe == "journalctl" and not self._read_only_command(exe, argv):
            self._log("run-denied", False, "journalctl fora da allowlist")
            raise DevError("argumentos journalctl nao permitidos")
        if exe in ("git",) and any(a in argv for a in ("add", "commit")) and not yes:
            self._log("run-denied", False, "git add/commit sem --yes")
            raise DevError("git add/commit exige --yes")
        if exe in ("systemctl",) and "restart" in argv and not yes:
            self._log("run-denied", False, "restart sem --yes")
            raise DevError("restart exige --yes")
        if not self._read_only_command(exe, argv) and not yes:
            self._log("run-dry", True, " ".join(argv)[:300])
            return "DRY-RUN (use --yes para executar)"

        # bloqueia metacaracteres de shell; nao usamos shell=True de qualquer forma
        for arg in argv:
            if re.search(r"[;&|`$><\n]", arg):
                self._log("run-denied", False, f"argumento={arg!r}")
                raise DevError(f"argumento suspeito: {arg!r}")

        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", str(Path.home())),
            "LANG": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
            "NEXA_HOME": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for chave in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "TZ"):
            if os.environ.get(chave):
                env[chave] = os.environ[chave]
        descricao = " ".join(argv)[:300]
        self._log("run-start", True, descricao)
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
            self._log("run", False, f"{descricao}: timeout")
            return f"TIMEOUT ({timeout}s)"
        except OSError as error:
            self._log("run", False, f"{descricao}: {type(error).__name__}")
            return f"ERROR ({type(error).__name__})"
        saida = (proc.stdout or "") + (proc.stderr or "")
        self._log("run", proc.returncode == 0, f"{descricao}: rc={proc.returncode}")
        return f"rc={proc.returncode}\n{saida[-12000:]}"

    # ------------------------------------------------------------ testes
    def test_resultado(self) -> tuple[bool, str]:
        partes = []
        partes.append("== compilacao em memoria")
        alvos = sorted(self.root.glob("*.py"))
        testes_dir = self.root / "tests"
        if testes_dir.is_dir():
            alvos += sorted(testes_dir.glob("*.py"))
        try:
            for path in alvos:
                compile(path.read_text(encoding="utf-8"), str(path), "exec")
        except (OSError, SyntaxError, UnicodeDecodeError) as error:
            self._log("compile-check", False, type(error).__name__)
            partes.append(f"falha: {type(error).__name__}")
            return False, "\n".join(partes)
        self._log("compile-check", True, f"arquivos={len(alvos)}")
        partes.append(f"ok ({len(alvos)} arquivos)")
        ok = True
        if testes_dir.is_dir():
            partes.append("== unittest")
            saida = self.run(
                [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
                yes=True,
            )
            partes.append(saida)
            ok = saida.startswith("rc=0")
        return ok, "\n".join(partes)

    def test(self) -> str:
        return self.test_resultado()[1]

    # ------------------------------------------------------------ status
    def status(self) -> dict:
        svc = self.run(["systemctl", "--user", "is-active", self.service]).strip()
        match = re.match(r"rc=(\d+)\n(.*)", svc, re.DOTALL)
        if match:
            return_code = int(match.group(1))
            state = match.group(2).strip().splitlines()[-1:] or ["unknown"]
            state = state[0]
            if return_code == 0 and state == "active":
                service_state = "active"
            elif return_code == 3 and state in {"inactive", "failed"}:
                service_state = state
            else:
                service_state = "unknown"
        else:
            service_state = svc.splitlines()[-1] if svc else "unknown"
        disco = shutil.disk_usage(self.root)
        return observability.redact({
            "root": "[redacted]",
            "python": sys.version.split()[0],
            "servico": service_state,
            "disco_livre_gb": round(disco.free / 1e9, 2),
            "arquivos": len(list(self.root.glob("*.py"))),
            "config": config.resumo(),
            "observabilidade": observability.read_snapshot(config.OBSERVABILITY_FILE),
        })

    def health(self, now: float | None = None) -> dict:
        self._log("health-request", True)
        heartbeat = self.root / "heartbeat"
        current = time.time() if now is None else float(now)
        limit = config.DEV_HEARTBEAT_LIMIT
        try:
            modified = heartbeat.stat().st_mtime
        except FileNotFoundError:
            result = {
                "ok": False,
                "heartbeat": "missing",
                "age_seconds": None,
                "limit_seconds": limit,
            }
        except OSError as error:
            self._log("health", False, type(error).__name__)
            raise DevError(f"health check falhou ({type(error).__name__})") from error
        else:
            age = max(0, int(current - modified))
            fresh = modified <= current + 5 and age <= limit
            result = {
                "ok": fresh,
                "heartbeat": "ok" if fresh else "stale",
                "age_seconds": age,
                "limit_seconds": limit,
            }
        self._log("health", result["ok"], result["heartbeat"])
        return result

    @staticmethod
    def _incident_record(line: str, source: str) -> dict | None:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            return {
                "timestamp": "",
                "source": source,
                "event": "unparsed log record",
                "result": "failure",
                "details": "linha JSON invalida",
            }
        if not isinstance(record, dict):
            return None

        if "event" in record:
            event = observability.redact_text(str(record.get("event", "")))
            result = str(record.get("result", "info"))
            details = record.get("details", {})
            timestamp = record.get("timestamp")
        else:
            event = observability.redact_text(str(record.get("acao", "")))
            result = "success" if record.get("ok") is True else (
                "failure" if record.get("ok") is False else "info"
            )
            details = record.get("detalhe", "")
            timestamp = record.get("ts")

        searchable = f"{event} {result} {details}".lower()
        important = (
            result in {"failure", "error"}
            or any(word in searchable for word in (
                "restart", "autopilot", "crash", "exception", "timeout",
                "reconnect", "rollback", "write",
            ))
        )
        if not important:
            return None
        if isinstance(details, dict):
            safe_details = observability.redact(details)
        else:
            safe_details = observability.redact_text(str(details))
        return {
            "timestamp": observability.redact_text(str(timestamp or "")),
            "source": source,
            "event": event[:256],
            "result": result[:32],
            "details": safe_details,
        }

    def incident(self, limit: int = 50) -> dict:
        self._log("incident-request", True, f"limit={limit}")
        if not 1 <= limit <= 100:
            raise DevError("limit deve ficar entre 1 e 100")
        paths = (
            self.root / "logs" / "chat_daemon.out.old",
            self.root / "logs" / "chat_daemon.out",
            Path(str(self.log_path) + ".old"),
            self.log_path,
        )
        timeline = []
        for path in paths:
            try:
                self._assert_safe_log_path(path)
            except DevError:
                self._log("incident", False, f"log bloqueado: {path.name}")
                raise
            try:
                with path.open("rb") as stream:
                    stream.seek(0, os.SEEK_END)
                    stream.seek(max(0, stream.tell() - 256_000))
                    raw = stream.read(256_000)
            except FileNotFoundError:
                continue
            except OSError as error:
                self._log("incident", False, type(error).__name__)
                raise DevError(f"leitura de incidente falhou ({type(error).__name__})") from error
            for line in raw.decode("utf-8", "replace").splitlines()[-500:]:
                record = self._incident_record(line, path.name)
                if record:
                    timeline.append(record)
        timeline.sort(key=lambda item: item["timestamp"])
        timeline = timeline[-limit:]

        check = self.health()
        if not check["ok"]:
            recommendation = (
                "Heartbeat ausente ou atrasado: verificar localmente o daemon e os "
                "eventos recentes antes de qualquer reinicio."
            )
        elif any(item["result"] == "failure" for item in timeline):
            recommendation = (
                "Revisar a primeira falha na linha do tempo, corrigir sua causa e "
                "confirmar o health check antes de reabilitar a automacao."
            )
        elif timeline:
            recommendation = (
                "Revisar a sequencia operacional e confirmar health e testes; "
                "nenhuma acao automatica foi executada."
            )
        else:
            recommendation = (
                "Nenhum evento operacional relevante foi encontrado nos logs locais; "
                "confirmar health e testes offline."
            )
        self._log("incident", True, f"eventos={len(timeline)}")
        return {"timeline": timeline, "recommendation": recommendation}

    def selfcheck_resultado(self) -> tuple[bool, str]:
        linhas = ["== status", json.dumps(self.status(), ensure_ascii=False, indent=2)]
        linhas.append("== testes")
        testes_ok, testes = self.test_resultado()
        linhas.append(testes)
        linhas.append("== git")
        git = self.run(["git", "status", "--short"])
        linhas.append(git)
        return testes_ok and git.startswith("rc=0"), "\n".join(linhas)

    def selfcheck(self) -> str:
        return self.selfcheck_resultado()[1]

    def _load_autopilot_state(self) -> dict:
        default = {
            "version": 1,
            "attempts": 0,
            "last_attempt_at": None,
            "next_attempt_at": None,
            "open_until": None,
            "last_error": None,
        }
        try:
            raw = self.autopilot_state_path.read_bytes()
        except FileNotFoundError:
            return default
        except OSError as error:
            raise DevError(f"estado do autopilot indisponivel ({type(error).__name__})") from error
        if len(raw) > 8192:
            raise DevError("estado do autopilot excede o limite")
        try:
            state = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DevError("estado do autopilot invalido; inspecione antes de continuar") from error
        if (not isinstance(state, dict) or state.get("version") != 1
                or not isinstance(state.get("attempts"), int)
                or not 0 <= state["attempts"] <= config.DEV_AUTOPILOT_MAX_ATTEMPTS):
            raise DevError("estado do autopilot invalido; inspecione antes de continuar")
        for key in ("last_attempt_at", "next_attempt_at", "open_until"):
            value = state.get(key)
            if value is not None and (
                not isinstance(value, (int, float)) or not 0 <= value < float("inf")
            ):
                raise DevError("estado do autopilot invalido; inspecione antes de continuar")
        if state.get("last_error") is not None and not isinstance(state["last_error"], str):
            raise DevError("estado do autopilot invalido; inspecione antes de continuar")
        if state.get("last_error") is not None:
            state["last_error"] = observability.redact_text(state["last_error"])
        return {**default, **state}

    def _save_autopilot_state(self, state: dict) -> None:
        self._log("autopilot-state-start", True, f"attempts={state['attempts']}")
        self._write_bytes_atomic(
            self.autopilot_state_path,
            json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        )
        self._log("autopilot-state", True, f"attempts={state['attempts']}")

    @staticmethod
    def _is_active(output: str) -> bool:
        return output.startswith("rc=0") and output.rstrip().splitlines()[-1:] == ["active"]

    def autopilot(self, yes: bool = False, now: float | None = None) -> str:
        current = time.time() if now is None else float(now)
        self._log("autopilot-request", True, f"yes={yes}")
        st = self.status()
        service_state = st.get("servico")
        ativo = service_state == "active"
        inativo = service_state in {"inactive", "failed"}
        testes_ok, testes = self.test_resultado()
        state = self._load_autopilot_state()
        acao = "nada"
        circuit = "closed"
        ok = testes_ok and ativo

        if inativo:
            open_until = state["open_until"]
            if open_until is not None and current < open_until:
                circuit = "open"
                acao = f"circuito aberto ate {int(open_until)}"
            elif state["next_attempt_at"] is not None and current < state["next_attempt_at"]:
                acao = f"backoff ativo ate {int(state['next_attempt_at'])}"
            elif not yes:
                acao = "dry-run: servico inativo; use --yes para autorizar tentativa"
            elif not self.allow_restart:
                acao = "restart bloqueado: defina NEXA_DEV_ALLOW_RESTART=1"
            elif not testes_ok:
                acao = "restart bloqueado: testes falharam"
            else:
                em_probe = open_until is not None and current >= open_until
                tentativas = 0 if em_probe else state["attempts"]
                tentativas += 1
                tentativa_state = {
                    **state,
                    "attempts": tentativas,
                    "last_attempt_at": current,
                    "next_attempt_at": current + config.DEV_AUTOPILOT_BACKOFF_BASE,
                    "open_until": None,
                    "last_error": None,
                }
                self._save_autopilot_state(tentativa_state)
                state = tentativa_state
                restart = self.run(
                    ["systemctl", "--user", "restart", self.service], yes=True
                )
                verification = ""
                if restart.startswith("rc=0"):
                    verification = self.run(
                        ["systemctl", "--user", "is-active", self.service]
                    )
                if restart.startswith("rc=0") and self._is_active(verification):
                    state = {
                        **tentativa_state,
                        "attempts": 0,
                        "next_attempt_at": None,
                        "open_until": None,
                        "last_error": None,
                    }
                    self._save_autopilot_state(state)
                    acao = "restart confirmado; circuito resetado"
                    ok = True
                else:
                    failure = restart if not restart.startswith("rc=0") else verification
                    if em_probe or tentativas >= config.DEV_AUTOPILOT_MAX_ATTEMPTS:
                        open_until = current + config.DEV_AUTOPILOT_COOLDOWN
                        circuit = "open"
                        next_attempt = open_until
                    else:
                        delay = min(
                            config.DEV_AUTOPILOT_BACKOFF_BASE * (2 ** (tentativas - 1)),
                            config.DEV_AUTOPILOT_BACKOFF_MAX,
                        )
                        open_until = None
                        next_attempt = current + delay
                    erro = observability.redact_text(failure)[:300]
                    state = {
                        **tentativa_state,
                        "next_attempt_at": next_attempt,
                        "open_until": open_until,
                        "last_error": erro,
                    }
                    self._save_autopilot_state(state)
                    acao = f"restart falhou; {circuit if circuit == 'open' else f'backoff {int(next_attempt)}'}"
                    ok = False
        elif not ativo:
            acao = "estado do servico indisponivel; nenhum restart foi tentado"
            ok = False

        elif state["attempts"] or state["open_until"] is not None:
            if yes:
                acao = "servico ativo; circuito resetado"
                state = {
                    **state,
                    "attempts": 0,
                    "next_attempt_at": None,
                    "open_until": None,
                    "last_error": None,
                }
                self._save_autopilot_state(state)
            else:
                acao = "servico ativo; reset do circuito pendente de --yes"

        if not ativo and state["open_until"] is not None and current >= state["open_until"]:
            circuit = "half-open"
        elif not ativo and state["open_until"] is not None:
            circuit = "open"
        details = {
            "circuit": circuit,
            "attempts": state["attempts"],
            "max_attempts": config.DEV_AUTOPILOT_MAX_ATTEMPTS,
            "next_attempt_at": state["next_attempt_at"],
            "open_until": state["open_until"],
            "last_error": state["last_error"],
        }
        self._log("autopilot-result", ok, f"circuit={circuit}; action={acao}")
        return json.dumps({
            "status": st,
            "testes_ok": testes_ok,
            "testes": observability.redact_text(testes[-4000:]),
            "acao": acao,
            "autopilot": details,
            "ok": ok,
        }, ensure_ascii=False, indent=2)

    # ------------------------------------------------------------ deploy
    def deploy(self, yes: bool = False) -> str:
        self._log("deploy-request", True, f"yes={yes}")
        if not yes:
            return "DRY-RUN: rode os testes e reinicie o servico com --yes"
        testes_ok, testes = self.test_resultado()
        if not testes_ok:
            self._log("deploy", False, "testes falharam")
            return "DEPLOY ABORTADO: teste falhou\n" + testes[-4000:]
        if not self.allow_restart:
            self._log("deploy", False, "NEXA_DEV_ALLOW_RESTART=1 nao configurado")
            return "DEPLOY ABORTADO: NEXA_DEV_ALLOW_RESTART=1 nao configurado"
        restart = self.run(["systemctl", "--user", "restart", self.service], yes=True)
        if not restart.startswith("rc=0"):
            self._log("deploy", False, "restart falhou")
            return testes + "\nDEPLOY FALHOU:\n" + restart
        verification = self.run(["systemctl", "--user", "is-active", self.service])
        if not self._is_active(verification):
            self._log("deploy", False, "servico nao ficou ativo")
            return testes + "\nDEPLOY FALHOU: servico nao ficou ativo\n" + verification
        self._log("deploy", True, "restart confirmado")
        return testes + "\n" + restart + "\n" + verification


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

    sub.add_parser("health")
    p_incident = sub.add_parser("incident")
    p_incident.add_argument("--limit", type=int, default=50)

    p_rollback = sub.add_parser("rollback")
    p_rollback.add_argument("arquivo")
    p_rollback.add_argument("--backup", required=True)
    p_rollback.add_argument("--yes", action="store_true")

    args = ap.parse_args()
    if args.cmd not in COMMAND_ALLOWLIST:
        ap.error(f"comando nao permitido: {args.cmd}")
    dev = DevMode(root=args.root, service=args.service)

    try:
        if args.cmd == "status":
            print(json.dumps(dev.status(), ensure_ascii=False, indent=2))
        elif args.cmd == "selfcheck":
            ok, output = dev.selfcheck_resultado()
            print(output)
            return 0 if ok else 1
        elif args.cmd == "test":
            ok, output = dev.test_resultado()
            print(output)
            return 0 if ok else 1
        elif args.cmd == "read":
            print(dev.read(args.arquivo))
        elif args.cmd == "write":
            dev._log("write-source-request", True, args.origem)
            try:
                conteudo = Path(args.origem).read_text(encoding="utf-8")
            except OSError as error:
                dev._log("write-source", False, type(error).__name__)
                raise
            print(dev.write(args.arquivo, conteudo, yes=args.yes))
        elif args.cmd == "run":
            argv = list(args.argv)
            if argv and argv[0] == "--":
                argv = argv[1:]
            output = dev.run(argv, yes=args.yes)
            print(output)
            if output.startswith("TIMEOUT") or output.startswith("ERROR"):
                return 1
            match = re.match(r"rc=(\d+)", output)
            return int(match.group(1)) if match else 0
        elif args.cmd == "deploy":
            output = dev.deploy(yes=args.yes)
            print(output)
            return 1 if output.startswith(("DEPLOY ABORTADO", "DEPLOY FALHOU")) else 0
        elif args.cmd == "autopilot":
            output = dev.autopilot(yes=args.yes)
            print(output)
            return 0 if json.loads(output).get("ok") else 1
        elif args.cmd == "health":
            output = dev.health()
            print(json.dumps(output, ensure_ascii=False, indent=2))
            return 0 if output["ok"] else 1
        elif args.cmd == "incident":
            print(json.dumps(dev.incident(args.limit), ensure_ascii=False, indent=2))
        elif args.cmd == "rollback":
            print(dev.rollback(args.arquivo, args.backup, yes=args.yes))
        return 0
    except DevError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"ERROR: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
