#!/bin/bash
# 단지 서버용 자체 서명 HTTPS 인증서 만들기 (한 번만).
# 방문자 폰의 WebCrypto는 HTTPS에서만 동작하기 때문에 필요하다.
set -e
cd "$(dirname "$0")"
mkdir -p certs
IP=$(hostname -I | awk '{print $1}')
openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
  -keyout certs/key.pem -out certs/cert.pem \
  -subj "/CN=ai-fusion.local" \
  -addext "subjectAltName=DNS:ai-fusion.local,DNS:localhost,IP:127.0.0.1${IP:+,IP:$IP}"
chmod 600 certs/key.pem
echo "인증서 생성 완료: apt_server/certs/ (주소: ai-fusion.local, ${IP:-IP 없음})"
echo "IP가 바뀌면(예: 핫스팟 연결) 이 스크립트를 다시 실행하세요."
