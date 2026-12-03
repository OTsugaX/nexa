import sys
import time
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

    def test_consulta_web_trunca_mensagem_gigante(self):
        mensagem = "NEXA, pesquisa na web " + ("synthetic " * 20_000)
        consulta = wb._consulta_web(mensagem)
        self.assertEqual(len(consulta), 160)

    def test_verbete_conhecido(self):
        achado = wb.consultar_pack("unobtainium")
        self.assertIsInstance(achado, str)
        self.assertIn("Unobtainium", achado)

    def test_identidade_responde_versao(self):
        partes, top = wb.pensar("Teste", "qual a sua versao")
        self.assertEqual(top, "identidade")
        self.assertIn("NEXA 2.0", partes[0])

    def test_follow_up_uses_player_context_and_confidence(self):
        ctx = {"last_topic": "lag", "last_ts": time.time(), "asked": {}}
        partes, top = wb.pensar("Teste", "e agora?", ctx)
        self.assertEqual(top, "lag")
        self.assertIn("Detalhe:", partes[0])
        self.assertEqual(ctx["last_intent"], "follow_up")
        self.assertGreaterEqual(ctx["last_confidence"], 0.7)

    def test_unknown_fallback_is_deterministic(self):
        first = wb.pensar("Teste", "blorp")
        second = wb.pensar("Teste", "blorp")
        self.assertEqual(first, second)
        self.assertIn("Nao peguei", first[0][0])


if __name__ == "__main__":
    unittest.main()
