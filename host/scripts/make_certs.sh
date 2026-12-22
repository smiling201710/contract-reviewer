#!/usr/bin/env bash
# Tạo CA nội bộ + chứng chỉ TLS cho gateway (chạy được trong Git Bash trên Windows hoặc Linux).
#   bash host/scripts/make_certs.sh [IP_LAN ...]
# Kết quả ở host/docker/secrets/: ca.crt (đưa cho máy client: Cài đặt -> Chứng chỉ CA),
# server.crt, server.key (gateway dùng). ca.key là khóa của CA: giữ riêng, không chép đi đâu.
set -euo pipefail
export MSYS_NO_PATHCONV=1  # Git Bash: không đổi "/CN=..." thành đường dẫn Windows
cd "$(dirname "$0")/../docker"
mkdir -p secrets
cd secrets
san="DNS:localhost,IP:127.0.0.1"
for ip in "$@"; do san="$san,IP:$ip"; done

if [ ! -f ca.key ]; then
  openssl req -x509 -newkey rsa:3072 -sha256 -days 3650 -nodes \
    -keyout ca.key -out ca.crt -subj "/CN=Contract Reviewer Internal CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
fi
openssl req -newkey rsa:3072 -sha256 -nodes -keyout server.key -out server.csr \
  -subj "/CN=contract-reviewer-gateway"
printf "subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n" "$san" > server.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 730 -sha256 \
  -extfile server.ext -out server.crt
rm -f server.csr server.ext
[ -f tokens.txt ] || : > tokens.txt
echo "Đã tạo $(pwd)/server.crt (SAN: $san). Đưa ca.crt cho máy client."
