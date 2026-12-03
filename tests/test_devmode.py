import sys
import tempfile
import unittest
import json
import os
import contextlib
import io
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import devmode


class TestDevMode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "watch_bot.py").write_text("print('oi')\n", encoding="utf-8")
        self.dev = devmode.DevMode(root=self.root, service="nexa-chat.service")

    def tearDown(self):
        self.tmp.cleanup()

    def test_read_dentro_da_raiz(self):
        self.assertIn("print('oi')", self.dev.read("watch_bot.py"))
        self.assertIn("print('oi')", self.dev.read(str(self.root / "watch_bot.py")))

    def test_path_traversal_bloqueado(self):
        with self.assertRaises(devmode.DevError):
            self.dev._caminho("../fora")
        with self.assertRaises(devmode.DevError):
            self.dev.read("../etc/passwd")

    def test_componentes_internos_bloqueados(self):
        for nome in (".git/config", ".git/hooks/pre-commit", ".privado/config"):
            with self.subTest(nome=nome), self.assertRaises(devmode.DevError):
                self.dev._caminho(nome)

    def test_diretorios_internos_bloqueados(self):
        for nome in ("devmode-backups/arquivo", "logs/devmode.log", "data/cache/arquivo"):
            with self.subTest(nome=nome), self.assertRaises(devmode.DevError):
                self.dev._caminho(nome)

    def test_gitignore_permitido(self):
        self.assertEqual(self.dev._caminho(".gitignore"), self.root / ".gitignore")

    def test_symlink_fora_da_raiz_bloqueado(self):
        link = self.root / "fora"
        link.symlink_to("/etc/passwd")
        with self.assertRaises(devmode.DevError):
            self.dev._caminho("fora")

    def test_segredo_bloqueado(self):
        (self.root / "discord_webhook.txt").write_text("https://x", encoding="utf-8")
        with self.assertRaises(devmode.DevError):
            self.dev.read("discord_webhook.txt")
        with self.assertRaises(devmode.DevError):
            self.dev.write("discord_webhook.txt", "x", yes=True)

    def test_write_faz_backup(self):
        saida = self.dev.write("watch_bot.py", "print('novo')\n", yes=True)
        self.assertIn("gravado", saida)
        backups = list((self.root / "devmode-backups").rglob("watch_bot.py"))
        self.assertTrue(backups)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "print('oi')\n")
        manifest = json.loads((backups[0].parent.parent / "manifest.json").read_text())
        self.assertEqual(manifest["target"], "watch_bot.py")
        self.assertTrue(manifest["exists"])
        self.assertTrue(manifest["sha256"])

    def test_write_dry_run_nao_altera(self):
        antes = (self.root / "watch_bot.py").read_text(encoding="utf-8")
        saida = self.dev.write("watch_bot.py", "print('novo')\n", yes=False)
        self.assertIn("DRY-RUN", saida)
        self.assertEqual((self.root / "watch_bot.py").read_text(encoding="utf-8"), antes)

    def test_write_requer_auditoria_antes_de_alterar(self):
        with patch.object(self.dev, "_log", side_effect=devmode.DevError("audit")):
            with self.assertRaises(devmode.DevError):
                self.dev.write("watch_bot.py", "alterado\n", yes=True)
        self.assertEqual((self.root / "watch_bot.py").read_text(), "print('oi')\n")

    def test_write_cancela_se_backup_nao_confere(self):
        with patch.object(
            devmode.shutil,
            "copy2",
            side_effect=lambda _src, dst: Path(dst).write_text("corrompido"),
        ):
            with self.assertRaisesRegex(devmode.DevError, "backup nao confere"):
                self.dev.write("watch_bot.py", "alterado\n", yes=True)
        self.assertEqual((self.root / "watch_bot.py").read_text(), "print('oi')\n")

    def test_rollback_restores_verified_backup_and_is_dry_run_by_default(self):
        result = self.dev.write("watch_bot.py", "print('alterado')\n", yes=True)
        backup_id = result.split("backup_id: ", 1)[1].splitlines()[0]

        dry_run = self.dev.rollback("watch_bot.py", backup_id)
        self.assertIn("DRY-RUN", dry_run)
        self.assertEqual((self.root / "watch_bot.py").read_text(), "print('alterado')\n")

        restored = self.dev.rollback("watch_bot.py", backup_id, yes=True)
        self.assertIn("restaurado", restored)
        self.assertEqual((self.root / "watch_bot.py").read_text(), "print('oi')\n")

    def test_rollback_of_created_file_removes_it_only_with_yes(self):
        result = self.dev.write("new.txt", "created\n", yes=True)
        backup_id = result.split("backup_id: ", 1)[1].splitlines()[0]
        self.dev.rollback("new.txt", backup_id)
        self.assertTrue((self.root / "new.txt").exists())
        self.dev.rollback("new.txt", backup_id, yes=True)
        self.assertFalse((self.root / "new.txt").exists())

    def test_rollback_rejects_modified_backup(self):
        result = self.dev.write("watch_bot.py", "print('alterado')\n", yes=True)
        backup_id = result.split("backup_id: ", 1)[1].splitlines()[0]
        (self.root / "devmode-backups" / backup_id / "snapshot" / "watch_bot.py").write_text(
            "tampered"
        )
        with self.assertRaises(devmode.DevError):
            self.dev.rollback("watch_bot.py", backup_id, yes=True)

    def test_comando_fora_da_allowlist(self):
        with self.assertRaises(devmode.DevError):
            self.dev.run(["rm", "-rf", "/"])

    def test_git_diff_no_index_is_never_passed_to_subprocess(self):
        with patch.object(devmode.subprocess, "run") as process:
            with self.assertRaises(devmode.DevError):
                self.dev.run(
                    ["git", "diff", "--no-index", "a.txt", "/tmp/outside.txt"],
                )
        process.assert_not_called()

    def test_git_safe_command_rejects_outside_root_operand_before_subprocess(self):
        outside = Path(self.tmp.name).parent / "outside-git-target.txt"
        outside.write_text("outside")
        try:
            with patch.object(devmode.subprocess, "run") as process:
                with self.assertRaises(devmode.DevError):
                    self.dev.run(
                        ["git", "diff", "--", str(outside)],
                    )
            process.assert_not_called()
        finally:
            outside.unlink(missing_ok=True)

    def test_systemctl_nao_pode_alterar_outro_servico(self):
        self.dev.allow_restart = True
        with patch.object(devmode.subprocess, "run") as process:
            with self.assertRaises(devmode.DevError):
                self.dev.run(
                    ["systemctl", "--user", "restart", "minecraft.service"],
                    yes=True,
                )
        process.assert_not_called()

    def test_python_c_bloqueado(self):
        with self.assertRaises(devmode.DevError):
            self.dev.run([sys.executable, "-c", "print(1)"])

    def test_compileall_ok(self):
        saida = self.dev.run([sys.executable, "-m", "compileall", "-q", "."])
        self.assertTrue(saida.startswith("DRY-RUN"))

    def test_comando_de_escrita_fica_em_dry_run_sem_yes(self):
        with patch.object(devmode.subprocess, "run") as process:
            saida = self.dev.run([sys.executable, "-m", "compileall", "-q", "."])
        self.assertIn("DRY-RUN", saida)
        process.assert_not_called()

    def test_run_cli_propagates_command_failure_and_confirmation(self):
        output = io.StringIO()
        args = [
            "devmode.py", "run", "--yes", "--", "python", "-m",
            "compileall", "-q", ".",
        ]
        with patch.object(sys, "argv", args), \
             patch.object(devmode.DevMode, "run", return_value="rc=7\nfailed") as run, \
             contextlib.redirect_stdout(output):
            exit_code = devmode.main()
        self.assertEqual(exit_code, 7)
        self.assertEqual(
            run.call_args.args[0],
            ["python", "-m", "compileall", "-q", "."],
        )
        self.assertTrue(run.call_args.kwargs["yes"])

    def test_health_check_usa_so_heartbeat_local(self):
        heartbeat = self.root / "heartbeat"
        heartbeat.write_text("beat")
        with patch.object(devmode.config, "DEV_HEARTBEAT_LIMIT", 60), \
             patch.object(devmode.time, "time", return_value=1000):
            heartbeat.touch()
            os.utime(heartbeat, (950, 950))
            healthy = self.dev.health()
            os.utime(heartbeat, (800, 800))
            stale = self.dev.health()
        self.assertTrue(healthy["ok"])
        self.assertEqual(healthy["heartbeat"], "ok")
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["heartbeat"], "stale")

    def test_incident_timeline_and_recommendation_read_local_logs(self):
        (self.root / "heartbeat").write_text("beat")
        log = self.root / "logs" / "chat_daemon.out"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(
            '{"timestamp":"2026-12-03T10:00:00Z","event":"SFTP connection lost",'
            '"result":"failure","details":{"error":"Timeout"}}\n'
        )
        with patch.object(devmode.config, "DEV_HEARTBEAT_LIMIT", 60), \
             patch.object(devmode.time, "time", return_value=log.stat().st_mtime + 1):
            report = self.dev.incident()
        self.assertEqual(report["timeline"][0]["event"], "SFTP connection lost")
        self.assertIn("primeira falha", report["recommendation"])

    def test_incident_rejects_symlinked_log_outside_root(self):
        with tempfile.TemporaryDirectory() as outside_dir:
            outside = Path(outside_dir) / "chat_daemon.out"
            outside.write_text(
                '{"timestamp":"2026-12-03T10:00:00Z","event":"outside",'
                '"result":"failure","details":{}}\n'
            )
            logs = self.root / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            link = logs / "chat_daemon.out"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"symlinks unavailable: {type(error).__name__}")
            with self.assertRaisesRegex(devmode.DevError, "symlink"):
                self.dev.incident()

    def test_autopilot_backoff_cap_circuit_and_reset(self):
        self.dev.allow_restart = True
        restart_results = ["rc=1\nfailed"] * 4 + ["rc=0\n"]
        commands = []

        def fake_run(argv, yes=False, timeout=120):
            commands.append(argv)
            if "restart" in argv:
                return restart_results.pop(0)
            if "is-active" in argv:
                return "rc=0\nactive"
            self.fail(f"unexpected command: {argv}")

        with patch.object(self.dev, "status", return_value={"servico": "inactive"}), \
             patch.object(self.dev, "test_resultado", return_value=(True, "ok")), \
             patch.object(self.dev, "run", side_effect=fake_run):
            first = json.loads(self.dev.autopilot(yes=True, now=1000))
            too_early = json.loads(self.dev.autopilot(yes=True, now=1059))
            second = json.loads(self.dev.autopilot(yes=True, now=1060))
            third = json.loads(self.dev.autopilot(yes=True, now=1180))
            open_circuit = json.loads(self.dev.autopilot(yes=True, now=2000))
            half_open = json.loads(self.dev.autopilot(yes=True, now=2980))
            recovered = json.loads(self.dev.autopilot(yes=True, now=4780))

        self.assertEqual(first["autopilot"]["attempts"], 1)
        self.assertIn("backoff", too_early["acao"])
        self.assertEqual(second["autopilot"]["attempts"], 2)
        self.assertEqual(third["autopilot"]["circuit"], "open")
        self.assertEqual(open_circuit["autopilot"]["circuit"], "open")
        self.assertEqual(half_open["autopilot"]["circuit"], "open")
        self.assertEqual(recovered["autopilot"]["attempts"], 0)
        self.assertTrue(recovered["ok"])
        restart_calls = [argv for argv in commands if "restart" in argv]
        self.assertEqual(len(restart_calls), 5)

    def test_autopilot_dry_run_does_not_restart_or_persist_state(self):
        with patch.object(self.dev, "status", return_value={"servico": "inactive"}), \
             patch.object(self.dev, "test_resultado", return_value=(True, "ok")), \
             patch.object(self.dev, "run") as run:
            result = json.loads(self.dev.autopilot(now=1000))
        self.assertIn("dry-run", result["acao"])
        run.assert_not_called()
        self.assertFalse(self.dev.autopilot_state_path.exists())

    def test_autopilot_requires_explicit_restart_enablement(self):
        with patch.object(self.dev, "status", return_value={"servico": "inactive"}), \
             patch.object(self.dev, "test_resultado", return_value=(True, "ok")), \
             patch.object(self.dev, "run") as run:
            result = json.loads(self.dev.autopilot(yes=True, now=1000))
        self.assertIn("NEXA_DEV_ALLOW_RESTART=1", result["acao"])
        run.assert_not_called()
        self.assertFalse(self.dev.autopilot_state_path.exists())

    def test_autopilot_does_not_restart_when_status_probe_fails(self):
        self.dev.allow_restart = True
        with patch.object(self.dev, "status", return_value={"servico": "unknown"}), \
             patch.object(self.dev, "test_resultado", return_value=(True, "ok")), \
             patch.object(self.dev, "run") as run:
            result = json.loads(self.dev.autopilot(yes=True, now=1000))
        self.assertIn("nenhum restart", result["acao"])
        self.assertFalse(result["ok"])
        run.assert_not_called()
        self.assertFalse(self.dev.autopilot_state_path.exists())

    def test_service_probe_does_not_confuse_inactive_with_active(self):
        self.assertTrue(self.dev._is_active("rc=0\nactive"))
        self.assertFalse(self.dev._is_active("rc=0\ninactive"))
        with patch.object(self.dev, "run", return_value="rc=3\ninactive"):
            self.assertEqual(self.dev.status()["servico"], "inactive")
        with patch.object(self.dev, "run", return_value="rc=4\nunknown"):
            self.assertEqual(self.dev.status()["servico"], "unknown")


if __name__ == "__main__":
    unittest.main()
