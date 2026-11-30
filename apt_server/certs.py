"""단지 서버용 자체 서명 HTTPS 인증서 (openssl 없이 파이썬으로).

방문자 폰의 WebCrypto는 HTTPS에서만 동작해서 필요하다.
서버를 켤 때 자동으로 확인하고, 없거나 지금 IP가 인증서에 없으면 새로 만든다.

    python3 -m apt_server.certs      # 직접 만들기 / 확인
"""
import datetime as dt
import ipaddress
import os
import socket
import subprocess
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

CERT_DIR = Path(__file__).resolve().parent / "certs"
CERT_PATH = CERT_DIR / "cert.pem"
KEY_PATH = CERT_DIR / "key.pem"
HOSTNAMES = ["ai-fusion.local", "localhost"]


HOTSPOT_IP = "10.42.0.1"      # 라즈베리파이 핫스팟(NetworkManager)의 기본 주소


def _route_ip() -> str | None:
    """인터넷 쪽으로 나가는 IP (실제로 패킷을 보내지는 않음). 인터넷이 없으면 None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return None


def local_ips() -> list[str]:
    """이 기기의 IPv4 주소 전부 (핫스팟처럼 인터넷이 없는 네트워크 포함)."""
    found = []
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2).stdout
        found += [ip for ip in out.split() if ":" not in ip]
    except (OSError, subprocess.SubprocessError):
        pass
    route = _route_ip()
    if route:
        found.append(route)
    result = []
    for ip in found:
        if not ip.startswith("127.") and ip not in result:
            result.append(ip)
    return result


def preferred_ip() -> str | None:
    """다른 기기가 접속할 때 쓸 주소: 핫스팟이 켜져 있으면 핫스팟 주소."""
    ips = local_ips()
    if HOTSPOT_IP in ips:
        return HOTSPOT_IP
    return ips[0] if ips else None


def _wanted_ips() -> list[str]:
    return ["127.0.0.1"] + local_ips()


def _cert_covers(ips) -> bool:
    try:
        cert = x509.load_pem_x509_certificate(CERT_PATH.read_bytes())
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        have = {str(ip) for ip in names.get_values_for_type(x509.IPAddress)}
        not_expired = cert.not_valid_after_utc > dt.datetime.now(dt.timezone.utc)
        return set(ips) <= have and not_expired and KEY_PATH.exists()
    except Exception:
        return False


def ensure_cert() -> bool:
    """인증서가 쓸 만하면 그대로 두고, 아니면 새로 만든다. 새로 만들었으면 True."""
    ips = _wanted_ips()
    if _cert_covers(ips):
        return False
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOSTNAMES[0])])
    now = dt.datetime.now(dt.timezone.utc)
    san = [x509.DNSName(h) for h in HOSTNAMES] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .sign(key, hashes.SHA256()))
    KEY_PATH.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    os.chmod(KEY_PATH, 0o600)
    CERT_PATH.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    print(f"HTTPS 인증서를 만들었어요 ({', '.join(HOSTNAMES + ips)})")
    return True


if __name__ == "__main__":
    if not ensure_cert():
        print(f"인증서가 이미 있어요: {CERT_PATH}")
