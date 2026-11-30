"""택배사 키 만들기.

    python3 -m courier_server.keygen CJ

- 개인키: courier_server/keys/CJ.pem   (택배사 서버만 가짐. 절대 공유 금지)
- 공개키: lobby/trusted_keys/CJ.pub    (로비폰의 '허용 택배사 목록'에 등록)
"""
import argparse
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
KEYS_DIR = ROOT / "courier_server" / "keys"
TRUSTED_DIR = ROOT / "lobby" / "trusted_keys"


def _write_public(private_key, company: str) -> Path:
    TRUSTED_DIR.mkdir(parents=True, exist_ok=True)
    public_path = TRUSTED_DIR / f"{company}.pub"
    public_path.write_bytes(private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ))
    return public_path


def generate(company: str, force: bool = False):
    """새 키쌍을 만든다. (개인키 경로, 공개키 경로)"""
    if not company.isalnum():
        raise ValueError("택배사 코드는 영문·숫자만 쓰세요 (예: CJ)")
    KEYS_DIR.mkdir(parents=True, exist_ok=True)
    private_path = KEYS_DIR / f"{company}.pem"
    if private_path.exists() and not force:
        raise FileExistsError(f"이미 키가 있습니다: {private_path}  (새로 만들려면 --force)")
    private_key = Ed25519PrivateKey.generate()
    private_path.write_bytes(private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    os.chmod(private_path, 0o600)
    return private_path, _write_public(private_key, company)


def ensure(company: str = "CJ") -> bool:
    """키가 없으면 만들고, 공개키만 빠졌으면 다시 등록한다. 새로 만들었으면 True."""
    private_path = KEYS_DIR / f"{company}.pem"
    if not private_path.exists():
        generate(company)
        return True
    if not (TRUSTED_DIR / f"{company}.pub").exists():
        _write_public(serialization.load_pem_private_key(private_path.read_bytes(), None), company)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="택배사 Ed25519 키 만들기")
    parser.add_argument("company", help="택배사 코드 (영문, 예: CJ)")
    parser.add_argument("--force", action="store_true", help="이미 있으면 덮어쓰기")
    args = parser.parse_args()
    try:
        private_path, public_path = generate(args.company.strip(), args.force)
    except (ValueError, FileExistsError) as error:
        sys.exit(str(error))
    print(f"개인키 저장: {private_path}")
    print(f"공개키 등록: {public_path}")


if __name__ == "__main__":
    main()
