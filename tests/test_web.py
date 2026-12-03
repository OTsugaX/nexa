import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import web


class TestWeb(unittest.TestCase):
    def test_formatar_limita_linhas(self):
        rs = [
            web.Resultado("A", "resumo a", "https://a", "FonteA"),
            web.Resultado("B", "resumo b", "https://b", "FonteB"),
            web.Resultado("C", "resumo c", "https://c", "FonteC"),
        ]
        linhas = web.formatar(rs, limite=2)
        self.assertEqual(len(linhas), 3)  # 2 + "(+1...)"
        self.assertIn("A: resumo a", linhas[0])
        self.assertIn("+1 resultado", linhas[-1])

    def test_formatar_vazio(self):
        self.assertEqual(web.formatar([]), [])

    def test_pesquisar_curta_nao_chama_rede(self):
        with mock.patch.object(web, "_get") as get:
            self.assertEqual(web.pesquisar("a", usar_cache=False), [])
            get.assert_not_called()

    def test_modrinth_limpa_palavras_de_versao(self):
        capturado = {"urls": []}

        def fake_get(url, timeout=None, headers=None):
            capturado["urls"].append(url)
            if "/project/" in url:
                return []
            return {"hits": [{"title": "JEI", "description": "View Items", "slug": "jei"}]}

        with mock.patch.object(web, "_get_json", side_effect=fake_get):
            rs = web._modrinth("jei versao", 1)
        self.assertTrue(any("query=jei" in u for u in capturado["urls"]))
        self.assertFalse(any("versao" in u for u in capturado["urls"]))
        self.assertEqual(rs[0].titulo, "JEI")

    def test_cache_nao_guarda_falha_de_provider(self):
        with mock.patch.object(web, "_cache_ler", return_value={}), \
             mock.patch.object(web, "_cache_gravar") as gravar, \
             mock.patch.object(web, "_wikipedia", return_value=[]), \
             mock.patch.object(web, "_github", return_value=[]), \
             mock.patch.object(web, "_ddg", return_value=[]):
            web.pesquisar("qual a capital da Franca", usar_cache=True)
            gravar.assert_not_called()


if __name__ == "__main__":
    unittest.main()
