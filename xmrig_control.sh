#!/usr/bin/env bash
# Abre o XMRig Control (equivalente Linux do "Abrir XMRig Control.bat").
#   ./xmrig_control.sh         abre em segundo plano
#   ./xmrig_control.sh debug   abre mostrando erros no terminal
#   ./xmrig_control.sh --tray  abre direto na bandeja (usado pelo "iniciar com o sistema")
cd "$(dirname "$(readlink -f "$0")")" || exit 1

fail() {
    echo "[erro] $*" >&2
    # Aberto pelo menu (sem terminal): mostra o erro numa notificação/janela
    command -v notify-send >/dev/null 2>&1 && notify-send "XMRig Control" "$*"
    command -v zenity >/dev/null 2>&1 && zenity --error --title="XMRig Control" --text="$*" 2>/dev/null
    exit 1
}

PY="$(command -v python3 || command -v python)" || fail "Python 3 não encontrado. Instale o pacote python3."
"$PY" -c 'import tkinter' >/dev/null 2>&1 || fail "Falta o Tkinter. Debian/Ubuntu: sudo apt install python3-tk | Fedora: sudo dnf install python3-tkinter | Arch: sudo pacman -S tk"

if [ "${1:-}" = "debug" ]; then
    shift
    exec "$PY" xmrig_config_gui.py "$@"
fi
"$PY" -c 'import pystray, PIL' >/dev/null 2>&1 || \
    echo "[aviso] sem ícone na bandeja: pip install --user pystray pillow (e, no GNOME, a extensão AppIndicator)" >&2
nohup "$PY" xmrig_config_gui.py "$@" >/dev/null 2>&1 &
