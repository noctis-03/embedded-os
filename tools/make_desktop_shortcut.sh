#!/bin/bash
# Pi 바탕화면에 '시연 시작' 아이콘을 만든다. 키보드 없이 마우스(터치)로 두 번 눌러 시작.
#     bash tools/make_desktop_shortcut.sh
set -e
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
mkdir -p "$DESK"

make() {   # 파일이름 표시이름 실행할명령
  cat > "$DESK/$1.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=$2
Exec=bash -c "cd '$REPO' || exit 1; [ -f .venv/bin/activate ] && . .venv/bin/activate; $3; echo; echo '끝났어요. 창의 X를 눌러 닫아 주세요'; sleep infinity"
Icon=$4
Terminal=true
DESKTOP
  chmod +x "$DESK/$1.desktop"
  gio set "$DESK/$1.desktop" metadata::trusted true 2>/dev/null || true
  echo "만듦: $DESK/$1.desktop"
}

make deadlock-demo "시연 시작" "python3 run.py --camera --kiosk --hotspot" media-playback-start

# 두 번 눌렀을 때 '실행할까요?' 창을 묻지 않게 (파일 관리자 설정)
CONF="$HOME/.config/libfm/libfm.conf"
if [ -f "$CONF" ]; then
  if grep -q '^quick_exec=' "$CONF"; then sed -i 's/^quick_exec=.*/quick_exec=1/' "$CONF"
  else sed -i '/^\[config\]/a quick_exec=1' "$CONF"; fi
fi
echo "바탕화면의 '시연 시작'을 두 번 누르면 돼요."
