#!/bin/bash
# Pi 바탕화면에 '데드락 메뉴'(버튼 모음)와 '시연 시작' 아이콘을 만든다. 키보드 없이 마우스(터치)로 두 번 눌러 시작.
#     bash tools/make_desktop_shortcut.sh
set -e
REPO="$(cd "$(dirname "$0")/.." && pwd)"
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
mkdir -p "$DESK"

make() {   # 파일이름 표시이름 실행할명령 아이콘 [터미널 창: true/false]
  local term="${5:-true}" tail=""
  [ "$term" = true ] && tail="; echo; echo '끝났어요. 창의 X를 눌러 닫아 주세요'; sleep infinity"
  cat > "$DESK/$1.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=$2
Exec=bash -c "cd '$REPO' || exit 1; [ -f .venv/bin/activate ] && . .venv/bin/activate; $3$tail"
Icon=$4
Terminal=$term
DESKTOP
  chmod +x "$DESK/$1.desktop"
  gio set "$DESK/$1.desktop" metadata::trusted true 2>/dev/null || true
  echo "만듦: $DESK/$1.desktop"
}

make deadlock-menu "데드락 메뉴" "python3 tools/menu.py" applications-utilities false
make deadlock-demo "시연 시작" "python3 run.py --camera --kiosk --hotspot" media-playback-start

# 메뉴에는 비밀번호를 칠 곳이 없다 → 핫스팟(nmcli)·재시작·끄기만 비밀번호 없이 sudo 되게 (지금 한 번 비밀번호를 묻는다)
RULE="/etc/sudoers.d/deadlock-demo"
if [ ! -f "$RULE" ] && command -v nmcli >/dev/null; then
  TMP="$(mktemp)"
  echo "$USER ALL=(root) NOPASSWD: $(command -v nmcli), $(command -v reboot), $(command -v poweroff)" > "$TMP"
  if sudo visudo -cf "$TMP" >/dev/null && sudo install -m 0440 "$TMP" "$RULE"; then
    echo "설정함: 핫스팟·재시작·끄기는 비밀번호 없이 ($RULE)"
  else
    echo "비밀번호 없는 sudo 설정을 못 했어요. 핫스팟은 터미널에서 켜 주세요."
  fi
  rm -f "$TMP"
fi

# 두 번 눌렀을 때 '실행할까요?' 창을 묻지 않게 (파일 관리자 설정)
CONF="$HOME/.config/libfm/libfm.conf"
if [ -f "$CONF" ]; then
  if grep -q '^quick_exec=' "$CONF"; then sed -i 's/^quick_exec=.*/quick_exec=1/' "$CONF"
  else sed -i '/^\[config\]/a quick_exec=1' "$CONF"; fi
fi
echo "바탕화면의 '데드락 메뉴'(버튼 모음) 또는 '시연 시작'을 두 번 누르면 돼요."
