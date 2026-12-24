#!/usr/bin/env bash
# Tạo CA nội bộ + chứng chỉ TLS cho gateway (chạy được trong Git Bash trên Windows hoặc Linux).
#   bash host/scripts/make_certs.sh [IP_LAN ...]
# Kết quả ở host/docker/secrets/: ca.crt (đưa cho máy client: Cài đặt -> Chứng chỉ CA),
# server.crt, server.key (gateway dùng). ca.key là khóa của CA: giữ riêng, không chép đi đâu.
#
# Chứng chỉ máy khách cho mTLS (khi gateway đặt CR_TLS_CLIENT_CA):
#   bash host/scripts/make_certs.sh client desktop-ketoan [số ngày, mặc định 365]
# -> secrets/clients/desktop-ketoan.crt + .key: chép sang máy đó (Cài đặt -> Chứng chỉ máy khách).
#    CN của chứng chỉ = mã máy khách. Không tạo lại chứng chỉ máy chủ.
set -euo pipefail
export MSYS_NO_PATHCONV=1  # Git Bash: không đổi "/CN=..." thành đường dẫn Windows
cd "$(dirname "$0")/../docker"
mkdir -p secrets
cd secrets

if [ "${1:-}" = "client" ]; then
  name="${2:?Thiếu mã máy khách: make_certs.sh client <mã máy>}"
  days="${3:-365}"
  if ! [[ "$name" =~ ^[A-Za-z0-9._-]{1,64}$ ]]; then
    echo "Mã máy khách chỉ gồm chữ, số, . _ - (tối đa 64 ký tự)" >&2; exit 2
  fi
  [ -f ca.key ] || { echo "Chưa có CA: chạy make_certs.sh trước" >&2; exit 1; }
  mkdir -p clients
  umask 077
  openssl req -newkey rsa:3072 -sha256 -nodes -keyout "clients/$name.key" -out "clients/$name.csr" \
    -subj "/CN=$name"
  printf "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n" \
    > "clients/$name.ext"
  openssl x509 -req -in "clients/$name.csr" -CA ca.crt -CAkey ca.key -CAcreateserial \
    -days "$days" -sha256 -extfile "clients/$name.ext" -out "clients/$name.crt"
  rm -f "clients/$name.csr" "clients/$name.ext"
  echo "Đã tạo $(pwd)/clients/$name.crt và .key (hạn $days ngày). Chép cả hai sang máy $name"
  echo "qua USB hoặc thư mục chia sẻ có quyền hạn chế, rồi xóa bản trên máy chủ nếu không cần."
  exit 0
fi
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
