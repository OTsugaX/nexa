import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config


class TestSftpConfiguration(unittest.TestCase):
    def test_missing_configuration_does_not_probe_xml_fallback(self):
        with patch.multiple(
            config,
            SFTP_HOST="",
            SFTP_PORT=22,
            SFTP_USER="",
            SFTP_PASS="",
        ), patch.object(
            config.Path,
            "exists",
            side_effect=AssertionError("unexpected file fallback"),
        ):
            self.assertFalse(config.sftp_ok())
            with self.assertRaisesRegex(RuntimeError, "SFTP nao configurado"):
                config.sftp_credenciais()


if __name__ == "__main__":
    unittest.main()
