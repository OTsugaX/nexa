import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_write_dry_run_nao_altera(self):
        antes = (self.root / "watch_bot.py").read_text(encoding="utf-8")
        saida = self.dev.write("watch_bot.py", "print('novo')\n", yes=False)
        self.assertIn("DRY-RUN", saida)
        self.assertEqual((self.root / "watch_bot.py").read_text(encoding="utf-8"), antes)

    def test_comando_fora_da_allowlist(self):
        with self.assertRaises(devmode.DevError):
            self.dev.run(["rm", "-rf", "/"])

    def test_python_c_bloqueado(self):
        with self.assertRaises(devmode.DevError):
            self.dev.run([sys.executable, "-c", "print(1)"])

    def test_compileall_ok(self):
        saida = self.dev.run([sys.executable, "-m", "compileall", "-q", "."])
        self.assertTrue(saida.startswith("rc=0"))


if __name__ == "__main__":
    unittest.main()
