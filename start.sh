#!/usr/bin/env bash
# Inicia o XMRig no terminal (equivalente Linux do start.cmd).
#   ./start.sh        minera
#   sudo ./start.sh   minera com MSR mod (mais hashrate)
#   ./start.sh dry    só mostra o comando
cd "$(dirname "$(readlink -f "$0")")" || exit 1

if [ ! -x ./xmrig ]; then
    echo "XMRig não instalado nesta pasta. Rode primeiro: bash setup_linux.sh"
    read -r -p "Enter para sair..." _ 2>/dev/null
    exit 1
fi

# Threads: usa o valor salvo pelo XMRig Control só se ele foi gerado NESTE computador
ARGS=()
S="xmrig_control.json"
if [ -f "$S" ] && grep -qiF "\"hostname\": \"$(uname -n)\"" "$S"; then
    T="$(grep -o '"threads": *"[^"]*"' "$S" | head -n1 | sed -E 's/.*"([^"]*)"$/\1/')"
    [[ "$T" =~ ^[0-9]+$ ]] && ARGS+=("--threads=$T")
fi

if [ "${1:-}" = "dry" ]; then
    echo "./xmrig ${ARGS[*]}"
    exit 0
fi

[ "$(id -u)" -ne 0 ] && echo "Dica: 'sudo ./start.sh' ativa o MSR mod (+hashrate)."
echo "Iniciando XMRig ${ARGS[*]:-com threads automáticas}"
./xmrig "${ARGS[@]}" "$@"
CODE=$?

# Rodando com sudo, o autosave do XMRig deixa o config.json com dono root: devolve ao usuário
if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_UID:-}" ]; then
    chown "$SUDO_UID:${SUDO_GID:-$SUDO_UID}" config.json xmrig.log 2>/dev/null
fi
[ -t 0 ] && read -r -p "XMRig encerrou (código $CODE). Enter para fechar..." _
exit $CODE
