#!/usr/bin/env bash
# 사용 가능한 Python 3.8+ 를 찾아 bm.py 를 실행합니다.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for c in python3 python py; do
  if command -v "$c" >/dev/null 2>&1 &&
     "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
    PYTHONUTF8=1 PYTHONIOENCODING=utf-8 exec "$c" "$DIR/bm.py" "$@"
  fi
done
echo "[branch-manager] Python 3.8 이상을 찾을 수 없습니다." >&2
# 훅에서는 사용자 작업을 막지 않도록 0으로 끝낸다
[ "$1" = "hook" ] && exit 0
exit 1
