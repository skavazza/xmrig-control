#!/usr/bin/env bash
# Instala o XMRig (Linux x64) nesta pasta e prepara o XMRig Control.
#
# Uso:  bash setup_linux.sh [opções]
#   --version X.Y.Z   instala uma versão específica (padrão: a mais recente)
#   --force           baixa de novo mesmo se a versão já estiver instalada
#   --hugepages       reserva huge pages sem perguntar (usa sudo)
#   --no-hugepages    não mexe nas huge pages
#   --dry-run         só mostra o que seria baixado
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
DIR="$PWD"
VERSION=""
FORCE=0
DRY=0
HUGEPAGES="ask"

info() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✔\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[aviso]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[erro]\033[0m %s\n' "$*" >&2; exit 1; }
usage() { sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
    case "$1" in
        --version) [ $# -ge 2 ] || die "--version precisa de um valor"; VERSION="${2#v}"; shift 2 ;;
        --force) FORCE=1; shift ;;
        --hugepages) HUGEPAGES="yes"; shift ;;
        --no-hugepages) HUGEPAGES="no"; shift ;;
        --dry-run) DRY=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage; die "opção desconhecida: $1" ;;
    esac
done

# ---------------------------------------------------------------- plataforma
case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) ASSET_SUFFIX="linux-static-x64.tar.gz" ;;
    Linux-aarch64|Linux-arm64)
        die "Não existe binário oficial do XMRig para Linux ARM64. Compile a partir do código-fonte: https://xmrig.com/docs/miner/build/ubuntu" ;;
    *) die "Sistema não suportado: $(uname -s) $(uname -m) (este script é para Linux x86_64)" ;;
esac

if command -v curl >/dev/null 2>&1; then
    fetch()    { curl -fsSL --retry 3 -o "$2" "$1"; }
    fetch_out() { curl -fsSL --retry 3 -H 'Accept: application/vnd.github+json' "$1"; }
elif command -v wget >/dev/null 2>&1; then
    fetch()    { wget -q -O "$2" "$1"; }
    fetch_out() { wget -q -O - "$1"; }
else
    die "Instale o curl ou o wget."
fi
for cmd in tar sha256sum grep sed; do
    command -v "$cmd" >/dev/null 2>&1 || die "Comando '$cmd' não encontrado."
done

# ---------------------------------------------------------------- release
API="https://api.github.com/repos/xmrig/xmrig/releases"
if [ -n "$VERSION" ]; then RELEASE_URL="$API/tags/v$VERSION"; else RELEASE_URL="$API/latest"; fi
info "Consultando o release do XMRig no GitHub..."
JSON="$(fetch_out "$RELEASE_URL")" || die "Não foi possível consultar $RELEASE_URL"

# "|| true": com pipefail, um grep sem resultado encerraria o script sem mensagem
json_url() { { printf '%s' "$JSON" | grep -o "\"browser_download_url\": *\"[^\"]*$1\"" || true; } | head -n1 | sed -E 's/.*"([^"]+)"$/\1/'; }
TAG="$({ printf '%s' "$JSON" | grep -o '"tag_name": *"[^"]*"' || true; } | head -n1 | sed -E 's/.*"([^"]+)"$/\1/')"
ASSET_URL="$(json_url "-$ASSET_SUFFIX")"
SUMS_URL="$(json_url "/SHA256SUMS")"
[ -n "$TAG" ] && [ -n "$ASSET_URL" ] && [ -n "$SUMS_URL" ] || die "Release sem o pacote $ASSET_SUFFIX ou sem SHA256SUMS."
ASSET_NAME="${ASSET_URL##*/}"
ok "Release $TAG: $ASSET_NAME"

if [ "$DRY" -eq 1 ]; then
    echo "  pacote : $ASSET_URL"
    echo "  hashes : $SUMS_URL"
    echo "  destino: $DIR/xmrig"
    exit 0
fi

# ---------------------------------------------------------------- download + verificação
CURRENT=""
if [ -x "$DIR/xmrig" ]; then
    CURRENT="$("$DIR/xmrig" --version 2>/dev/null | head -n1 | grep -o '[0-9]\+\.[0-9]\+\.[0-9]\+' || true)"
fi
if [ "$FORCE" -eq 0 ] && [ -n "$CURRENT" ] && [ "v$CURRENT" = "$TAG" ]; then
    ok "XMRig $CURRENT já está instalado (use --force para baixar de novo)"
else
    TMP="$(mktemp -d)"
    trap 'rm -rf "$TMP"' EXIT
    info "Baixando $ASSET_NAME..."
    fetch "$ASSET_URL" "$TMP/$ASSET_NAME" || die "Falha ao baixar $ASSET_URL"
    fetch "$SUMS_URL" "$TMP/SHA256SUMS" || die "Falha ao baixar $SUMS_URL"

    info "Conferindo SHA256..."
    EXPECTED="$( { tr -d '\r' < "$TMP/SHA256SUMS" | grep -E "[ *]${ASSET_NAME//./\\.}\$" || true; } | awk '{print tolower($1)}' | head -n1)"
    ACTUAL="$(sha256sum "$TMP/$ASSET_NAME" | awk '{print tolower($1)}')"
    [ -n "$EXPECTED" ] || die "$ASSET_NAME não aparece no SHA256SUMS do release."
    [ "$EXPECTED" = "$ACTUAL" ] || die "SHA256 NÃO confere! esperado $EXPECTED, obtido $ACTUAL. Arquivo descartado."
    ok "SHA256 confere ($ACTUAL)"

    mkdir -p "$TMP/x"
    tar -xzf "$TMP/$ASSET_NAME" -C "$TMP/x"
    BIN="$(find "$TMP/x" -type f -name xmrig | head -n1)"
    [ -n "$BIN" ] || die "O pacote não contém o executável xmrig."
    # O pacote traz um SHA256SUMS interno com o hash do próprio executável
    INNER="$(dirname "$BIN")/SHA256SUMS"
    if [ -f "$INNER" ]; then
        EXP_BIN="$( { tr -d '\r' < "$INNER" | grep -E '[ *]xmrig$' || true; } | awk '{print tolower($1)}' | head -n1)"
        if [ -n "$EXP_BIN" ]; then
            [ "$EXP_BIN" = "$(sha256sum "$BIN" | awk '{print tolower($1)}')" ] || die "Hash do executável xmrig não confere."
            ok "Hash do executável confere"
        fi
    fi
    install -m 755 "$BIN" "$DIR/xmrig"
    if [ ! -f "$DIR/config.json" ] && [ -f "$(dirname "$BIN")/config.json" ]; then
        cp "$(dirname "$BIN")/config.json" "$DIR/config.json"
        warn "config.json não existia: copiei o padrão do XMRig. Configure a carteira no XMRig Control."
    fi
    ok "XMRig instalado em $DIR/xmrig ($("$DIR/xmrig" --version | head -n1))"
fi

chmod +x "$DIR/start.sh" "$DIR/xmrig_control.sh" "$DIR/setup_linux.sh" 2>/dev/null || true

# ---------------------------------------------------------------- Python + Tkinter (para o GUI)
PY="$(command -v python3 || command -v python || true)"
if [ -z "$PY" ]; then
    warn "Python 3 não encontrado: o GUI não vai abrir (o ./start.sh funciona sem ele)."
elif ! "$PY" -c 'import tkinter' >/dev/null 2>&1; then
    warn "Falta o Tkinter para o GUI. Instale com:"
    echo "     Debian/Ubuntu/Mint: sudo apt install python3-tk"
    echo "     Fedora:             sudo dnf install python3-tkinter"
    echo "     Arch/Manjaro:       sudo pacman -S tk"
else
    ok "Python com Tkinter: $("$PY" --version 2>&1)"
fi
if [ -n "$PY" ] && ! "$PY" -c 'import pystray, PIL' >/dev/null 2>&1; then
    # Opcional: ícone na bandeja. Distros com Python "gerenciado" (PEP 668) recusam pip --user.
    if "$PY" -m pip install --user -q -r "$DIR/requirements.txt" >/dev/null 2>&1; then
        ok "Módulos da bandeja instalados (pystray, Pillow)"
    else
        warn "Ícone na bandeja indisponível (opcional). Para ativar:"
        echo "     Debian/Ubuntu: sudo apt install python3-pil python3-pip && pip install --user --break-system-packages pystray"
        echo "     No GNOME, instale também a extensão AppIndicator."
    fi
fi

# ---------------------------------------------------------------- huge pages
WANT=1280   # ~2.5 GB: dataset do RandomX (1168 páginas de 2 MB) + folga para as threads
HP="$(cat /proc/sys/vm/nr_hugepages 2>/dev/null || echo 0)"
if [ "$HP" -ge "$WANT" ]; then
    ok "Huge pages já reservadas ($HP)"
elif [ "$HUGEPAGES" != "no" ]; then
    DO=0
    if [ "$HUGEPAGES" = "yes" ]; then
        DO=1
    elif [ -t 0 ]; then
        echo
        echo "Huge pages aumentam o hashrate em ~10-20%, mas RESERVAM ~2,5 GB de RAM"
        echo "que ficam indisponíveis para outros programas enquanto estiverem ativas."
        read -r -p "Reservar $WANT huge pages agora e a cada boot? (usa sudo) [s/N] " ans
        case "$ans" in s|S|sim|SIM|y|Y) DO=1 ;; esac
    fi
    if [ "$DO" -eq 1 ]; then
        sudo sysctl -w vm.nr_hugepages="$WANT" >/dev/null
        echo "vm.nr_hugepages=$WANT" | sudo tee /etc/sysctl.d/99-xmrig.conf >/dev/null
        ok "Huge pages: $(cat /proc/sys/vm/nr_hugepages) (desfazer: sudo rm /etc/sysctl.d/99-xmrig.conf e reiniciar)"
    else
        warn "Huge pages não reservadas (rode de novo com --hugepages quando quiser)."
    fi
fi

# ---------------------------------------------------------------- atalhos no menu de aplicativos
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
cat > "$APPS/xmrig-control.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=XMRig Control
Comment=Configurar, iniciar e monitorar o XMRig
Exec="$DIR/xmrig_control.sh"
Path=$DIR
Icon=utilities-system-monitor
Terminal=false
Categories=Utility;System;
EOF
cat > "$APPS/xmrig-minerar.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=XMRig (minerar)
Comment=Inicia o XMRig num terminal
Exec="$DIR/start.sh"
Path=$DIR
Icon=utilities-terminal
Terminal=true
Categories=Utility;System;
EOF
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" >/dev/null 2>&1 || true
ok "Atalhos criados no menu de aplicativos (XMRig Control / XMRig (minerar))"

echo
info "Pronto!"
echo "  GUI:      ./xmrig_control.sh   (ou 'XMRig Control' no menu)"
echo "  Terminal: ./start.sh           (sudo ./start.sh ativa o MSR mod, +hashrate)"
