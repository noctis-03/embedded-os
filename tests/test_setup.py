"""자동 준비 테스트: 인증서·택배사 키를 알아서 만들고, 있으면 그대로 둔다."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cryptography import x509

from apt_server import certs
from courier_server import keygen


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_cert_created_once_and_covers_localhost(self):
        with mock.patch.multiple(certs, CERT_DIR=self.tmp, CERT_PATH=self.tmp / "cert.pem",
                                 KEY_PATH=self.tmp / "key.pem"), \
             mock.patch.object(certs, "local_ips", return_value=["192.168.0.50"]):
            self.assertTrue(certs.ensure_cert())
            self.assertFalse(certs.ensure_cert())          # 두 번째는 그대로
            cert = x509.load_pem_x509_certificate((self.tmp / "cert.pem").read_bytes())
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            self.assertIn("localhost", san.get_values_for_type(x509.DNSName))
            with mock.patch.object(certs, "local_ips", return_value=["192.168.0.50", "10.42.0.1"]):
                self.assertTrue(certs.ensure_cert())       # 핫스팟을 켜서 IP가 늘면 새로 만든다

    def test_preferred_ip_picks_hotspot(self):
        with mock.patch.object(certs, "local_ips", return_value=["192.168.0.50", "10.42.0.1"]):
            self.assertEqual(certs.preferred_ip(), "10.42.0.1")
        with mock.patch.object(certs, "local_ips", return_value=["192.168.0.50"]):
            self.assertEqual(certs.preferred_ip(), "192.168.0.50")

    def test_invite_link_opened_on_pi_uses_network_address(self):
        from apt_server.app import reachable
        with mock.patch.object(certs, "local_ips", return_value=["10.42.0.1"]):
            self.assertEqual(reachable("https://localhost:5000/v/abc"), "https://10.42.0.1:5000/v/abc")
            self.assertEqual(reachable("https://10.42.0.1:5000/v/abc"), "https://10.42.0.1:5000/v/abc")

    def test_courier_key_ensure(self):
        with mock.patch.multiple(keygen, KEYS_DIR=self.tmp / "keys", TRUSTED_DIR=self.tmp / "trusted"):
            self.assertTrue(keygen.ensure("CJ"))
            self.assertFalse(keygen.ensure("CJ"))
            (self.tmp / "trusted" / "CJ.pub").unlink()
            keygen.ensure("CJ")                             # 공개키만 빠지면 다시 등록
            self.assertTrue((self.tmp / "trusted" / "CJ.pub").exists())


if __name__ == "__main__":
    unittest.main()
