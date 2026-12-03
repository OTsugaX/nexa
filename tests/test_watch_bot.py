import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import watch_bot as wb


class TestWatchBot(unittest.TestCase):
    def test_versao_2(self):
        self.assertEqual(wb.VERSAO, "2.0")

    def test_consulta_web_remove_pedido(self):
        self.assertEqual(
            wb._consulta_web("NEXA, pesquisa na web capital da Franca"),
            "capital da Franca",
        )
        self.assertEqual(wb._consulta_web("busca Minecraft"), "Minecraft")

    def test_consulta_web_nao_come_pergunta(self):
        self.assertEqual(
            wb._consulta_web("qual a capital da Franca?"),
            "qual a capital da Franca?",
        )

    def test_verbete_conhecido(self):
        achado = wb.consultar_pack("unobtainium")
        self.assertIsInstance(achado, str)
        self.assertIn("Unobtainium", achado)

    def test_identidade_responde_versao(self):
        partes, top = wb.pensar("Teste", "qual a sua versao")
        self.assertEqual(top, "identidade")
        self.assertIn("NEXA 2.0", partes[0])


if __name__ == "__main__":
    unittest.main()
