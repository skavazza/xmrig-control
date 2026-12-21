"""XMRig Control — configuração, execução e monitoramento do XMRig.

Windows: abra com "Abrir XMRig Control.bat" (ou: pythonw xmrig_config_gui.py).
Linux:   rode "bash setup_linux.sh" uma vez e depois "./xmrig_control.sh".
"""
import copy
import datetime
import json
import os
import platform
import queue
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import traceback
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

try:  # ícone na bandeja (opcional): pip install pystray pillow
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except Exception:
    HAS_TRAY = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(BASE_DIR, "config.json")
EXAMPLE_CONFIG = os.path.join(BASE_DIR, "config.example.json")  # versionado no Git, sem dados pessoais
IS_WINDOWS = os.name == "nt"
EXE_NAME = "xmrig.exe" if IS_WINDOWS else "xmrig"
DEFAULT_EXE = os.path.join(BASE_DIR, EXE_NAME)
LOG_FILE = os.path.join(BASE_DIR, "xmrig.log")  # Linux: saída do XMRig iniciado pelo GUI
SETTINGS_FILE = os.path.join(BASE_DIR, "xmrig_control.json")  # preferências do GUI (fora do config do XMRig)
DEFAULT_API_PORT = 18088
CHART_SAMPLES = 150  # pontos no gráfico (150 x 2s = 5 min)
HISTORY_FILE = os.path.join(BASE_DIR, "xmrig_history.csv")  # hashrate e shares, 1 linha por minuto
HISTORY_SAMPLE_S = 60
HISTORY_KEEP_DAYS = 8
HISTORY_HEADER = "timestamp,hashrate,shares_aceitas,shares_total,pausado\n"
# Período do gráfico: (segundos mostrados, tamanho de cada ponto em segundos); None = ao vivo
CHART_RANGES = {"5 min (ao vivo)": None, "24 horas": (86400, 300), "7 dias": (7 * 86400, 1800)}

# Aba Ganhos: API pública da supportxmr (nodejs-pool) e cotação via CoinGecko
POOL_API = "https://supportxmr.com/api"
POOL_SITE = "https://supportxmr.com/"
PRICE_API = "https://api.coingecko.com/api/v3/simple/price?ids=monero&vs_currencies=brl,usd"
ATOMIC = 1e12            # 1 XMR = 10^12 piconeros
EARN_REFRESH_S = 60      # atualização automática da aba Ganhos
HTTP_UA = "xmrig-control"

# Automação
INSTANCE_PORT = 18089    # porta local usada para manter uma única janela aberta
AUTOSTART_NAME = "XMRig Control"
AUTOSTART_REG = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_DESKTOP = os.path.join(os.path.expanduser("~"), ".config", "autostart", "xmrig-control.desktop")
SCHEDULE_TICK_MS = 15000
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
WEEKDAYS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]  # datetime.weekday(): 0 = segunda

# Vigia e alertas
WATCH_MAX_RESTARTS = 5          # reinícios automáticos permitidos por hora
WATCH_MIN_UPTIME_S = 120        # não julga o hashrate nos primeiros minutos (preparo do RandomX)
CRASH_RESTART_DELAY_MS = 10000
PAY_CHECK_S = 600               # consulta de pagamentos em segundo plano

# Threads conforme o uso do PC
USAGE_TICK_MS = 5000
USAGE_ACTIVE_IDLE_S = 10        # mexeu no mouse/teclado há menos que isso = em uso
USAGE_MIN_SWITCH_S = 60         # intervalo mínimo entre trocas (cada troca reinicia o XMRig)

# Atualização do XMRig (release oficial no GitHub)
XMRIG_LATEST_API = "https://api.github.com/repos/xmrig/xmrig/releases/latest"
XMRIG_RELEASES = "https://github.com/xmrig/xmrig/releases"
UPDATE_CHECK_S = 86400
VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")

# Cluster: monitorar outros PCs pela API HTTP do XMRig (via Tailscale ou rede local)
CLUSTER_REFRESH_S = 5
TAILSCALE_CIDR = "100.64.0.0/10"       # faixa de IPs que o Tailscale distribui
TAILSCALE_DOWNLOAD = "https://tailscale.com/download"
FW_RULE_NAME = "XMRig-Control-API"     # regra de entrada no Windows Firewall
LAN_CIDRS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
EXPOSE_LABELS = {
    "local": "Somente este PC",
    "tailscale": "Tailscale (recomendado)",
    "lan": "Rede local",
}

C = {
    "bg": "#1e1e1e",
    "surface": "#252526",
    "surface2": "#2d2d30",
    "hover": "#3e3e42",
    "border": "#3c3c3c",
    "fg": "#d4d4d4",
    "muted": "#8a8a8a",
    "disabled": "#5a5a5a",
    "accent": "#4ec9b0",
    "accent_fill": "#1f3d38",
    "blue": "#0e639c",
    "blue_hi": "#1177bb",
    "red": "#a1260d",
    "red_hi": "#c72e0f",
    "ok": "#89d185",
    "warn": "#cca700",
    "err": "#f14c4c",
}

KNOWN_POOLS = {
    "pool.supportxmr.com:3333": False,
    "pool.supportxmr.com:443": True,
    "gulf.moneroocean.stream:10128": False,
    "pool.hashvault.pro:443": True,
    "127.0.0.1:3333": False,  # P2Pool local
}

# Endereço padrão/subendereço (95) ou integrado (106), Base58 do Monero
MONERO_ADDR_RE = re.compile(r"^[48][1-9A-HJ-NP-Za-km-z]{94}([1-9A-HJ-NP-Za-km-z]{11})?$")


# Fontes: no Windows usa Segoe UI/Consolas; no Linux escolhe a primeira instalada da lista
_FONTS = {"ui": "Segoe UI", "ui_sb": "Segoe UI Semibold", "mono": "Consolas", "sb_bold": False}


def init_fonts(root):
    if IS_WINDOWS:
        return
    import tkinter.font as tkfont
    fams = set(tkfont.families(root))

    def pick(options, fallback):
        return next((f for f in options if f in fams), fallback)

    ui = pick(["Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans", "Liberation Sans"], "Helvetica")
    mono = pick(["Ubuntu Mono", "DejaVu Sans Mono", "Noto Sans Mono", "Liberation Mono"], "Courier")
    _FONTS.update(ui=ui, ui_sb=ui, mono=mono, sb_bold=True)


def font_ui(size, *style):
    return (_FONTS["ui"], size, *style)


def font_ui_sb(size, *style):
    extra = ("bold",) if _FONTS["sb_bold"] and "bold" not in style else ()
    return (_FONTS["ui_sb"], size, *extra, *style)


def font_mono(size, *style):
    return (_FONTS["mono"], size, *style)


def fmt_hashrate(h):
    if h is None:
        return "--"
    if h >= 1e6:
        return f"{h / 1e6:.2f} MH/s"
    if h >= 1e3:
        return f"{h / 1e3:.2f} kH/s"
    return f"{h:.1f} H/s"


def fmt_xmr(v):
    if v is None:
        return "--"
    return f"{v:.8f}".rstrip("0").rstrip(".") if v else "0"


def fmt_money(v, symbol="R$"):
    if v is None:
        return "--"
    if v <= -0.01:
        return "-" + fmt_money(-v, symbol)
    if 0 < abs(v) < 0.01:
        return f"< {symbol} 0,01"
    s = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{symbol} {s}"


def fmt_ago(ts):
    """ts em segundos ou milissegundos desde a época."""
    if not ts:
        return "--"
    if ts > 1e12:
        ts /= 1000
    secs = max(0, int(time.time() - ts))
    if secs < 60:
        return f"há {secs}s"
    if secs < 3600:
        return f"há {secs // 60} min"
    if secs < 86400:
        return f"há {secs // 3600} h"
    return f"há {secs // 86400} d"


def fmt_days(days):
    if days is None:
        return "--"
    if days < 1:
        return f"~{max(1, round(days * 24))} h"
    if days < 60:
        return f"~{days:.0f} dias"
    if days < 730:
        return f"~{days / 30:.0f} meses"
    return f"~{days / 365:.1f} anos".replace(".", ",")


def fmt_duration(secs):
    if not secs:
        return "--"
    secs = int(secs)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return f"{d}d {h:02d}h {m:02d}m"
    return f"{h}h {m:02d}m {s:02d}s"


def machine_info():
    """Identifica este PC (nome + CPU) para saber quando a pasta foi copiada para outro."""
    hostname = os.environ.get("COMPUTERNAME") or platform.node() or "pc"
    cpu = platform.processor()
    try:
        if IS_WINDOWS:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                cpu = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        else:
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.lower().startswith("model name"):
                        cpu = line.split(":", 1)[1].strip()
                        break
    except Exception:
        pass
    return {"hostname": hostname, "cpu": cpu, "cores": os.cpu_count()}


def default_rig_id():
    name = (os.environ.get("COMPUTERNAME") or platform.node() or "pc").lower()
    return re.sub(r"[^a-z0-9_-]+", "-", name).strip("-") or "pc"


def pool_worker_name(rig):
    """Rig ID no formato aceito dentro da senha da pool (":" separa o e-mail)."""
    return re.sub(r"[:\s]+", "-", str(rig or "").strip())


def pool_password(url, password, rig):
    """Senha enviada à pool. A supportxmr ignora o rig-id: o nome do PC é a senha (ou "nome:email"),
    e com a senha "x" ela não separa os PCs. Lá, "x" ou vazio vira o Rig ID; o resto não muda."""
    name = pool_worker_name(rig)
    first, sep, rest = password.partition(":")
    if "supportxmr" in url.lower() and first.strip().lower() in ("", "x") and name:
        return name + sep + rest
    return password


def pool_password_field(url, password, rig):
    """Inverso de pool_password: mostra "x" no campo quando a senha salva é só o Rig ID.
    Assim o nome acompanha o Rig ID se ele mudar (ex.: pasta copiada para outro PC)."""
    first, sep, rest = password.partition(":")
    if "supportxmr" in url.lower() and first and first == pool_worker_name(rig):
        return "x" + sep + rest
    return password


def deep_merge(base, override):
    """Aplica `override` sobre `base` preservando campos que o GUI não conhece."""
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        elif k == "pools" and isinstance(v, list) and v and isinstance(out.get(k), list) and out[k]:
            first = deep_merge(out[k][0], v[0]) if isinstance(out[k][0], dict) else v[0]
            out[k] = [first] + out[k][1:]  # mantém pools reserva
        else:
            out[k] = copy.deepcopy(v)
    return out


# ----------------------------------------------------------------------
# Iniciar com o sistema
# ----------------------------------------------------------------------
def autostart_command():
    """Comando que o sistema executa no login: abre o GUI direto na bandeja."""
    script = os.path.abspath(__file__)
    if IS_WINDOWS:
        exe = sys.executable
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")  # sem janela de console
        if os.path.exists(pyw):
            exe = pyw
        return f'"{exe}" "{script}" --tray'
    return f'"{os.path.join(BASE_DIR, "xmrig_control.sh")}" --tray'


def autostart_get():
    """Retorna o comando registrado para iniciar com o sistema, ou None."""
    try:
        if IS_WINDOWS:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG) as k:
                return winreg.QueryValueEx(k, AUTOSTART_NAME)[0]
        if os.path.exists(AUTOSTART_DESKTOP):
            with open(AUTOSTART_DESKTOP, encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("Exec="):
                        return line[5:].strip()
            return ""
    except OSError:
        pass
    return None


def autostart_set(enable):
    if IS_WINDOWS:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG, 0, winreg.KEY_SET_VALUE) as k:
            if enable:
                winreg.SetValueEx(k, AUTOSTART_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
        return
    if enable:
        os.makedirs(os.path.dirname(AUTOSTART_DESKTOP), exist_ok=True)
        with open(AUTOSTART_DESKTOP, "w", encoding="utf-8") as fh:
            fh.write("[Desktop Entry]\nType=Application\nName=XMRig Control\n"
                     "Comment=Abre o XMRig Control na bandeja\n"
                     f"Exec={autostart_command()}\nPath={BASE_DIR}\nTerminal=false\n"
                     "X-GNOME-Autostart-enabled=true\n")
    elif os.path.exists(AUTOSTART_DESKTOP):
        os.remove(AUTOSTART_DESKTOP)


# ----------------------------------------------------------------------
# Agendamento
# ----------------------------------------------------------------------
def parse_hhmm(text):
    m = TIME_RE.match(str(text).strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def schedule_active(sch, now):
    """True se `now` está dentro do horário de mineração. None se o agendamento está desligado.
    Horário que passa da meia-noite (ex.: 22:00 → 07:00) conta para o dia em que começou.
    Início igual ao fim = o dia inteiro."""
    if not sch or not sch.get("enabled"):
        return None
    start, stop = parse_hhmm(sch.get("start")), parse_hhmm(sch.get("stop"))
    if start is None or stop is None:
        return None
    days = set(sch.get("days", range(7)))
    t = now.hour * 60 + now.minute
    today, yesterday = now.weekday(), (now.weekday() - 1) % 7
    if start == stop:
        return today in days
    if start < stop:
        return today in days and start <= t < stop
    if t >= start:
        return today in days
    return t < stop and yesterday in days


def schedule_next_change(sch, now):
    """Próxima mudança (datetime, vai_minerar) nos próximos 8 dias, ou None."""
    current = schedule_active(sch, now)
    if current is None:
        return None
    probe = now.replace(second=0, microsecond=0)
    for _ in range(8 * 24 * 60):
        probe += datetime.timedelta(minutes=1)
        state = schedule_active(sch, probe)
        if state != current:
            return probe, state
    return None


# ----------------------------------------------------------------------
# Cluster: Tailscale, API remota do XMRig e firewall
# ----------------------------------------------------------------------
def run_quiet(args, timeout=15):
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WINDOWS else {}
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, **kw)


def tailscale_exe():
    exe = shutil.which("tailscale")
    if exe:
        return exe
    if IS_WINDOWS:
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env)
            path = os.path.join(base, "Tailscale", "tailscale.exe") if base else ""
            if path and os.path.exists(path):
                return path
    return None


def tailscale_status():
    """(este_pc, outros_pcs) do Tailscale. Levanta RuntimeError com mensagem amigável."""
    exe = tailscale_exe()
    if not exe:
        raise RuntimeError("Tailscale não está instalado")
    r = run_quiet([exe, "status", "--json"])
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError:
        lines = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError(lines[0] if lines else "o comando tailscale status falhou")
    state = data.get("BackendState")
    if state and state != "Running":
        raise RuntimeError(f"Tailscale desconectado ({state})")

    def node(n):
        ips = n.get("TailscaleIPs") or []
        ip = next((i for i in ips if "." in i), ips[0] if ips else None)  # prefere IPv4
        name = n.get("HostName") or (n.get("DNSName") or "").split(".")[0] or ip
        return {"name": name, "ip": ip, "online": bool(n.get("Online")), "os": n.get("OS", "")}

    peers = [node(p) for p in (data.get("Peer") or {}).values()]
    return node(data.get("Self") or {}), [p for p in peers if p["ip"]]


def api_request(host, port, path, token, payload=None, timeout=3):
    """GET (ou POST com payload) na API HTTP de um XMRig."""
    h = f"[{host}]" if ":" in host and not host.startswith("[") else host
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"http://{h}:{port}{path}", data=body, headers=headers,
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8") or "null")


def api_error_text(e):
    if isinstance(e, urllib.error.HTTPError):
        return {401: "token incorreto",
                403: "controle remoto desligado nesse PC"}.get(e.code, f"erro HTTP {e.code}")
    reason = getattr(e, "reason", e)
    text = str(reason)
    if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in text.lower():
        return "sem resposta (PC desligado ou firewall)"
    if "10061" in text or "refused" in text.lower():
        return "XMRig parado ou API fechada"
    if "11001" in text or "getaddrinfo" in text or "Name or service" in text:
        return "endereço não encontrado"
    return text


def estimate_daily_xmr(hr, net, fee):
    """XMR/dia: fração do hashrate da rede x recompensa x 720 blocos/dia, menos a taxa da pool."""
    if not hr or not net or not net.get("difficulty") or not net.get("value"):
        return None
    return hr / (net["difficulty"] / 120) * (net["value"] / ATOMIC) * 720 * (1 - fee)


def parse_num(text):
    """Número digitado pelo usuário (aceita vírgula decimal). None se vazio ou inválido."""
    try:
        v = float(str(text).strip().replace("R$", "").replace(",", "."))
    except ValueError:
        return None
    return v if v >= 0 else None


def fmt_input(v):
    """Valor para um campo de texto: vazio para None, vírgula decimal para números."""
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:g}".replace(".", ",")
    return str(v)


def energy_cost_day(watts, kwh_price):
    """Custo em R$ por dia de um consumo extra contínuo de `watts`."""
    if watts is None or kwh_price is None:
        return None
    return watts * 24 / 1000 * kwh_price


def idle_seconds():
    """Segundos desde o último uso de mouse/teclado, ou None se não der para saber."""
    try:
        if IS_WINDOWS:
            import ctypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(lii)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                return None
            now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
            return ((now - lii.dwTime) & 0xFFFFFFFF) / 1000.0
        if shutil.which("xprintidle"):  # Linux com X11
            r = run_quiet(["xprintidle"], timeout=3)
            return int(r.stdout.strip()) / 1000.0 if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        pass
    return None


def parse_version(text):
    m = VERSION_RE.search(str(text or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def installed_xmrig_version():
    """Versão do xmrig desta pasta (xmrig --version), ou None."""
    if not os.path.exists(DEFAULT_EXE):
        return None
    try:
        r = run_quiet([DEFAULT_EXE, "--version"], timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    v = parse_version(r.stdout)
    return ".".join(map(str, v)) if v else None


def firewall_rule_exists_windows():
    r = run_quiet(["netsh", "advfirewall", "firewall", "show", "rule", f"name={FW_RULE_NAME}"])
    return r.returncode == 0


def firewall_apply_windows(mode, port, exe):
    """Cria (ou remove, no modo local) a regra de entrada. Pede administrador (UAC).
    A regra vale só para o xmrig.exe, nesta porta e vinda do Tailscale ou da sub-rede local."""
    delete = f'netsh advfirewall firewall delete rule name="{FW_RULE_NAME}"'
    if mode == "local":
        cmd = delete
    else:
        remote = TAILSCALE_CIDR if mode == "tailscale" else "LocalSubnet"
        cmd = (f'{delete} >nul 2>&1 & netsh advfirewall firewall add rule name="{FW_RULE_NAME}" '
               f'dir=in action=allow protocol=TCP localport={port} remoteip={remote} '
               f'program="{exe}" profile=any enable=yes')
    import ctypes
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f'/s /c "{cmd}"', None, 0)
    return rc > 32  # <= 32: o usuário recusou o UAC ou houve erro


def firewall_script_linux(mode, port):
    """Comandos do ufw (como texto de shell) para liberar a porta da API."""
    p = str(port)
    rules = [["in", "on", "tailscale0", "to", "any", "port", p, "proto", "tcp"]]
    rules += [["from", net, "to", "any", "port", p, "proto", "tcp"] for net in LAN_CIDRS]
    # Sempre limpa as regras antigas desta porta antes de criar as do modo escolhido
    cmds = [shlex.join(["ufw", "delete", "allow", *r]) + " >/dev/null 2>&1 || true" for r in rules]
    keep = rules[:1] if mode == "tailscale" else rules[1:] if mode == "lan" else []
    cmds += [shlex.join(["ufw", "allow", *r]) for r in keep]
    return "; ".join(cmds)


class XMRigConfigGUI:
    def __init__(self, root, start_hidden=False):
        self.root = root
        self.config_path = DEFAULT_CONFIG
        self.loaded_config = {}
        self.saved_snapshot = None
        self.proc = None
        self.proc_background = False
        self.api_online = False
        self.local_hr = None
        self.settings = self.load_settings()
        self._jobs = queue.Queue()       # resultados de threads, aplicados na thread do Tk
        self._restart = None             # reinício pedido: {"threads", "background", "reason"}
        self._restart_times = deque()    # horários dos reinícios automáticos (limite por hora)
        self.history = self.load_history()
        self._hist_last = 0.0
        self._hr_zero_since = None

        self.root.title("XMRig Control")
        scale = self.root.winfo_fpixels("1i") / 96.0
        self.root.geometry(f"{int(1000 * scale)}x{int(780 * scale)}")
        self.root.minsize(int(840 * scale), int(640 * scale))
        self.root.configure(bg=C["bg"])

        init_fonts(self.root)
        self.setup_style()
        self.setup_ui()

        if os.path.exists(DEFAULT_CONFIG):
            self.load_config_file(DEFAULT_CONFIG, quiet=True)
        elif os.path.exists(EXAMPLE_CONFIG):
            # Projeto recém-clonado: parte do exemplo, mas salva como config.json
            self.load_config_file(EXAMPLE_CONFIG, quiet=True)
            self.config_path = DEFAULT_CONFIG
            self.saved_snapshot = None  # conta como alteração não salva
            self.notebook.select(self.pool_frame)
            self.set_status("Primeiro uso: informe sua carteira na aba Pool e clique em Salvar", "warn")
        self.update_path_label()
        self.validate_wallet()
        self.check_machine()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<Unmap>", self._on_unmap)
        self.setup_tray()
        self._jobs_poll()
        self._watch_process()
        if self.api_enabled_var.get():
            self.root.after(500, self.start_monitor)

        # Aberto pelo "iniciar com o sistema" (--tray): vai direto para a bandeja
        self.started_hidden = start_hidden
        if start_hidden:
            if self.tray:
                self.root.withdraw()
            else:
                self.root.iconify()
            sch = self.settings.get("schedule") or {}
            if self.settings.get("autostart_mine") and not sch.get("enabled"):
                self.root.after(5000, lambda: self.run_xmrig(auto=True))
        self._sched_prev = None
        self.root.after(3000, self._schedule_tick)  # o agendamento decide sozinho se deve minerar

    # ------------------------------------------------------------------
    # Tema
    # ------------------------------------------------------------------
    def setup_style(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        base_font = font_ui(10)
        self.root.option_add("*Font", base_font)
        self.root.option_add("*TCombobox*Listbox*Background", C["surface2"])
        self.root.option_add("*TCombobox*Listbox*Foreground", C["fg"])
        self.root.option_add("*TCombobox*Listbox*selectBackground", C["blue"])
        self.root.option_add("*TCombobox*Listbox*selectForeground", "#ffffff")

        s.configure(".", background=C["bg"], foreground=C["fg"], font=base_font,
                    bordercolor=C["border"], troughcolor=C["bg"], focuscolor=C["blue"])
        s.configure("TFrame", background=C["bg"])
        s.configure("TLabel", background=C["bg"], foreground=C["fg"])
        s.configure("Muted.TLabel", foreground=C["muted"], font=font_ui(9))
        s.configure("Value.TLabel", font=font_mono(10, "bold"))

        s.configure("TLabelframe", background=C["bg"], bordercolor=C["border"],
                    lightcolor=C["bg"], darkcolor=C["bg"], relief="solid", borderwidth=1)
        s.configure("TLabelframe.Label", background=C["bg"], foreground=C["accent"],
                    font=font_ui_sb(10))

        s.configure("TNotebook", background=C["bg"], borderwidth=0, tabmargins=(0, 0, 0, 0))
        s.configure("TNotebook.Tab", background=C["surface"], foreground=C["muted"],
                    padding=(12, 7), borderwidth=0, lightcolor=C["surface"], bordercolor=C["bg"])
        s.map("TNotebook.Tab",
              background=[("selected", C["surface2"]), ("active", C["hover"])],
              foreground=[("selected", C["fg"]), ("active", C["fg"])],
              lightcolor=[("selected", C["accent"])])

        field = dict(fieldbackground=C["surface2"], foreground=C["fg"], bordercolor=C["border"],
                     lightcolor=C["surface2"], darkcolor=C["surface2"], insertcolor=C["fg"], padding=5)
        s.configure("TEntry", **field)
        s.map("TEntry", bordercolor=[("focus", C["blue"])], lightcolor=[("focus", C["blue"])])
        s.configure("TCombobox", background=C["surface2"], arrowcolor=C["fg"],
                    selectbackground=C["blue"], selectforeground="#ffffff", **field)
        s.map("TCombobox",
              fieldbackground=[("readonly", C["surface2"])],
              foreground=[("readonly", C["fg"])],
              background=[("active", C["hover"])],
              bordercolor=[("focus", C["blue"])],
              selectbackground=[("readonly", C["surface2"])],
              selectforeground=[("readonly", C["fg"])])

        s.configure("TCheckbutton", background=C["bg"], foreground=C["fg"],
                    indicatorbackground=C["surface2"], indicatorforeground="#ffffff",
                    indicatorrelief="flat", padding=(0, 3))
        s.map("TCheckbutton",
              background=[("active", C["bg"])],
              indicatorbackground=[("selected", C["blue"]), ("active", C["hover"])])

        btn = dict(borderwidth=1, focusthickness=0, padding=(14, 7), font=font_ui(10))
        s.configure("TButton", background=C["surface2"], foreground=C["fg"],
                    bordercolor=C["border"], lightcolor=C["surface2"], darkcolor=C["surface2"], **btn)
        s.map("TButton",
              background=[("disabled", C["surface"]), ("active", C["hover"])],
              foreground=[("disabled", C["disabled"])])
        for name, color, hi in (("Accent", C["blue"], C["blue_hi"]), ("Danger", C["red"], C["red_hi"])):
            s.configure(f"{name}.TButton", background=color, foreground="#ffffff", bordercolor=color,
                        lightcolor=color, darkcolor=color, **{**btn, "font": font_ui_sb(10)})
            s.map(f"{name}.TButton",
                  background=[("disabled", C["surface"]), ("active", hi)],
                  bordercolor=[("disabled", C["border"])],
                  foreground=[("disabled", C["disabled"])])

        s.configure("Treeview", background=C["surface"], fieldbackground=C["surface"],
                    foreground=C["fg"], rowheight=26, borderwidth=0, font=font_mono(10))
        s.map("Treeview", background=[("selected", C["blue"])])
        s.configure("Treeview.Heading", background=C["surface2"], foreground=C["muted"],
                    relief="flat", borderwidth=0, font=font_ui_sb(9))
        s.map("Treeview.Heading", background=[("active", C["hover"])])

        s.configure("Vertical.TScrollbar", background=C["surface2"], troughcolor=C["bg"],
                    bordercolor=C["bg"], arrowcolor=C["fg"], lightcolor=C["surface2"], darkcolor=C["surface2"])
        s.configure("TSeparator", background=C["border"])
        s.configure("Earn.Horizontal.TProgressbar", troughcolor=C["surface2"], background=C["accent"],
                    bordercolor=C["border"], lightcolor=C["accent"], darkcolor=C["accent"], thickness=14)

    # ------------------------------------------------------------------
    # Estrutura
    # ------------------------------------------------------------------
    def setup_ui(self):
        self.build_header()
        self.build_status_bar()
        self.build_action_bar()

        body = ttk.Frame(self.root)
        body.pack(fill=tk.BOTH, expand=True, padx=16, pady=(10, 0))
        self.notebook = ttk.Notebook(body)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        tabs = [
            ("monitor_frame", "  📈  Monitor  ", self.setup_monitor_tab),
            ("earn_frame", "  💰  Ganhos  ", self.setup_earnings_tab),
            ("cluster_frame", "  🖥  Cluster  ", self.setup_cluster_tab),
            ("auto_frame", "  ⏰  Automação  ", self.setup_automation_tab),
            ("pool_frame", "  🌐  Pool  ", self.setup_pool_tab),
            ("cpu_frame", "  ⚙️  CPU  ", self.setup_cpu_tab),
            ("net_frame", "  🔌  Rede  ", self.setup_network_tab),
            ("adv_frame", "  🔧  Avançado  ", self.setup_advanced_tab),
            ("preview_frame", "  📄  Config JSON  ", self.setup_preview_tab),
        ]
        # Saída do XMRig quando ele roda em segundo plano (sempre no Linux; opcional no Windows)
        tabs.insert(2, ("log_frame", "  📜  Log  ", self.setup_log_tab))
        for attr, title, builder in tabs:
            frame = ttk.Frame(self.notebook, padding=(12, 6, 12, 12))
            setattr(self, attr, frame)
            self.notebook.add(frame, text=" ".join(title.split()))  # compacto: todas as abas cabem na janela
            builder()
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    def build_header(self):
        hdr = tk.Frame(self.root, bg=C["surface"])
        hdr.pack(fill=tk.X)
        left = tk.Frame(hdr, bg=C["surface"])
        left.pack(side=tk.LEFT, padx=18, pady=10)
        tk.Label(left, text="⛏  XMRig Control", font=font_ui_sb(16),
                 bg=C["surface"], fg=C["fg"]).pack(anchor=tk.W)
        tk.Label(left, text="Configuração, execução e monitoramento", font=font_ui(9),
                 bg=C["surface"], fg=C["muted"]).pack(anchor=tk.W)

        right = tk.Frame(hdr, bg=C["surface"])
        right.pack(side=tk.RIGHT, padx=18)
        self.hdr_hashrate = tk.Label(right, text="", font=font_mono(16, "bold"),
                                     bg=C["surface"], fg=C["accent"])
        self.hdr_hashrate.pack(side=tk.RIGHT, padx=(14, 0))
        self.hdr_state = tk.Label(right, text="● Parado", font=font_ui_sb(11),
                                  bg=C["surface"], fg=C["muted"])
        self.hdr_state.pack(side=tk.RIGHT)

    def build_action_bar(self):
        bar = ttk.Frame(self.root, padding=(16, 10))
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Button(bar, text="📂  Abrir…", command=self.load_config).pack(side=tk.LEFT)
        ttk.Button(bar, text="💾  Salvar", command=self.save_config).pack(side=tk.LEFT, padx=6)
        ttk.Button(bar, text="Salvar como…", command=self.save_config_as).pack(side=tk.LEFT)

        self.stop_btn = ttk.Button(bar, text="■  Parar", style="Danger.TButton", command=self.stop_xmrig)
        self.stop_btn.pack(side=tk.RIGHT)
        self.run_btn = ttk.Button(bar, text="▶  Iniciar XMRig", style="Accent.TButton", command=self.run_xmrig)
        self.run_btn.pack(side=tk.RIGHT, padx=6)
        self.stop_btn.state(["disabled"])
        self.background_var = tk.BooleanVar(value=bool(self.settings.get("background", False)))
        if IS_WINDOWS:
            ttk.Checkbutton(bar, text="Em segundo plano (sem janela)", variable=self.background_var,
                            command=self.save_settings).pack(side=tk.RIGHT, padx=(0, 10))

    def build_status_bar(self):
        bar = tk.Frame(self.root, bg=C["surface"])
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        self.status_msg = tk.Label(bar, text="Pronto", anchor=tk.W, font=font_ui(9),
                                   bg=C["surface"], fg=C["muted"])
        self.status_msg.pack(side=tk.LEFT, padx=12, pady=4)
        self.path_label = tk.Label(bar, text="", anchor=tk.E, font=font_ui(9),
                                   bg=C["surface"], fg=C["muted"])
        self.path_label.pack(side=tk.RIGHT, padx=12, pady=4)

    # Helpers de layout
    def card(self, parent, title, expand=False):
        lf = ttk.LabelFrame(parent, text=f"  {title}  ", padding=(16, 10, 16, 12))
        lf.pack(fill=tk.BOTH if expand else tk.X, expand=expand, pady=(10, 0))
        lf.columnconfigure(1, weight=1)
        return lf

    def row(self, card, r, label, widget, hint=None, sticky=tk.W):
        ttk.Label(card, text=label).grid(row=r, column=0, sticky=tk.W, pady=5, padx=(0, 14))
        widget.grid(row=r, column=1, sticky=sticky, pady=5)
        if hint:
            ttk.Label(card, text=hint, style="Muted.TLabel").grid(row=r, column=2, sticky=tk.W, padx=(12, 0))

    def check(self, card, r, text, var):
        ttk.Checkbutton(card, text=text, variable=var).grid(row=r, column=0, columnspan=3, sticky=tk.W, pady=2)

    def scroll_area(self, parent):
        """Área com rolagem vertical (barra e roda do mouse). Retorna o frame onde pôr o conteúdo."""
        canvas = tk.Canvas(parent, bg=C["bg"], highlightthickness=0, borderwidth=0)
        sb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas, padding=(0, 0, 8, 0))
        win = canvas.create_window((0, 0), window=inner, anchor=tk.NW)
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        def refresh(_e=None):
            canvas.configure(scrollregion=(0, 0, inner.winfo_reqwidth(), inner.winfo_reqheight()))
            if inner.winfo_reqheight() > canvas.winfo_height() > 1:
                if not sb.winfo_ismapped():
                    sb.pack(side=tk.RIGHT, fill=tk.Y, before=canvas)
            else:
                sb.pack_forget()
                canvas.yview_moveto(0)

        def wheel(e):
            w = self.root.winfo_containing(e.x_root, e.y_root)
            if w is None or not str(w).startswith(str(canvas)) or not sb.winfo_ismapped():
                return
            if getattr(e, "num", None) in (4, 5):  # Linux
                canvas.yview_scroll(-1 if e.num == 4 else 1, "units")
            else:
                canvas.yview_scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1), "units")

        inner.bind("<Configure>", refresh)
        canvas.bind("<Configure>", lambda e: (canvas.itemconfigure(win, width=e.width), refresh()))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.root.bind_all(seq, wheel, add="+")
        return inner

    @staticmethod
    def wrap_label(parent):
        """Rótulo discreto que quebra linha na largura disponível (use com sticky=EW)."""
        lbl = ttk.Label(parent, text="", style="Muted.TLabel", justify=tk.LEFT)
        lbl.bind("<Configure>", lambda e: lbl.configure(wraplength=max(200, e.width - 4)))
        return lbl

    @staticmethod
    def set_entry(entry, value):
        entry.delete(0, tk.END)
        entry.insert(0, "" if value is None else str(value))

    def set_status(self, msg, kind="info"):
        color = {"info": C["muted"], "ok": C["ok"], "warn": C["warn"], "err": C["err"]}[kind]
        self.status_msg.configure(text=msg, fg=color)

    def set_header_state(self, text, color):
        self.hdr_state.configure(text=text, fg=color)

    def update_path_label(self):
        self.path_label.configure(text=f"Config: {self.config_path}")

    # ------------------------------------------------------------------
    # Abas de configuração
    # ------------------------------------------------------------------
    def setup_pool_tab(self):
        f = self.pool_frame
        c = self.card(f, "Pool")
        self.pool_url = ttk.Combobox(c, values=list(KNOWN_POOLS), width=44)
        self.pool_url.set("pool.supportxmr.com:3333")
        self.pool_url.bind("<<ComboboxSelected>>", self._on_pool_selected)
        self.row(c, 0, "URL da pool", self.pool_url, "host:porta")
        self.keepalive_var = tk.BooleanVar(value=True)
        self.tls_var = tk.BooleanVar(value=False)
        self.check(c, 1, "Manter conexão ativa (keepalive)", self.keepalive_var)
        self.check(c, 2, "Usar TLS/SSL (portas 443 normalmente exigem)", self.tls_var)

        c = self.card(f, "Carteira")
        self.wallet_addr = ttk.Entry(c, font=font_mono(9))
        self.row(c, 0, "Endereço Monero", self.wallet_addr, sticky=tk.EW)
        self.wallet_addr.bind("<KeyRelease>", lambda e: self.validate_wallet())
        self.wallet_addr.bind("<<Paste>>", lambda e: self.root.after(10, self.validate_wallet))
        self.wallet_status = ttk.Label(c, text="", style="Muted.TLabel")
        self.wallet_status.grid(row=1, column=1, sticky=tk.W)
        self.pool_pass = ttk.Entry(c, width=24)
        self.pool_pass.insert(0, "x")
        self.row(c, 2, "Senha", self.pool_pass, "\"x\" = na supportxmr, envia o Rig ID como nome do PC")
        rig = ttk.Frame(c)
        self.rig_id = ttk.Entry(rig, width=24)
        self.rig_id.insert(0, default_rig_id())
        self.rig_id.pack(side=tk.LEFT)
        ttk.Button(rig, text="Usar nome do PC", padding=(8, 3),
                   command=lambda: self.set_entry(self.rig_id, default_rig_id())).pack(side=tk.LEFT, padx=(8, 0))
        self.row(c, 3, "Rig ID", rig, "nome deste PC na pool (um diferente por computador)")

    def setup_cpu_tab(self):
        f = self.cpu_frame
        c = self.card(f, "Threads")
        self.force_threads_var = tk.StringVar(value=str(self.settings.get("threads", "auto")))
        self.row(c, 0, "Threads de mineração",
                 ttk.Combobox(c, textvariable=self.force_threads_var, width=8, state="readonly",
                              values=["auto"] + [str(i) for i in range(1, (os.cpu_count() or 1) + 1)]),
                 f"enviado como --threads ao iniciar; seu PC tem {os.cpu_count()} threads lógicas")
        self.threads_var = tk.StringVar(value="100")
        self.row(c, 1, "Uso de threads (%)",
                 ttk.Combobox(c, textvariable=self.threads_var, values=["25", "50", "66", "75", "100"], width=8),
                 "só vale com threads = auto (o XMRig limita pelo cache L3)")
        self.priority_var = tk.StringVar(value="0")
        self.row(c, 2, "Prioridade",
                 ttk.Combobox(c, textvariable=self.priority_var, values=["0", "1", "2", "3", "4", "5"],
                              width=8, state="readonly"),
                 "0 = ociosa (o PC continua fluido), 5 = máxima")

        c = self.card(f, "Otimizações")
        self.asm_var = tk.StringVar(value="auto")
        self.row(c, 0, "Otimização ASM",
                 ttk.Combobox(c, textvariable=self.asm_var, values=["auto", "none", "intel", "ryzen", "bulldozer"],
                              width=12, state="readonly"))
        self.huge_pages_var = tk.BooleanVar(value=True)
        self.memory_pool_var = tk.BooleanVar(value=False)
        self.check(c, 1, "Huge pages (+10–20% de hashrate)", self.huge_pages_var)
        self.check(c, 2, "Memory pool", self.memory_pool_var)

    def setup_network_tab(self):
        f = self.net_frame
        c = self.card(f, "Conexão")
        self.ip_version_var = tk.StringVar(value="4")
        self.row(c, 0, "Versão IP",
                 ttk.Combobox(c, textvariable=self.ip_version_var, values=["0", "4", "6"], width=8, state="readonly"),
                 "0 = auto, 4 = IPv4, 6 = IPv6")
        self.dns_ttl = ttk.Entry(c, width=10)
        self.dns_ttl.insert(0, "30")
        self.row(c, 1, "DNS TTL (s)", self.dns_ttl)
        self.retries = ttk.Entry(c, width=10)
        self.retries.insert(0, "5")
        self.row(c, 2, "Tentativas de reconexão", self.retries)
        self.retry_pause = ttk.Entry(c, width=10)
        self.retry_pause.insert(0, "5")
        self.row(c, 3, "Pausa entre tentativas (s)", self.retry_pause)

        c = self.card(f, "API HTTP (usada pelo Monitor)")
        self.api_enabled_var = tk.BooleanVar(value=True)
        self.check(c, 0, "Ativar API HTTP local", self.api_enabled_var)
        self.api_port = ttk.Entry(c, width=10)
        self.api_port.insert(0, str(DEFAULT_API_PORT))
        self.row(c, 1, "Porta", self.api_port, "acesso por outros PCs: aba Cluster")
        self.api_token = ttk.Entry(c, width=30, show="•")
        self.row(c, 2, "Token", self.api_token, "obrigatório para acesso pela rede")

    def setup_advanced_tab(self):
        f = self.adv_frame
        c = self.card(f, "Geral")
        self.donate_level = ttk.Entry(c, width=10)
        self.donate_level.insert(0, "0")
        self.row(c, 0, "Nível de doação (%)", self.donate_level, "os binários oficiais aplicam no mínimo 1%")
        self.print_time = ttk.Entry(c, width=10)
        self.print_time.insert(0, "60")
        self.row(c, 1, "Intervalo de log (s)", self.print_time)

        c = self.card(f, "Comportamento")
        self.pause_battery_var = tk.BooleanVar(value=True)
        self.pause_active_var = tk.BooleanVar(value=False)
        self.check(c, 0, "Pausar quando estiver na bateria", self.pause_battery_var)
        self.check(c, 1, "Pausar enquanto o mouse/teclado estiver em uso", self.pause_active_var)

        c = self.card(f, "Console")
        self.colors_var = tk.BooleanVar(value=True)
        self.title_var = tk.BooleanVar(value=True)
        self.check(c, 0, "Cores no terminal", self.colors_var)
        self.check(c, 1, "Mostrar hashrate no título da janela", self.title_var)

    def setup_preview_tab(self):
        f = self.preview_frame
        bar = ttk.Frame(f)
        bar.pack(fill=tk.X, pady=(10, 6))
        ttk.Label(bar, text="Conteúdo que será salvo (campos que o GUI não edita são preservados)",
                  style="Muted.TLabel").pack(side=tk.LEFT)
        ttk.Button(bar, text="📋  Copiar", command=self.copy_preview).pack(side=tk.RIGHT)
        ttk.Button(bar, text="🔄  Atualizar", command=self.refresh_preview).pack(side=tk.RIGHT, padx=6)

        wrap = tk.Frame(f, bg=C["border"])
        wrap.pack(fill=tk.BOTH, expand=True)
        self.preview_text = tk.Text(wrap, wrap=tk.NONE, bg=C["surface"], fg=C["fg"], insertbackground=C["fg"],
                                    relief=tk.FLAT, font=font_mono(10), padx=10, pady=8,
                                    selectbackground=C["blue"])
        sb = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.preview_text.yview)
        self.preview_text.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 1), pady=1)
        self.preview_text.pack(fill=tk.BOTH, expand=True, padx=(1, 0), pady=1)

    def _on_tab_changed(self, _event=None):
        current = self.notebook.select()
        if current == str(self.preview_frame):
            self.refresh_preview()
        elif current == str(self.earn_frame) and time.time() - self._earn_last > EARN_REFRESH_S:
            self.refresh_earnings()
        elif current == str(self.cluster_frame):
            self.refresh_cluster()

    def _on_pool_selected(self, _event=None):
        tls = KNOWN_POOLS.get(self.pool_url.get())
        if tls is not None:
            self.tls_var.set(tls)

    def validate_wallet(self):
        addr = self.wallet_addr.get().strip()
        if not addr:
            self.wallet_status.configure(text="Informe o endereço da sua carteira", foreground=C["muted"])
            return False
        if MONERO_ADDR_RE.match(addr):
            self.wallet_status.configure(text="✔ Endereço Monero válido", foreground=C["ok"])
            return True
        self.wallet_status.configure(text=f"⚠ Formato não reconhecido ({len(addr)} caracteres)",
                                     foreground=C["warn"])
        return False

    # ------------------------------------------------------------------
    # Preferências do GUI (xmrig_control.json)
    # ------------------------------------------------------------------
    @staticmethod
    def load_settings():
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def check_machine(self):
        """Se a pasta veio de outro PC, volta as threads para auto e troca o Rig ID."""
        cur = machine_info()
        saved = self.settings.get("machine")
        if not self.rig_id.get().strip():
            self.set_entry(self.rig_id, default_rig_id())
        if not isinstance(saved, dict):
            # Primeira vez com este recurso: assume que este é o PC já ajustado
            self.settings["machine"] = cur
            self.save_settings()
            return
        same_host = saved.get("hostname", "").lower() == cur["hostname"].lower()
        same_cpu = saved.get("cpu") == cur["cpu"] and saved.get("cores") == cur["cores"]
        if same_host and same_cpu:
            return

        changes = []
        if not same_cpu and self.force_threads_var.get() != "auto":
            changes.append(f"• Threads: {self.force_threads_var.get()} → auto "
                           f"(CPU diferente: {cur['cpu']}, {cur['cores']} threads)")
            self.force_threads_var.set("auto")
        new_rig = default_rig_id()
        if not same_host and self.rig_id.get().strip() != new_rig:
            changes.append(f"• Rig ID: {self.rig_id.get().strip()} → {new_rig}")
            self.set_entry(self.rig_id, new_rig)
        self.settings["machine"] = cur

        if changes and self.loaded_config:
            saved_ok = self.save_config()
        else:
            self.save_settings()
            saved_ok = True
        if changes:
            messagebox.showinfo(
                "Novo computador detectado",
                f"Esta pasta foi configurada em outro PC ({saved.get('hostname', '?')}).\n"
                "Ajustei para este computador:\n\n" + "\n".join(changes) +
                ("" if saved_ok else "\n\n(As mudanças ainda não foram salvas no config.json.)") +
                "\n\nDica: rode o benchmark para achar o melhor número de threads aqui.")
            self.set_status("Ajustado para este computador", "ok")

    def run_background(self):
        """No Linux o GUI sempre roda o XMRig em segundo plano; no Windows é opcional."""
        return (not IS_WINDOWS) or self.background_var.get()

    def save_settings(self):
        self.settings["threads"] = self.force_threads_var.get()
        self.settings["background"] = bool(self.background_var.get())
        if hasattr(self, "minimize_to_tray_var"):
            self.settings["minimize_to_tray"] = bool(self.minimize_to_tray_var.get())
            self.settings["close_to_tray"] = bool(self.close_to_tray_var.get())
            self.settings["autostart_mine"] = bool(self.autostart_mine_var.get())
        if hasattr(self, "usage_var"):
            self.settings["usage"] = {"enabled": bool(self.usage_var.get()),
                                      "active_threads": int(self.usage_threads.get() or 1),
                                      "idle_min": int(self.usage_idle.get() or 5)}
        if hasattr(self, "upd_auto_var"):
            up = self.settings.get("update_check") or {}
            up["enabled"] = bool(self.upd_auto_var.get())
            self.settings["update_check"] = up
        if hasattr(self, "wd_crash_var"):
            self.settings["watchdog"] = {
                "crash": bool(self.wd_crash_var.get()), "zero": bool(self.wd_zero_var.get()),
                "zero_min": int(self.wd_zero_min.get() or 5), "pay_alert": bool(self.wd_pay_var.get())}
        if hasattr(self, "cluster_nodes"):
            self.settings["cluster"] = {"expose": self.expose_mode(), "nodes": self.cluster_nodes}
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
                json.dump(self.settings, fh, indent=4)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Geração / leitura de config
    # ------------------------------------------------------------------
    @staticmethod
    def _int(value, name, lo=None, hi=None):
        try:
            v = int(str(value).strip())
        except ValueError:
            raise ValueError(f"\"{name}\" precisa ser um número inteiro.")
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            raise ValueError(f"\"{name}\" deve estar entre {lo} e {hi}.")
        return v

    def generate_config(self):
        """Campos controlados pelo GUI. Levanta ValueError com mensagem amigável."""
        token = self.api_token.get().strip()
        expose = self.expose_mode()
        if expose != "local" and self.api_enabled_var.get() and not token:
            raise ValueError("Para outros PCs acessarem a API (aba Cluster), defina um token "
                             "na aba Rede ou clique em \"Gerar token\" na aba Cluster.")
        return {
            "api": {"id": None, "worker-id": None},
            "http": {
                "enabled": self.api_enabled_var.get(),
                # Rede: escuta em todas as interfaces; quem entra é decidido pelo firewall + token
                "host": "127.0.0.1" if expose == "local" else "0.0.0.0",
                "port": self._int(self.api_port.get(), "Porta da API", 1, 65535),
                "access-token": token or None,
                # false = aceita pausar/retomar (e alterar o config) de quem tem o token
                "restricted": expose == "local" or not self.remote_ctrl_var.get(),
            },
            "autosave": True,
            "colors": self.colors_var.get(),
            "title": self.title_var.get(),
            "randomx": {
                "init": -1, "init-avx2": -1, "mode": "auto",
                "1gb-pages": False, "rdmsr": True, "wrmsr": True,
                "cache_qos": False, "numa": True, "scratchpad_prefetch_mode": 1,
            },
            "cpu": {
                "enabled": True,
                "huge-pages": self.huge_pages_var.get(),
                "huge-pages-jit": False,
                "max-threads-hint": self._int(self.threads_var.get(), "Uso de threads", 1, 100),
                "hw-aes": None,
                "priority": self._int(self.priority_var.get(), "Prioridade", 0, 5),
                "memory-pool": self.memory_pool_var.get(),
                "yield": True,
                "asm": self.asm_var.get(),
                "argon2-impl": None,
                # true = XMRig detecta as threads sozinho (respeitando max-threads-hint)
                "argon2": True,
                "ghostrider": True,
                "rx": True,
                "rx/wow": True,
                "cn/0": False,
                "rx/arq": "rx/wow",
            },
            "opencl": {"enabled": False},
            "cuda": {"enabled": False},
            "donate-level": self._int(self.donate_level.get(), "Nível de doação", 0, 99),
            "pools": [{
                "url": self.pool_url.get().strip(),
                "user": self.wallet_addr.get().strip(),
                "pass": pool_password(self.pool_url.get(), self.pool_pass.get(), self.rig_id.get()),
                "rig-id": self.rig_id.get().strip() or None,
                "nicehash": False,
                "keepalive": self.keepalive_var.get(),
                "enabled": True,
                "tls": self.tls_var.get(),
            }],
            "retries": self._int(self.retries.get(), "Tentativas de reconexão", 0),
            "retry-pause": self._int(self.retry_pause.get(), "Pausa entre tentativas", 1),
            "print-time": self._int(self.print_time.get(), "Intervalo de log", 1),
            "health-print-time": 60,
            "dns": {
                "ip_version": self._int(self.ip_version_var.get(), "Versão IP"),
                "ttl": self._int(self.dns_ttl.get(), "DNS TTL", 0),
            },
            "verbose": 0,
            "watch": True,
            "pause-on-battery": self.pause_battery_var.get(),
            "pause-on-active": self.pause_active_var.get(),
        }

    def build_full_config(self):
        return deep_merge(self.loaded_config, self.generate_config())

    def _snapshot(self):
        return json.dumps(self.generate_config(), sort_keys=True)

    def is_dirty(self):
        try:
            return self._snapshot() != self.saved_snapshot
        except ValueError:
            return True

    def refresh_preview(self):
        self.preview_text.delete("1.0", tk.END)
        try:
            text = json.dumps(self.build_full_config(), indent=4, ensure_ascii=False)
        except ValueError as e:
            text = f"// Erro: {e}"
        self.preview_text.insert(tk.END, text)

    def copy_preview(self):
        self.refresh_preview()
        self.root.clipboard_clear()
        self.root.clipboard_append(self.preview_text.get("1.0", tk.END))
        self.set_status("Config copiada para a área de transferência", "ok")

    def save_config(self, path=None):
        path = path or self.config_path
        try:
            full = self.build_full_config()
        except ValueError as e:
            messagebox.showerror("Valor inválido", str(e))
            return False
        if not self.validate_wallet() and not messagebox.askyesno(
                "Carteira", "O endereço da carteira parece inválido.\nSalvar mesmo assim?"):
            return False
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(full, fh, indent=4, ensure_ascii=False)
        except OSError as e:
            messagebox.showerror("Erro ao salvar", str(e))
            return False
        self.config_path = path
        self.loaded_config = full
        self.saved_snapshot = self._snapshot()
        self.save_settings()
        self.update_path_label()
        running = " — o XMRig recarrega sozinho" if self.xmrig_running() or self.api_online else ""
        self.set_status(f"Salvo em {os.path.basename(path)}{running}", "ok")
        return True

    def save_config_as(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json", initialdir=os.path.dirname(self.config_path),
            initialfile=os.path.basename(self.config_path),
            filetypes=[("JSON", "*.json"), ("Todos os arquivos", "*.*")])
        if path:
            self.save_config(path)

    def load_config(self):
        path = filedialog.askopenfilename(
            initialdir=os.path.dirname(self.config_path),
            filetypes=[("JSON", "*.json"), ("Todos os arquivos", "*.*")])
        if path:
            self.load_config_file(path)

    def load_config_file(self, path, quiet=False):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                config = json.load(fh)
        except (OSError, json.JSONDecodeError) as e:
            if quiet:
                self.set_status(f"Não foi possível ler {os.path.basename(path)}: {e}", "err")
            else:
                messagebox.showerror("Erro ao carregar", f"{path}\n\n{e}")
            return

        pools = config.get("pools") or []
        if pools:
            pool = pools[0]
            self.pool_url.set(pool.get("url", ""))
            self.set_entry(self.wallet_addr, pool.get("user", ""))
            self.set_entry(self.rig_id, pool.get("rig-id", ""))
            self.set_entry(self.pool_pass, pool_password_field(
                pool.get("url") or "", pool.get("pass") or "", pool.get("rig-id")))
            self.keepalive_var.set(bool(pool.get("keepalive", True)))
            self.tls_var.set(bool(pool.get("tls", False)))

        cpu = config.get("cpu", {})
        self.threads_var.set(str(cpu.get("max-threads-hint", 100)))
        self.huge_pages_var.set(bool(cpu.get("huge-pages", True)))
        self.asm_var.set(str(cpu.get("asm", "auto")).lower() if cpu.get("asm") not in (True, None) else "auto")
        self.priority_var.set(str(cpu.get("priority") or 0))
        self.memory_pool_var.set(bool(cpu.get("memory-pool", False)))

        dns = config.get("dns", {})
        self.ip_version_var.set(str(dns.get("ip_version", 4)))
        self.set_entry(self.dns_ttl, dns.get("ttl", 30))

        http = config.get("http", {})
        self.api_enabled_var.set(bool(http.get("enabled", False)))
        self.set_entry(self.api_port, http.get("port") or DEFAULT_API_PORT)
        self.set_entry(self.api_token, http.get("access-token") or "")
        if str(http.get("host") or "127.0.0.1") in ("127.0.0.1", "localhost", "::1"):
            mode = "local"
        else:
            mode = (self.settings.get("cluster") or {}).get("expose")
            mode = mode if mode in ("tailscale", "lan") else "tailscale"
        self.set_expose(mode)
        self.remote_ctrl_var.set(not http.get("restricted", True))

        self.set_entry(self.retries, config.get("retries", 5))
        self.set_entry(self.retry_pause, config.get("retry-pause", 5))
        self.set_entry(self.donate_level, config.get("donate-level", 0))
        self.set_entry(self.print_time, config.get("print-time", 60))
        self.pause_battery_var.set(bool(config.get("pause-on-battery", True)))
        self.pause_active_var.set(bool(config.get("pause-on-active", False)))
        self.colors_var.set(bool(config.get("colors", True)))
        self.title_var.set(bool(config.get("title", True)))

        self.loaded_config = config
        self.config_path = path
        try:
            self.saved_snapshot = self._snapshot()
        except ValueError:
            self.saved_snapshot = None
        self.update_path_label()
        self.validate_wallet()
        self.save_settings()  # guarda o modo de acesso da API lido do config
        self.set_status(f"Config carregada: {os.path.basename(path)}", "ok")
        if pools and (pools[0].get("pass") or "") != pool_password(
                self.pool_url.get(), self.pool_pass.get(), self.rig_id.get()):
            # Config antigo, com a senha "x": conta como alteração até ser salvo
            self.saved_snapshot = None
            self.set_status("Clique em Salvar para a supportxmr identificar este PC pelo Rig ID", "warn")

    # ------------------------------------------------------------------
    # Execução do XMRig
    # ------------------------------------------------------------------
    def xmrig_running(self):
        return self.proc is not None and self.proc.poll() is None

    def run_xmrig(self, auto=False, threads=None, background=None, restart=False):
        """Inicia o XMRig. auto=True (agendamento/início com o sistema): sem perguntas,
        sempre em segundo plano e usando o config já salvo. Retorna True se iniciou.
        threads/background substituem as escolhas da tela; restart=True ignora a API
        ainda marcada como online pelo XMRig que acabou de fechar."""
        if self.xmrig_running():
            self.set_status("O XMRig já está rodando", "warn")
            return False
        if self.api_online and not restart:
            if not auto:
                messagebox.showinfo("XMRig", "Já existe um XMRig rodando (aberto fora deste programa).")
            return False

        exe = DEFAULT_EXE
        if not os.path.exists(exe):
            if auto:
                self.auto_error(f"{EXE_NAME} não encontrado: instale o XMRig primeiro")
                return False
            if not IS_WINDOWS and os.path.exists(os.path.join(BASE_DIR, "setup_linux.sh")):
                if not messagebox.askyesno(
                        "XMRig não instalado",
                        "O executável do XMRig para Linux não está nesta pasta.\n"
                        "Instale rodando no terminal:\n\n    bash setup_linux.sh\n\n"
                        "Quer selecionar um executável manualmente?"):
                    return
            exe = filedialog.askopenfilename(
                title=f"Selecione o {EXE_NAME}",
                filetypes=[("Executável", "*.exe")] if IS_WINDOWS else [("Todos os arquivos", "*")])
            if not exe:
                return False

        if auto:
            if not os.path.exists(self.config_path):
                self.auto_error("config.json não existe: configure e salve no XMRig Control")
                return False
        elif self.is_dirty() or not os.path.exists(self.config_path):
            ans = messagebox.askyesnocancel(
                "Alterações não salvas",
                f"Salvar as alterações em {os.path.basename(self.config_path)} antes de iniciar?")
            if ans is None:
                return False
            if ans and not self.save_config():
                return False

        args = [exe, "-c", self.config_path]
        if threads is None:
            threads = self.usage_wanted_threads()[0]
        threads = str(threads)
        self._cur_threads = threads
        if threads.isdigit():
            # Neste CPU o XMRig ignora listas de threads do config acima de 2; só o --threads vale
            args.append(f"--threads={threads}")
        if not auto:
            self.save_settings()

        # Inícios automáticos são sempre sem janela (o app pode estar só na bandeja)
        if background is None:
            background = True if auto else self.run_background()
        self.proc_background = background
        try:
            if not background:
                # Windows: abre no próprio console
                self.proc = subprocess.Popen(args, cwd=os.path.dirname(exe),
                                             creationflags=subprocess.CREATE_NEW_CONSOLE)
            else:
                # Segundo plano: sem janela, e a saída vai para xmrig.log (aba Log)
                open(LOG_FILE, "w").close()
                args += ["--no-color", f"--log-file={LOG_FILE}"]
                quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if IS_WINDOWS:
                    self.proc = subprocess.Popen(args, cwd=os.path.dirname(exe),
                                                 creationflags=subprocess.CREATE_NO_WINDOW, **quiet)
                else:
                    self.proc = subprocess.Popen(args, cwd=os.path.dirname(exe), start_new_session=True, **quiet)
        except OSError as e:
            if auto:
                self.auto_error(f"erro ao iniciar o XMRig: {e}")
            else:
                messagebox.showerror("Erro ao iniciar", str(e))
            return False

        self.set_header_state("● Iniciando…", C["warn"])
        where = "em segundo plano, saída na aba Log" if background else "no console"
        self.set_status(f"XMRig iniciado {where} (PID {self.proc.pid})", "ok")
        self._refresh_buttons()
        if self.api_enabled_var.get():
            if not auto:
                self.notebook.select(self.monitor_frame)
            self.root.after(1500, self.start_monitor)
        elif background and not auto:
            self.notebook.select(self.log_frame)
        return True

    def auto_error(self, msg):
        """Erro numa ação automática: barra de status + notificação da bandeja (sem janelas modais)."""
        self.set_status(f"Automação: {msg}", "err")
        self.tray_notify("XMRig Control", msg)

    def stop_xmrig(self):
        if self.xmrig_running():
            self._stopping = True  # o código de saída de um processo encerrado não é erro
            self.proc.terminate()
            self.set_status("Encerrando o XMRig…", "info")
            return
        if self.api_online and messagebox.askyesno(
                "Parar XMRig", "Este XMRig foi aberto fora deste programa.\n"
                               f"Encerrar todos os processos {EXE_NAME}?"):
            if IS_WINDOWS:
                cmd = ["taskkill", "/IM", EXE_NAME, "/F"]
                result = subprocess.run(cmd, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                result = subprocess.run(["pkill", "-TERM", "-x", "xmrig"], capture_output=True)
            if result.returncode == 0:
                self.set_status("XMRig encerrado", "info")
            else:
                # Ex.: no Linux um XMRig iniciado com sudo não pode ser encerrado por usuário comum
                self.set_status("Não foi possível encerrar o XMRig (iniciado como administrador/root?)", "err")

    def _watch_process(self):
        if self.proc is not None:
            code = self.proc.poll()
            if code is not None:
                was_background = self.proc_background
                self.proc = None
                restart, self._restart = self._restart, None
                if restart:
                    self._stopping = False
                    if self.run_xmrig(auto=True, threads=restart["threads"],
                                      background=restart["background"], restart=True):
                        self.set_status(f"XMRig reiniciado: {restart['reason']}", "ok")
                    self._refresh_buttons()
                    self.root.after(1000, self._watch_process)
                    return
                if getattr(self, "_stopping", False):
                    self.set_status("XMRig parado", "info")
                else:
                    self.set_status(f"XMRig encerrou (código {code})", "warn" if code else "info")
                    self._on_crash(code, was_background)
                self._stopping = False
                if not self.api_online:
                    self.set_header_state("● Parado", C["muted"])
                    self.hdr_hashrate.configure(text="")
        self._refresh_buttons()
        self.root.after(1000, self._watch_process)

    def _refresh_buttons(self):
        running = self.xmrig_running() or self.api_online
        self.run_btn.state(["disabled"] if running else ["!disabled"])
        self.stop_btn.state(["!disabled"] if running else ["disabled"])

    def on_close(self):
        """Botão X: vai para a bandeja se essa opção estiver ligada; senão, sai."""
        if self.tray and self.close_to_tray_var.get():
            self.hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self):
        self.show_window()  # as perguntas abaixo precisam da janela visível
        if self.is_dirty():
            ans = messagebox.askyesnocancel("Sair", "Há alterações não salvas. Salvar antes de sair?")
            if ans is None:
                return
            if ans and not self.save_config():
                return
        if self.xmrig_running():
            hidden = self.proc_background
            ans = messagebox.askyesnocancel(
                "Sair",
                "O XMRig ainda está rodando" + (" em segundo plano, sem janela" if hidden else "") + ".\n"
                "Encerrá-lo também?" +
                ("\n\nSe escolher Não, ele continua minerando escondido. Para pará-lo depois, "
                 "abra o XMRig Control e clique em Parar." if hidden else ""))
            if ans is None:
                return
            if ans:
                self.proc.terminate()
        self.monitoring = False
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    # ------------------------------------------------------------------
    # Bandeja do sistema
    # ------------------------------------------------------------------
    def setup_tray(self):
        self.tray = None
        self._tray_queue = queue.Queue()
        self._tray_state = None
        self._tray_mining = False
        self._tray_hint_shown = False
        if HAS_TRAY:
            try:
                menu = pystray.Menu(
                    pystray.MenuItem("Abrir XMRig Control", lambda: self._tray_queue.put("show"), default=True),
                    pystray.MenuItem(lambda item: "■  Parar mineração" if self._tray_mining else "▶  Iniciar mineração",
                                     lambda: self._tray_queue.put("toggle")),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("Sair", lambda: self._tray_queue.put("quit")),
                )
                self.tray = pystray.Icon("xmrig-control", self._tray_image(C["muted"]), "XMRig Control", menu)
                self.tray.run_detached()
            except Exception:
                self.tray = None  # ex.: Linux sem suporte a ícones de bandeja
        self._tray_poll()

    @staticmethod
    def _tray_image(color):
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=C["surface2"])
        d.ellipse((14, 14, 50, 50), fill=color)
        d.ellipse((24, 24, 40, 40), fill=C["surface2"])
        return img

    def _tray_poll(self):
        # Os cliques no menu chegam pela thread do pystray: executa na thread do Tk
        try:
            while True:
                cmd = self._tray_queue.get_nowait()
                if cmd == "show":
                    self.show_window()
                elif cmd == "toggle":
                    if self.xmrig_running():
                        self.stop_xmrig()
                    elif self.api_online:
                        self.show_window()  # XMRig aberto fora do app: stop_xmrig pergunta antes
                        self.stop_xmrig()
                    else:
                        self.run_xmrig(auto=True)
                elif cmd == "quit":
                    self.quit_app()
                    return
        except queue.Empty:
            pass
        self._tray_ticks = getattr(self, "_tray_ticks", 0) + 1
        if self._tray_ticks % 5 == 0:  # ~1 s: cor e dica do ícone
            self._update_tray()
        self.root.after(200, self._tray_poll)

    def _update_tray(self):
        if not self.tray:
            return
        paused = self.hdr_state.cget("text").startswith("⏸")
        mining = self.xmrig_running() or self.api_online
        self._tray_mining = mining
        state = "paused" if paused else ("mining" if mining else "stopped")
        if state != self._tray_state:
            color = {"paused": C["warn"], "mining": C["accent"], "stopped": C["muted"]}[state]
            self.tray.icon = self._tray_image(color)
            self._tray_state = state
            try:
                self.tray.update_menu()
            except Exception:
                pass
        hr = self.hdr_hashrate.cget("text")
        label = {"paused": "Pausado", "mining": "Minerando", "stopped": "Parado"}[state]
        has_hr = mining and any(ch.isdigit() for ch in hr)
        self.tray.title = f"XMRig Control — {label}" + (f" · {hr}" if has_hr else "")

    def tray_notify(self, title, msg):
        if self.tray and getattr(self.tray, "HAS_NOTIFICATION", False):
            try:
                self.tray.notify(msg, title)
            except Exception:
                pass

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def hide_to_tray(self):
        self.root.withdraw()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            what = "O XMRig continua minerando. " if (self.xmrig_running() or self.api_online) else ""
            self.tray_notify("XMRig Control está na bandeja",
                             what + "Clique no ícone para abrir; use Sair no menu para fechar.")

    def _on_unmap(self, event):
        # Minimizar (–) manda para a bandeja, se a opção estiver ligada
        if event.widget is self.root and self.tray and self.minimize_to_tray_var.get():
            self.root.after(50, lambda: self.root.state() == "iconic" and self.hide_to_tray())

    # ------------------------------------------------------------------
    # Aba Automação: bandeja, iniciar com o sistema e agendamento
    # ------------------------------------------------------------------
    def setup_automation_tab(self):
        f = self.scroll_area(self.auto_frame)  # muitos cards: rola se a janela for baixa
        st = self.settings

        c = self.card(f, "Bandeja do sistema")
        self.minimize_to_tray_var = tk.BooleanVar(value=bool(st.get("minimize_to_tray", True)))
        self.close_to_tray_var = tk.BooleanVar(value=bool(st.get("close_to_tray", False)))
        ttk.Checkbutton(c, text="Minimizar (–) manda para a bandeja", variable=self.minimize_to_tray_var,
                        command=self.save_settings).grid(row=0, column=0, columnspan=3, sticky=tk.W, pady=2)
        ttk.Checkbutton(c, text="Fechar (X) manda para a bandeja em vez de sair (para sair: Sair no menu do ícone)",
                        variable=self.close_to_tray_var, command=self.save_settings).grid(
            row=1, column=0, columnspan=3, sticky=tk.W, pady=2)
        if not HAS_TRAY:
            ttk.Label(c, text="⚠ Ícone na bandeja indisponível. Instale com:  python -m pip install pystray pillow",
                      foreground=C["warn"]).grid(row=2, column=0, columnspan=3, sticky=tk.W, pady=(4, 0))

        c = self.card(f, "Iniciar com o sistema")
        current = autostart_get()
        self.autostart_var = tk.BooleanVar(value=current is not None)
        if current is not None and current != autostart_command():
            try:
                autostart_set(True)  # a pasta mudou de lugar: atualiza o caminho
            except OSError:
                pass
        ttk.Checkbutton(c, text="Abrir o XMRig Control ao entrar no " + ("Windows" if IS_WINDOWS else "sistema") +
                        " (direto na bandeja)", variable=self.autostart_var,
                        command=self._toggle_autostart).grid(row=0, column=0, columnspan=3, sticky=tk.W, pady=2)
        self.autostart_mine_var = tk.BooleanVar(value=bool(st.get("autostart_mine", False)))
        ttk.Checkbutton(c, text="Começar a minerar logo ao abrir (ignorado se o agendamento estiver ligado)",
                        variable=self.autostart_mine_var, command=self.save_settings).grid(
            row=1, column=0, columnspan=3, sticky=tk.W, pady=2)

        c = self.card(f, "Agendamento")
        sch = st.get("schedule") or {}
        self.sched_enabled_var = tk.BooleanVar(value=bool(sch.get("enabled", False)))
        ttk.Checkbutton(c, text="Minerar somente no horário abaixo (inicia e para sozinho)",
                        variable=self.sched_enabled_var).grid(row=0, column=0, columnspan=3, sticky=tk.W, pady=2)
        times = ttk.Frame(c)
        times.grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=6)
        ttk.Label(times, text="Começar às").pack(side=tk.LEFT)
        self.sched_start = ttk.Entry(times, width=7, justify=tk.CENTER)
        self.sched_start.insert(0, sch.get("start", "22:00"))
        self.sched_start.pack(side=tk.LEFT, padx=(8, 18))
        ttk.Label(times, text="Parar às").pack(side=tk.LEFT)
        self.sched_stop = ttk.Entry(times, width=7, justify=tk.CENTER)
        self.sched_stop.insert(0, sch.get("stop", "07:00"))
        self.sched_stop.pack(side=tk.LEFT, padx=(8, 18))
        ttk.Label(times, text="(HH:MM; se o fim for antes do início, passa da meia-noite)",
                  style="Muted.TLabel").pack(side=tk.LEFT)
        days = ttk.Frame(c)
        days.grid(row=2, column=0, columnspan=3, sticky=tk.W)
        ttk.Label(days, text="Dias").pack(side=tk.LEFT, padx=(0, 10))
        chosen = set(sch.get("days", range(7)))
        self.sched_day_vars = []
        for i, name in enumerate(WEEKDAYS):
            var = tk.BooleanVar(value=i in chosen)
            ttk.Checkbutton(days, text=name, variable=var).pack(side=tk.LEFT, padx=(0, 8))
            self.sched_day_vars.append(var)
        bar = ttk.Frame(c)
        bar.grid(row=3, column=0, columnspan=3, sticky=tk.W, pady=(10, 0))
        ttk.Button(bar, text="💾  Salvar agendamento", command=self.save_schedule).pack(side=tk.LEFT)
        self.sched_status = ttk.Label(bar, text="", style="Muted.TLabel")
        self.sched_status.pack(side=tk.LEFT, padx=(14, 0))

        c = self.card(f, "Vigia e alertas")
        wd = st.get("watchdog") or {}
        self.wd_crash_var = tk.BooleanVar(value=bool(wd.get("crash", True)))
        self.wd_zero_var = tk.BooleanVar(value=bool(wd.get("zero", True)))
        self.wd_pay_var = tk.BooleanVar(value=bool(wd.get("pay_alert", True)))
        ttk.Checkbutton(c, text=f"Reiniciar o XMRig se ele fechar sozinho (só em segundo plano; "
                                f"no máximo {WATCH_MAX_RESTARTS} vezes por hora)",
                        variable=self.wd_crash_var, command=self.save_settings).grid(
            row=0, column=0, columnspan=3, sticky=tk.W, pady=2)
        zero = ttk.Frame(c)
        zero.grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=2)
        ttk.Checkbutton(zero, text="Reiniciar se o hashrate ficar zerado por", variable=self.wd_zero_var,
                        command=self.save_settings).pack(side=tk.LEFT)
        self.wd_zero_min = ttk.Combobox(zero, values=["3", "5", "10", "15", "30"], width=4, state="readonly")
        self.wd_zero_min.set(str(wd.get("zero_min", 5)))
        self.wd_zero_min.bind("<<ComboboxSelected>>", lambda e: self.save_settings())
        self.wd_zero_min.pack(side=tk.LEFT, padx=6)
        ttk.Label(zero, text="min (usa a API; sem efeito com o XMRig pausado)", style="Muted.TLabel").pack(side=tk.LEFT)
        ttk.Checkbutton(c, text=f"Avisar quando a pool fizer um pagamento (consulta a supportxmr a cada "
                                f"{PAY_CHECK_S // 60} min)",
                        variable=self.wd_pay_var, command=self.save_settings).grid(
            row=2, column=0, columnspan=3, sticky=tk.W, pady=2)
        self.wd_status = ttk.Label(c, text="Nenhum evento da vigia até agora", style="Muted.TLabel")
        self.wd_status.grid(row=3, column=0, columnspan=3, sticky=tk.W, pady=(4, 0))
        self.root.after(30000, self._pay_tick)

        c = self.card(f, "Uso do PC")
        us = st.get("usage") or {}
        cores = os.cpu_count() or 2
        self.usage_var = tk.BooleanVar(value=bool(us.get("enabled", False)))
        ttk.Checkbutton(c, text="Minerar com menos threads enquanto eu uso o PC (e com todas quando ele está ocioso)",
                        variable=self.usage_var, command=self._on_usage_changed).grid(
            row=0, column=0, columnspan=3, sticky=tk.W, pady=2)
        row = ttk.Frame(c)
        row.grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=4)
        ttk.Label(row, text="Threads enquanto uso o PC").pack(side=tk.LEFT)
        self.usage_threads = ttk.Combobox(row, values=[str(i) for i in range(1, cores)] or ["1"], width=4,
                                          state="readonly")
        self.usage_threads.set(str(us.get("active_threads", max(1, cores // 4))))
        self.usage_threads.bind("<<ComboboxSelected>>", lambda e: self._on_usage_changed())
        self.usage_threads.pack(side=tk.LEFT, padx=(6, 18))
        ttk.Label(row, text="Ocioso depois de").pack(side=tk.LEFT)
        self.usage_idle = ttk.Combobox(row, values=["1", "2", "5", "10", "15", "30"], width=4, state="readonly")
        self.usage_idle.set(str(us.get("idle_min", 5)))
        self.usage_idle.bind("<<ComboboxSelected>>", lambda e: self._on_usage_changed())
        self.usage_idle.pack(side=tk.LEFT, padx=6)
        ttk.Label(row, text="min sem mouse/teclado (aí usa as threads da aba CPU)", style="Muted.TLabel").pack(side=tk.LEFT)
        self.usage_status = ttk.Label(c, text="", style="Muted.TLabel")
        self.usage_status.grid(row=2, column=0, columnspan=3, sticky=tk.W)
        ttk.Label(c, text="Cada troca reinicia o XMRig (alguns segundos sem minerar), no máximo uma por minuto. "
                          "Vale para o XMRig iniciado por este app, que passa a rodar em segundo plano.", style="Muted.TLabel").grid(
            row=3, column=0, columnspan=3, sticky=tk.W, pady=(2, 0))
        self._usage_last_switch = 0.0
        self.root.after(USAGE_TICK_MS, self._usage_tick)

        c = self.card(f, "Atualização do XMRig")
        up = st.get("update_check") or {}
        self.upd_auto_var = tk.BooleanVar(value=bool(up.get("enabled", True)))
        bar = ttk.Frame(c)
        bar.grid(row=0, column=0, columnspan=3, sticky=tk.W)
        self.upd_label = ttk.Label(bar, text="Versão instalada: verificando…")
        self.upd_label.pack(side=tk.LEFT)
        self.upd_btn = ttk.Button(bar, text="⬇  Atualizar…", style="Accent.TButton", command=self.update_xmrig)
        self.upd_check_btn = ttk.Button(bar, text="🔄  Verificar agora", command=lambda: self._read_installed_version(
            then=lambda: self.check_update(force=True)))
        self.upd_check_btn.pack(side=tk.LEFT, padx=(14, 0))
        ttk.Checkbutton(c, text="Verificar uma vez por dia e avisar na bandeja (consulta só o GitHub do XMRig)",
                        variable=self.upd_auto_var, command=self.save_settings).grid(
            row=1, column=0, columnspan=3, sticky=tk.W, pady=(6, 0))
        self._xmrig_version = None
        self._latest_version = up.get("latest")
        self.root.after(1500, self._read_installed_version)
        self.root.after(60000, self._update_tick)

        ttk.Label(f, text="O agendamento e o início automático só funcionam com o XMRig Control aberto "
                          "(pode ficar só na bandeja). Mineração iniciada por eles roda em segundo plano, "
                          "sem janela e sem o MSR mod.", style="Muted.TLabel", wraplength=900,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(10, 0))
        self.root.after(100, self._update_schedule_status)

    def _toggle_autostart(self):
        want = self.autostart_var.get()
        try:
            autostart_set(want)
        except OSError as e:
            self.autostart_var.set(not want)
            messagebox.showerror("Iniciar com o sistema", f"Não foi possível alterar:\n{e}")
            return
        self.set_status("Vai abrir junto com o sistema, na bandeja" if want else "Não abre mais com o sistema", "ok")

    def save_schedule(self):
        start, stop = self.sched_start.get().strip(), self.sched_stop.get().strip()
        if parse_hhmm(start) is None or parse_hhmm(stop) is None:
            messagebox.showerror("Agendamento", "Use o formato HH:MM, por exemplo 22:00 e 07:30.")
            return
        days = [i for i, v in enumerate(self.sched_day_vars) if v.get()]
        if self.sched_enabled_var.get() and not days:
            messagebox.showerror("Agendamento", "Escolha pelo menos um dia da semana.")
            return
        self.settings["schedule"] = {"enabled": self.sched_enabled_var.get(), "start": start,
                                     "stop": stop, "days": days}
        self.save_settings()
        self._sched_prev = None  # reavalia já: se estiver no horário, começa agora
        self._schedule_tick(reschedule=False)
        self.set_status("Agendamento salvo", "ok")

    def _schedule_tick(self, reschedule=True):
        sch = self.settings.get("schedule") or {}
        active = schedule_active(sch, datetime.datetime.now())
        if active is None:
            self._sched_prev = None
        elif self._sched_prev is None:
            # Ao abrir o programa ou salvar o agendamento: começa se já estiver no horário
            if active and self.run_xmrig(auto=True):
                self.tray_notify("XMRig Control", "Mineração iniciada pelo agendamento")
            self._sched_prev = active
        elif active != self._sched_prev:
            if active:
                if self.run_xmrig(auto=True):
                    self.tray_notify("XMRig Control", "Mineração iniciada pelo agendamento")
            elif self.xmrig_running():
                self.stop_xmrig()
                self.tray_notify("XMRig Control", "Mineração parada pelo agendamento")
            self._sched_prev = active
        self._update_schedule_status()
        if reschedule:
            self.root.after(SCHEDULE_TICK_MS, self._schedule_tick)

    def _update_schedule_status(self):
        sch = self.settings.get("schedule") or {}
        nxt = schedule_next_change(sch, datetime.datetime.now())
        if not sch.get("enabled"):
            text = "Agendamento desligado"
        elif nxt is None:
            text = "Nenhuma mudança prevista nos próximos dias"
        else:
            when, mine = nxt
            today = datetime.date.today()
            day = ("hoje" if when.date() == today else
                   "amanhã" if when.date() == today + datetime.timedelta(days=1) else
                   WEEKDAYS[when.weekday()].lower())
            text = f"Próxima ação: {'iniciar' if mine else 'parar'} {day} às {when:%H:%M}"
        self.sched_status.configure(text=text)

    # ------------------------------------------------------------------
    # Vigia: reinício automático e alertas
    # ------------------------------------------------------------------
    def notify(self, msg, kind="warn"):
        """Evento da vigia: barra de status, card da Automação e notificação da bandeja."""
        self.set_status(msg, kind)
        self.wd_status.configure(text=f"{time.strftime('%d/%m %H:%M')} — {msg}",
                                 foreground={"ok": C["ok"], "err": C["err"]}.get(kind, C["warn"]))
        self.tray_notify("XMRig Control", msg)

    def _restart_allowed(self):
        """Limita os reinícios automáticos para não entrar em loop se algo estiver quebrado."""
        now = time.time()
        while self._restart_times and now - self._restart_times[0] > 3600:
            self._restart_times.popleft()
        if len(self._restart_times) >= WATCH_MAX_RESTARTS:
            return False
        self._restart_times.append(now)
        return True

    def restart_xmrig(self, reason, threads=None, background=None):
        """Para o XMRig iniciado por este app e inicia de novo (por padrão, no mesmo modo de janela)."""
        if not self.xmrig_running():
            return False
        bg = self.proc_background if background is None else background
        self._restart = {"threads": threads, "background": bg, "reason": reason}
        self._stopping = True
        self.proc.terminate()
        return True

    def _on_crash(self, code, was_background):
        if not (self.wd_crash_var.get() and was_background):
            return  # no console, fechar a janela é o jeito normal de parar
        if schedule_active(self.settings.get("schedule"), datetime.datetime.now()) is False:
            return  # fora do horário agendado: não volta a minerar
        if not self._restart_allowed():
            self.notify(f"O XMRig caiu {WATCH_MAX_RESTARTS} vezes em 1 hora; a vigia parou de reiniciar. "
                        "Veja a aba Log.", "err")
            return
        self.notify(f"O XMRig fechou sozinho (código {code}); reiniciando em "
                    f"{CRASH_RESTART_DELAY_MS // 1000}s")

        def again():
            if not self.xmrig_running() and not self.api_online:
                self.run_xmrig(auto=True)
        self.root.after(CRASH_RESTART_DELAY_MS, again)

    def _check_zero_hashrate(self, hr, paused, uptime):
        if paused or hr or uptime < WATCH_MIN_UPTIME_S or self._restart:
            self._hr_zero_since = None
            return
        now = time.time()
        if self._hr_zero_since is None:
            self._hr_zero_since = now
            return
        minutes = int(self.wd_zero_min.get() or 5)
        if not self.wd_zero_var.get() or now - self._hr_zero_since < minutes * 60:
            return
        self._hr_zero_since = None
        if not self.xmrig_running():
            self.notify(f"Hashrate zerado há {minutes} min (XMRig aberto fora deste app: reinicie-o)")
        elif not self._restart_allowed():
            self.notify(f"Hashrate zerado há {minutes} min, mas o limite de reinícios por hora foi atingido", "err")
        else:
            self.notify(f"Hashrate zerado há {minutes} min; reiniciando o XMRig")
            self.restart_xmrig(f"hashrate zerado há {minutes} min", threads=getattr(self, "_cur_threads", None))

    def _pay_tick(self):
        """Em segundo plano: consulta o total pago na supportxmr para avisar de pagamentos."""
        wallet = self.wallet_addr.get().strip()
        if (self.wd_pay_var.get() and MONERO_ADDR_RE.match(wallet)
                and "supportxmr" in self.pool_url.get().lower()
                and time.time() - self._earn_last > PAY_CHECK_S / 2):  # a aba Ganhos já consultou há pouco
            url = f"{POOL_API}/miner/{urllib.parse.quote(wallet, safe='')}/stats"
            headers = {"Accept": "application/json", "User-Agent": HTTP_UA}
            self.run_bg(lambda: self._get_json(url, headers, timeout=15),
                        lambda status, st: status == "ok" and self._check_payment(st))
        self.root.after(PAY_CHECK_S * 1000, self._pay_tick)

    def _check_payment(self, st):
        if not isinstance(st, dict) or st.get("amtPaid") is None:
            return
        paid = int(st.get("amtPaid") or 0)
        last = self.settings.get("last_paid")
        self.settings["last_paid"] = paid
        if last is None or paid == last:
            if last is None:
                self.save_settings()  # primeira consulta: só registra o total atual
            return
        self.save_settings()
        if paid > last and self.wd_pay_var.get():
            self.notify(f"💰 Pagamento recebido: {fmt_xmr((paid - last) / ATOMIC)} XMR", "ok")

    # ------------------------------------------------------------------
    # Uso do PC: menos threads enquanto alguém usa o computador
    # ------------------------------------------------------------------
    def usage_wanted_threads(self):
        """(threads desejadas agora, segundos ocioso ou None)."""
        full = self.force_threads_var.get()
        if not self.usage_var.get():
            return full, None
        idle = idle_seconds()
        if idle is None:
            return full, None
        cur = getattr(self, "_cur_threads", None)
        reduced = self.usage_threads.get()
        if idle >= int(self.usage_idle.get() or 5) * 60:
            return full, idle
        if idle < USAGE_ACTIVE_IDLE_S or cur is None:
            return reduced, idle
        return cur, idle  # entre os dois limites: mantém como está

    def _on_usage_changed(self):
        self.save_settings()
        if self.usage_var.get() and idle_seconds() is None:
            self.usage_status.configure(
                text="⚠ Não deu para medir o uso do PC" + ("" if IS_WINDOWS else ": instale o xprintidle (X11)"),
                foreground=C["warn"])
        elif self.usage_var.get() and self.pause_active_var.get():
            self.usage_status.configure(
                text="⚠ A opção \"Pausar enquanto o mouse/teclado estiver em uso\" (aba Avançado) já pausa tudo "
                     "enquanto você usa o PC: desmarque-a para usar esta", foreground=C["warn"])
        self._usage_last_switch = 0.0
        self._usage_tick(reschedule=False)

    def _usage_tick(self, reschedule=True):
        try:
            self._usage_step()
        finally:
            if reschedule:
                self.root.after(USAGE_TICK_MS, self._usage_tick)

    def _usage_step(self):
        if not self.usage_var.get():
            self.usage_status.configure(text="Desligado", foreground=C["muted"])
            return
        want, idle = self.usage_wanted_threads()
        if idle is None:
            return  # o aviso já foi mostrado em _on_usage_changed
        cur = getattr(self, "_cur_threads", None)
        state = "em uso" if idle < USAGE_ACTIVE_IDLE_S else f"ocioso há {fmt_duration(idle)}"
        running = self.xmrig_running()
        label = lambda t: "todas as threads (auto)" if str(t) == "auto" else f"{t} threads"
        mining = f" · minerando com {label(cur)}" if running and cur else ""
        self.usage_status.configure(text=f"Agora: PC {state}{mining}", foreground=C["muted"])
        if not running or self._restart or str(want) == str(cur):
            return
        if time.time() - self._usage_last_switch < USAGE_MIN_SWITCH_S:
            return
        self._usage_last_switch = time.time()
        reason = ("PC em uso" if str(want) == self.usage_threads.get() else "PC ocioso") + f", {label(want)}"
        # Sempre em segundo plano: uma janela de console nova pularia na frente de quem está usando o PC
        self.restart_xmrig(reason, threads=want, background=True)

    # ------------------------------------------------------------------
    # Atualização do XMRig
    # ------------------------------------------------------------------
    def _read_installed_version(self, then=None):
        def done(status, v):
            self._xmrig_version = v if status == "ok" else None
            self._show_update_state()
            if then:
                then()
        self.run_bg(installed_xmrig_version, done)

    def _update_tick(self):
        up = self.settings.get("update_check") or {}
        if self.upd_auto_var.get() and time.time() - float(up.get("ts") or 0) >= UPDATE_CHECK_S:
            self.check_update()
        self.root.after(3600 * 1000, self._update_tick)

    def check_update(self, force=False):
        self.upd_check_btn.state(["disabled"])
        headers = {"Accept": "application/vnd.github+json", "User-Agent": HTTP_UA}

        def done(status, rel):
            self.upd_check_btn.state(["!disabled"])
            up = self.settings.get("update_check") or {}
            if status != "ok":
                if force:
                    self.set_status(f"Não foi possível consultar o GitHub: {getattr(rel, 'reason', rel)}", "err")
                return
            latest = parse_version(rel.get("tag_name"))
            if not latest:
                return
            self._latest_version = ".".join(map(str, latest))
            up.update(ts=time.time(), latest=self._latest_version)
            self.settings["update_check"] = up
            self.save_settings()
            self._show_update_state()
            cur = parse_version(self._xmrig_version)
            if cur and latest > cur:
                if up.get("notified") != self._latest_version:
                    up["notified"] = self._latest_version
                    self.save_settings()
                    self.notify(f"Nova versão do XMRig: {self._latest_version} (instalada: {self._xmrig_version}). "
                                "Atualize na aba Automação", "ok")
            elif force:
                self.set_status(f"O XMRig está atualizado ({self._xmrig_version or '?'})", "ok")
        self.run_bg(lambda: self._get_json(XMRIG_LATEST_API, headers, timeout=15), done)

    def _show_update_state(self):
        cur, latest = self._xmrig_version, self._latest_version
        if not cur:
            text, color = f"{EXE_NAME} não encontrado nesta pasta", C["warn"]
        elif not latest:
            text, color = f"Versão instalada: {cur}", C["fg"]
        elif parse_version(latest) > parse_version(cur):
            text, color = f"Versão instalada: {cur} · nova versão disponível: {latest}", C["warn"]
        else:
            text, color = f"Versão instalada: {cur} · é a mais recente", C["ok"]
        self.upd_label.configure(text=text, foreground=color)
        newer = bool(latest and (not cur or parse_version(latest) > parse_version(cur)))
        if newer:
            self.upd_btn.pack(side=tk.LEFT, padx=(14, 0), before=self.upd_check_btn)
        else:
            self.upd_btn.pack_forget()

    def update_xmrig(self):
        """Roda o instalador do projeto, que baixa o release oficial e confere o SHA256."""
        if self.api_online and not self.xmrig_running():
            messagebox.showinfo("Atualizar XMRig", "Há um XMRig rodando fora deste programa.\n"
                                                   "Pare-o antes de atualizar.")
            return
        latest = self._latest_version or "a mais recente"
        if IS_WINDOWS:
            installer = os.path.join(BASE_DIR, "Instalar XMRig.bat")
            if not os.path.exists(installer):
                messagebox.showerror("Atualizar XMRig", f"Instalador não encontrado:\n{installer}")
                return
            msg = (f"Vou abrir o instalador para baixar o XMRig {latest} do GitHub oficial. Ele só instala se "
                   "o SHA256 conferir.")
            if self.xmrig_running():
                msg += "\n\nO XMRig será parado antes. Depois, clique em Iniciar de novo."
            if not messagebox.askyesno("Atualizar XMRig", msg + "\n\nContinuar?"):
                return
            if self.xmrig_running():
                self._stopping = True
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            try:
                subprocess.Popen(["cmd", "/c", installer], cwd=BASE_DIR,
                                 creationflags=subprocess.CREATE_NEW_CONSOLE)
            except OSError as e:
                messagebox.showerror("Atualizar XMRig", str(e))
                return
            self.set_status("Instalador aberto: quando ele terminar, clique em Verificar agora", "info")
            return
        cmd = f'cd "{BASE_DIR}" && bash setup_linux.sh --no-hugepages'
        self.root.clipboard_clear()
        self.root.clipboard_append(cmd)
        messagebox.showinfo("Atualizar XMRig", "Pare o XMRig e rode no terminal (já copiado):\n\n" + cmd +
                            "\n\nDepois, clique em Verificar agora.")

    # ------------------------------------------------------------------
    # Ganhos: saldo, pagamentos e estimativas pela API pública da supportxmr
    # ------------------------------------------------------------------
    def setup_earnings_tab(self):
        f = self.earn_frame
        self._earn_last = 0.0
        self._earn_ctx = None
        self._rig_pool_hr = None
        self._earn_busy = False
        self._earn_queue = queue.Queue()

        top = ttk.Frame(f)
        top.pack(fill=tk.X, pady=(10, 0))
        self.earn_btn = ttk.Button(top, text="🔄  Atualizar", command=self.refresh_earnings)
        self.earn_btn.pack(side=tk.LEFT)
        self.earn_auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text=f"Atualizar a cada {EARN_REFRESH_S}s", variable=self.earn_auto).pack(
            side=tk.LEFT, padx=(14, 0))
        ttk.Button(top, text="Abrir painel da pool ↗", command=lambda: webbrowser.open(POOL_SITE)).pack(
            side=tk.LEFT, padx=(14, 0))
        self.earn_status = ttk.Label(top, text="", style="Muted.TLabel")
        self.earn_status.pack(side=tk.RIGHT)

        # Saldo e progresso lado a lado (compacto: sobra altura para as tabelas de baixo)
        hero = ttk.Frame(f)
        hero.pack(fill=tk.X, pady=(10, 0))
        left = ttk.Frame(hero)
        left.pack(side=tk.LEFT)
        ttk.Label(left, text="saldo pendente na pool", style="Muted.TLabel").pack(anchor=tk.W)
        amount = ttk.Frame(left)
        amount.pack(anchor=tk.W)
        self.earn_due = tk.Label(amount, text="-- XMR", font=font_mono(20, "bold"), bg=C["bg"], fg=C["accent"])
        self.earn_due.pack(side=tk.LEFT)
        self.earn_due_fiat = ttk.Label(amount, text="", style="Muted.TLabel")
        self.earn_due_fiat.pack(side=tk.LEFT, padx=(10, 0), pady=(8, 0))
        right = ttk.Frame(hero)
        right.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(32, 0))
        self.earn_progress = ttk.Progressbar(right, style="Earn.Horizontal.TProgressbar", maximum=100)
        self.earn_progress.pack(fill=tk.X, pady=(18, 2))
        self.earn_progress_lbl = ttk.Label(right, text="", style="Muted.TLabel")
        self.earn_progress_lbl.pack(anchor=tk.W)

        c = self.card(f, "Resumo")
        fields = [
            ("paid", "Total pago"), ("txns", "Pagamentos"), ("price", "Cotação XMR"),
            ("daily", "Estimativa/dia"), ("monthly", "Estimativa/mês"), ("eta", "Próximo pagamento"),
            ("pool_hr", "Hashrate na pool"), ("shares", "Shares válidas"), ("last", "Último share"),
        ]
        self.earn_labels = {}
        for i, (key, title) in enumerate(fields):
            r, col = divmod(i, 3)
            cell = ttk.Frame(c)
            cell.grid(row=r, column=col, sticky=tk.W, padx=(0, 24), pady=3)
            ttk.Label(cell, text=title, style="Muted.TLabel").pack(side=tk.LEFT)
            lbl = ttk.Label(cell, text="--", style="Value.TLabel")
            lbl.pack(side=tk.LEFT, padx=(8, 0))
            self.earn_labels[key] = lbl
        for col in range(3):
            c.columnconfigure(col, weight=1, uniform="earn")
        self.earn_note = self.wrap_label(c)
        self.earn_note.grid(row=3, column=0, columnspan=3, sticky=tk.EW, pady=(6, 0))

        # Energia: quanto a mineração deste PC custa na conta de luz e o que sobra
        c = self.card(f, "Energia elétrica (este PC)")
        en = self.settings.get("energy") or {}
        inp = ttk.Frame(c)
        inp.grid(row=0, column=0, columnspan=3, sticky=tk.W)
        ttk.Label(inp, text="Preço do kWh  R$").pack(side=tk.LEFT)
        self.kwh_price = ttk.Entry(inp, width=8, justify=tk.RIGHT)
        self.kwh_price.insert(0, fmt_input(en.get("kwh_price")))
        self.kwh_price.pack(side=tk.LEFT, padx=(6, 18))
        ttk.Label(inp, text="Consumo extra ao minerar").pack(side=tk.LEFT)
        self.mining_watts = ttk.Entry(inp, width=6, justify=tk.RIGHT)
        self.mining_watts.insert(0, fmt_input(en.get("watts")))
        self.mining_watts.pack(side=tk.LEFT, padx=(6, 4))
        ttk.Label(inp, text="W").pack(side=tk.LEFT)
        ttk.Label(inp, text="(minerando − parado; sem medidor de tomada, use o TDP do processador)",
                  style="Muted.TLabel").pack(side=tk.LEFT, padx=(12, 0))
        for e in (self.kwh_price, self.mining_watts):
            e.bind("<KeyRelease>", self._on_energy_changed)

        fields = [("cost_day", "Custo/dia"), ("net_day", "Lucro líquido/dia"), ("breakeven", "Empata com kWh até"),
                  ("cost_month", "Custo/mês"), ("net_month", "Lucro líquido/mês"), ("kwh_month", "Consumo/mês")]
        self.energy_labels = {}
        for i, (key, title) in enumerate(fields):
            r, col = divmod(i, 3)
            cell = ttk.Frame(c)
            cell.grid(row=r + 1, column=col, sticky=tk.W, padx=(0, 24), pady=(6 if r == 0 else 3, 3))
            ttk.Label(cell, text=title, style="Muted.TLabel").pack(side=tk.LEFT)
            lbl = ttk.Label(cell, text="--", style="Value.TLabel")
            lbl.pack(side=tk.LEFT, padx=(8, 0))
            self.energy_labels[key] = lbl
        for col in range(3):
            c.columnconfigure(col, weight=1, uniform="energy")
        self.energy_note = self.wrap_label(c)
        self.energy_note.grid(row=3, column=0, columnspan=3, sticky=tk.EW, pady=(4, 0))
        self.root.after(0, self.update_energy)

        bottom = ttk.Frame(f)
        bottom.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        bottom.columnconfigure(0, weight=1)
        bottom.columnconfigure(1, weight=1)
        bottom.rowconfigure(0, weight=1)

        wcard = ttk.LabelFrame(bottom, text="  Computadores (Rig ID)  ", padding=8)
        wcard.grid(row=0, column=0, sticky=tk.NSEW, padx=(0, 8))
        self.earn_workers = ttk.Treeview(wcard, columns=("rig", "hr", "last"), show="headings", height=5)
        for col, title, w in [("rig", "Rig ID", 140), ("hr", "Hashrate (pool)", 110), ("last", "Último share", 100)]:
            self.earn_workers.heading(col, text=title)
            self.earn_workers.column(col, width=w, minwidth=60, anchor=tk.CENTER)
        self.earn_workers.pack(fill=tk.BOTH, expand=True)

        pcard = ttk.LabelFrame(bottom, text="  Pagamentos recentes  ", padding=8)
        pcard.grid(row=0, column=1, sticky=tk.NSEW)
        self.earn_payments = ttk.Treeview(pcard, columns=("date", "amount", "tx"), show="headings", height=5)
        for col, title, w in [("date", "Data", 120), ("amount", "Valor (XMR)", 110), ("tx", "Transação", 120)]:
            self.earn_payments.heading(col, text=title)
            self.earn_payments.column(col, width=w, minwidth=60, anchor=tk.CENTER)
        self.earn_payments.pack(fill=tk.BOTH, expand=True)

        ttk.Label(f, text="Consulta a API pública da supportxmr com o endereço da sua carteira e a cotação "
                          "no CoinGecko. Nenhum outro dado é enviado.", style="Muted.TLabel").pack(anchor=tk.W, pady=(8, 0))
        self._earn_auto_tick()

    def energy_inputs(self):
        """(preço do kWh, watts deste PC) digitados; None no que estiver vazio ou inválido."""
        return parse_num(self.kwh_price.get()), parse_num(self.mining_watts.get())

    def _on_energy_changed(self, _event=None):
        price, watts = self.energy_inputs()
        self.settings["energy"] = {"kwh_price": price, "watts": watts}
        self.save_settings()
        self.update_energy()
        if self._cl_results:
            self.update_cluster(self._cl_results)

    def update_energy(self):
        L = self.energy_labels
        price, watts = self.energy_inputs()
        cost = energy_cost_day(watts, price)
        L["cost_day"].configure(text=fmt_money(cost))
        L["cost_month"].configure(text=fmt_money(cost * 30 if cost is not None else None))
        L["kwh_month"].configure(text=f"{watts * 24 * 30 / 1000:.0f} kWh".replace(".", ",") if watts is not None else "--")

        ctx = self._earn_ctx
        brl = ctx.get("brl") if ctx else None
        hr, src = (self.local_hr, "média do XMRig") if self.local_hr else (self._rig_pool_hr, "hashrate na pool")
        daily = estimate_daily_xmr(hr, ctx["net"], ctx["fee"]) if ctx else None
        revenue = daily * brl if daily and brl else None

        for key in ("net_day", "net_month", "breakeven"):
            L[key].configure(text="--", foreground=C["fg"])
        if price is None or watts is None:
            self.energy_note.configure(text="Informe o preço do kWh (está na conta de luz, com impostos) e o "
                                            "consumo extra para ver o lucro real.")
            return
        if revenue is None:
            why = ("abra esta aba com internet para buscar a cotação e a rede" if not ctx else
                   "sem hashrate deste PC: inicie o XMRig ou aguarde a pool registrar shares deste Rig ID")
            self.energy_note.configure(text=f"Lucro líquido indisponível: {why}.")
            return
        net = revenue - cost
        color = C["ok"] if net >= 0 else C["err"]
        L["net_day"].configure(text=fmt_money(net), foreground=color)
        L["net_month"].configure(text=fmt_money(net * 30), foreground=color)
        kwh_day = watts * 24 / 1000
        if kwh_day:
            L["breakeven"].configure(text=fmt_money(revenue / kwh_day))
        if net >= 0:
            verdict = "✔ A mineração paga a energia."
        else:
            times = f"{cost / revenue:.1f}".replace(".", ",")
            verdict = f"⚠ Prejuízo: a energia custa {times}× o que este PC minera."
        self.energy_note.configure(
            text=f"{verdict} Receita ~{fmt_money(revenue)}/dia com {fmt_hashrate(hr)} ({src}).")

    def _earn_auto_tick(self):
        if (self.earn_auto.get() and self.notebook.select() == str(self.earn_frame)
                and time.time() - self._earn_last >= EARN_REFRESH_S):
            self.refresh_earnings()
        self.root.after(5000, self._earn_auto_tick)

    def refresh_earnings(self):
        if self._earn_busy:
            return
        wallet = self.wallet_addr.get().strip()
        pool = self.pool_url.get().strip().lower()
        if "supportxmr" not in pool:
            self.earn_status.configure(text="⚠ A aba Ganhos funciona só com a pool supportxmr", foreground=C["warn"])
            return
        if not MONERO_ADDR_RE.match(wallet):
            self.earn_status.configure(text="⚠ Informe um endereço Monero válido na aba Pool", foreground=C["warn"])
            return
        self._earn_busy = True
        self._earn_last = time.time()
        self.earn_btn.state(["disabled"])
        self.earn_status.configure(text="⏳ Consultando a pool…", foreground=C["muted"])
        threading.Thread(target=self._earn_fetch, args=(wallet,), daemon=True).start()
        self.root.after(200, self._earn_drain)

    def _earn_fetch(self, wallet):
        # Thread separada: só faz HTTP e coloca o resultado na fila
        headers = {"Accept": "application/json", "User-Agent": HTTP_UA}
        w = urllib.parse.quote(wallet, safe="")
        out = {}
        try:
            out["stats"] = self._get_json(f"{POOL_API}/miner/{w}/stats", headers, timeout=15)
            optional = {
                "user": f"{POOL_API}/user/{w}",
                "payments": f"{POOL_API}/miner/{w}/payments?page=0&limit=10",
                "workers": f"{POOL_API}/miner/{w}/stats/allWorkers",
                "network": f"{POOL_API}/network/stats",
                "config": f"{POOL_API}/config",
                "price": PRICE_API,
            }
            for key, url in optional.items():
                try:
                    out[key] = self._get_json(url, headers, timeout=15)
                except Exception:
                    out[key] = None
            self._earn_queue.put(("ok", out))
        except Exception as e:
            self._earn_queue.put(("err", e))

    def _earn_drain(self):
        try:
            status, data = self._earn_queue.get_nowait()
        except queue.Empty:
            self.root.after(200, self._earn_drain)
            return
        self._earn_busy = False
        self.earn_btn.state(["!disabled"])
        if status == "ok":
            try:
                self.update_earnings(data)
                self.earn_status.configure(text=f"● Atualizado às {time.strftime('%H:%M:%S')}", foreground=C["ok"])
            except Exception as e:  # resposta inesperada da API
                self.earn_status.configure(text=f"❌ Resposta inesperada da pool: {e}", foreground=C["err"])
        else:
            msg = str(getattr(data, "reason", data))
            self.earn_status.configure(text=f"❌ Não foi possível consultar a pool: {msg}", foreground=C["err"])

    def update_earnings(self, d):
        st = d["stats"] or {}
        due = (st.get("amtDue") or 0) / ATOMIC
        paid = (st.get("amtPaid") or 0) / ATOMIC
        user = (d.get("user") or {}).get("msg") or {}
        cfg = d.get("config") or {}
        threshold = (user.get("payout_threshold") or cfg.get("min_wallet_payout") or 0) / ATOMIC
        price = (d.get("price") or {}).get("monero") or {}
        brl = price.get("brl")
        fiat = (lambda x: fmt_money(x * brl)) if brl else (lambda x: None)

        self.earn_due.configure(text=f"{fmt_xmr(due)} XMR")
        self.earn_due_fiat.configure(text=f"≈ {fiat(due)}" if brl else "")
        if threshold:
            pct = min(100.0, due / threshold * 100)
            self.earn_progress["value"] = pct
            pct_txt = f"{pct:.2f}%" if pct >= 0.01 else f"{pct:.6f}%".rstrip("0")
            self.earn_progress_lbl.configure(
                text=f"{pct_txt} do pagamento mínimo de {fmt_xmr(threshold)} XMR (ajustável no painel da pool)")
        L = self.earn_labels
        L["paid"].configure(text=f"{fmt_xmr(paid)} XMR")
        self._check_payment(st)
        L["txns"].configure(text=str(st.get("txnCount", 0)))
        L["price"].configure(text=fmt_money(brl) if brl else "--")
        L["pool_hr"].configure(text=fmt_hashrate(st.get("hash")))
        valid, invalid = st.get("validShares", 0), st.get("invalidShares", 0)
        L["shares"].configure(text=f"{valid}" + (f" ({invalid} inválidas)" if invalid else ""))
        L["last"].configure(text=fmt_ago(st.get("lastHash")))

        # Estimativa: fração do hashrate da rede x recompensa x 720 blocos/dia, menos a taxa da pool.
        # Usa a média local do XMRig (mais estável); sem ela, o hashrate que a pool enxerga.
        net = d.get("network") or {}
        hr, src = (self.local_hr, "média do XMRig neste PC") if self.local_hr else (st.get("hash"), "hashrate visto pela pool")
        fee = float(cfg.get("pplns_fee") or 0.6) / 100
        self._earn_ctx = {"net": net, "fee": fee, "brl": brl}  # usado na estimativa da aba Cluster
        daily = estimate_daily_xmr(hr, net, fee)
        if daily:
            L["daily"].configure(text=f"{fmt_xmr(round(daily, 8))} XMR" + (f" ({fiat(daily)})" if brl else ""))
            L["monthly"].configure(text=f"{fmt_xmr(round(daily * 30, 8))} XMR" + (f" ({fiat(daily * 30)})" if brl else ""))
            L["eta"].configure(text=fmt_days(max(0.0, threshold - due) / daily) if threshold else "--")
            hint = "" if self.local_hr else (
                " ⚠ O hashrate visto pela pool é impreciso: com o XMRig rodando, a estimativa usa a média real dele.")
            self.earn_note.configure(text=(
                f"Estimativa com {fmt_hashrate(hr)} ({src}). Na PPLNS o ganho real varia com a sorte da pool "
                "e a cotação; a conta de luz está no card Energia." + hint))
        else:
            for k in ("daily", "monthly", "eta"):
                L[k].configure(text="--")
            self.earn_note.configure(text="Sem hashrate para estimar: inicie o XMRig ou aguarde a pool registrar shares.")

        # Hashrate deste PC visto pela pool (pelo nome enviado na senha): reserva para o card Energia
        rig = pool_password(self.pool_url.get(), self.pool_pass.get(), self.rig_id.get()).partition(":")[0]
        wk = (d.get("workers") or {}).get(rig) if rig else None
        self._rig_pool_hr = wk.get("hash") if isinstance(wk, dict) else None
        self.update_energy()

        self.earn_workers.delete(*self.earn_workers.get_children())
        workers = d.get("workers") or {}
        for name, wk in sorted(workers.items()):
            if name == "global" or not isinstance(wk, dict):
                continue
            self.earn_workers.insert("", tk.END, values=(name, fmt_hashrate(wk.get("hash")), fmt_ago(wk.get("lts"))))
        if not self.earn_workers.get_children():
            # A pool só lista computadores que enviaram shares nos últimos minutos
            self.earn_workers.insert("", tk.END, values=("nenhum ativo agora", "", ""))

        self.earn_payments.delete(*self.earn_payments.get_children())
        payments = d.get("payments") if isinstance(d.get("payments"), list) else []
        for p in payments[:10]:
            ts = p.get("ts") or 0
            ts = ts / 1000 if ts > 1e12 else ts
            when = time.strftime("%d/%m/%Y %H:%M", time.localtime(ts)) if ts else "--"
            tx = str(p.get("txnHash") or p.get("hash") or "")
            self.earn_payments.insert("", tk.END, values=(when, fmt_xmr((p.get("amount") or 0) / ATOMIC),
                                                          (tx[:10] + "…") if len(tx) > 10 else tx or "--"))
        if not payments:
            self.earn_payments.insert("", tk.END, values=("nenhum ainda", "", ""))

    # ------------------------------------------------------------------
    # Cluster: vários PCs minerando para a mesma carteira, vistos de um só lugar
    # ------------------------------------------------------------------
    def setup_cluster_tab(self):
        f = self.cluster_frame
        cl = self.settings.get("cluster") or {}
        self.cluster_nodes = [dict(n) for n in cl.get("nodes", []) if isinstance(n, dict) and n.get("host")]
        self._cl_busy = False
        self._cl_last = 0.0
        self._cl_targets = {}
        self._cl_results = {}

        # --- Este PC: deixar a API acessível para os outros ---
        c = self.card(f, "Este PC")
        self.expose_var = tk.StringVar(value=EXPOSE_LABELS.get(cl.get("expose"), EXPOSE_LABELS["local"]))
        combo = ttk.Combobox(c, textvariable=self.expose_var, values=list(EXPOSE_LABELS.values()),
                             width=24, state="readonly")
        combo.bind("<<ComboboxSelected>>", self._on_expose_changed)
        self.row(c, 0, "Quem pode ver este PC", combo, "monitoramento somente leitura, protegido pelo token")
        self.remote_ctrl_var = tk.BooleanVar(value=False)
        self.remote_ctrl_chk = ttk.Checkbutton(
            c, text="Permitir que outro PC pause e retome a mineração daqui (quem tem o token "
                    "também pode alterar o config pela API)", variable=self.remote_ctrl_var)
        self.remote_ctrl_chk.grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=2)

        bar = ttk.Frame(c)
        bar.grid(row=2, column=0, columnspan=3, sticky=tk.W, pady=(8, 0))
        ttk.Button(bar, text="🔑  Gerar token", command=self.generate_token).pack(side=tk.LEFT)
        self.fw_btn = ttk.Button(bar, text="🛡  Liberar no firewall", command=self.apply_firewall)
        self.fw_btn.pack(side=tk.LEFT, padx=6)
        self.fw_status = ttk.Label(bar, text="", style="Muted.TLabel")
        self.fw_status.pack(side=tk.LEFT, padx=(8, 0))

        ts = ttk.Frame(c)
        ts.grid(row=3, column=0, columnspan=3, sticky=tk.W, pady=(8, 0))
        self.ts_label = ttk.Label(ts, text="Tailscale: verificando…", style="Muted.TLabel")
        self.ts_label.pack(side=tk.LEFT)
        self.ts_link = ttk.Button(ts, text="Baixar Tailscale ↗", command=lambda: webbrowser.open(TAILSCALE_DOWNLOAD))
        ttk.Label(c, text="Depois de mudar: clique em Salvar e reinicie o XMRig. Use a mesma porta e o mesmo "
                          "token em todos os PCs (copiar a pasta já leva os dois).",
                  style="Muted.TLabel", wraplength=880, justify=tk.LEFT).grid(
            row=4, column=0, columnspan=3, sticky=tk.W, pady=(6, 0))

        # --- Computadores do cluster ---
        top = ttk.Frame(f)
        top.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(top, text="🔄  Atualizar", command=self.refresh_cluster).pack(side=tk.LEFT)
        self.ts_scan_btn = ttk.Button(top, text="🔍  Procurar no Tailscale", command=self.discover_tailscale)
        self.ts_scan_btn.pack(side=tk.LEFT, padx=6)
        ttk.Button(top, text="➕  Adicionar…", command=self.node_dialog).pack(side=tk.LEFT)
        ttk.Button(top, text="Remover", command=self.remove_node).pack(side=tk.LEFT, padx=6)
        self.cl_pause_btn = ttk.Button(top, text="⏸  Pausar", command=lambda: self.remote_control("pause"))
        self.cl_pause_btn.pack(side=tk.LEFT, padx=(18, 0))
        self.cl_resume_btn = ttk.Button(top, text="▶  Retomar", command=lambda: self.remote_control("resume"))
        self.cl_resume_btn.pack(side=tk.LEFT, padx=6)
        self.cl_status = ttk.Label(top, text="", style="Muted.TLabel")
        self.cl_status.pack(side=tk.RIGHT)

        hero = ttk.Frame(f)
        hero.pack(fill=tk.X, pady=(8, 0))
        self.cl_total = tk.Label(hero, text="-- H/s", font=font_mono(24, "bold"), bg=C["bg"], fg=C["accent"])
        self.cl_total.pack()
        self.cl_total_lbl = ttk.Label(hero, text="hashrate total do cluster", style="Muted.TLabel")
        self.cl_total_lbl.pack()
        self.cl_energy_lbl = ttk.Label(hero, text="", style="Value.TLabel")
        self.cl_energy_lbl.pack()

        card = ttk.LabelFrame(f, text="  Computadores  ", padding=8)
        card.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        cols = [("name", "Nome", 130), ("host", "Endereço", 130), ("status", "Status", 240),
                ("hr", "Hashrate 10s", 100), ("hr15", "Média 15m", 100), ("shares", "Shares", 110),
                ("uptime", "Rodando há", 110)]
        self.cl_tree = ttk.Treeview(card, columns=[k for k, _, _ in cols], show="headings", height=6)
        for key, title, w in cols:
            self.cl_tree.heading(key, text=title)
            self.cl_tree.column(key, width=w, minwidth=60, anchor=tk.W if key in ("name", "status") else tk.CENTER)
        self.cl_tree.tag_configure("ok", foreground=C["fg"])
        self.cl_tree.tag_configure("paused", foreground=C["warn"])
        self.cl_tree.tag_configure("off", foreground=C["muted"])
        self.cl_tree.tag_configure("err", foreground=C["err"])
        sb = ttk.Scrollbar(card, orient=tk.VERTICAL, command=self.cl_tree.yview)
        self.cl_tree.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.cl_tree.pack(fill=tk.BOTH, expand=True)
        self.cl_tree.bind("<Double-1>", lambda e: self.edit_selected_node())

        self.cl_auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text=f"Atualizar a cada {CLUSTER_REFRESH_S}s enquanto esta aba estiver aberta. "
                                "Duplo clique num PC para editar.",
                        variable=self.cl_auto).pack(anchor=tk.W, pady=(6, 0))

        self._update_expose_ui()
        self._cluster_auto_tick()
        self.root.after(800, self.check_tailscale)
        if IS_WINDOWS:
            self.root.after(1200, self.check_firewall)

    # Tarefas em segundo plano: a thread trabalha e o resultado volta para a thread do Tk pela fila
    def run_bg(self, work, done):
        def target():
            try:
                result = ("ok", work())
            except Exception as e:
                result = ("err", e)
            self._jobs.put((done, result))
        threading.Thread(target=target, daemon=True).start()

    def _jobs_poll(self):
        try:
            while True:
                done, (status, value) = self._jobs.get_nowait()
                try:
                    done(status, value)
                except Exception:
                    traceback.print_exc()
        except queue.Empty:
            pass
        self.root.after(150, self._jobs_poll)

    # --- Este PC ---
    def expose_mode(self):
        label = self.expose_var.get() if hasattr(self, "expose_var") else ""
        return next((k for k, v in EXPOSE_LABELS.items() if v == label), "local")

    def set_expose(self, mode):
        self.expose_var.set(EXPOSE_LABELS.get(mode, EXPOSE_LABELS["local"]))
        self._update_expose_ui()

    def _update_expose_ui(self):
        local = self.expose_mode() == "local"
        self.remote_ctrl_chk.state(["disabled"] if local else ["!disabled"])
        self.fw_btn.configure(text="🛡  Remover regra do firewall" if local else "🛡  Liberar no firewall")
        # Windows: no modo local só faz sentido remover se a regra existe
        nothing_to_remove = local and IS_WINDOWS and not getattr(self, "_fw_exists", False)
        self.fw_btn.state(["disabled"] if nothing_to_remove else ["!disabled"])

    def _on_expose_changed(self, _event=None):
        mode = self.expose_mode()
        self._update_expose_ui()
        self.save_settings()
        if mode != "local" and not self.api_token.get().strip():
            self.generate_token(quiet=True)
        if mode != "local" and not self.api_enabled_var.get():
            self.api_enabled_var.set(True)
        if mode == "local":
            self.set_status("API só para este PC. Salve e reinicie o XMRig para aplicar", "warn")
        else:
            self.set_status(f"Acesso pela {'Tailscale' if mode == 'tailscale' else 'rede local'}: "
                            "clique em Salvar, reinicie o XMRig e libere no firewall", "warn")

    def generate_token(self, quiet=False):
        if self.api_token.get().strip() and not messagebox.askyesno(
                "Gerar token", "Já existe um token. Trocar por um novo?\n\n"
                               "Os outros PCs vão precisar do token novo para ver este."):
            return
        self.set_entry(self.api_token, secrets.token_urlsafe(18))
        msg = "Token gerado (aba Rede). Clique em Salvar e use o mesmo token nos outros PCs"
        self.set_status(msg, "warn" if quiet else "ok")

    def check_firewall(self):
        def done(status, exists):
            self._fw_exists = status == "ok" and bool(exists)
            self._update_expose_ui()
            if status != "ok":
                self.fw_status.configure(text="")
            elif exists:
                self.fw_status.configure(text="✔ regra do firewall criada", foreground=C["ok"])
            else:
                need = self.expose_mode() != "local"
                self.fw_status.configure(text="⚠ sem regra no firewall" if need else "",
                                         foreground=C["warn"])
        self.run_bg(firewall_rule_exists_windows, done)

    def apply_firewall(self):
        mode = self.expose_mode()
        try:
            port = self._int(self.api_port.get(), "Porta da API", 1, 65535)
        except ValueError as e:
            messagebox.showerror("Firewall", str(e))
            return
        if IS_WINDOWS:
            if mode == "local":
                what = "remover a regra de entrada do XMRig Control"
            else:
                origem = f"do Tailscale ({TAILSCALE_CIDR})" if mode == "tailscale" else "da sub-rede local"
                what = (f"liberar a porta TCP {port} só para o {EXE_NAME} e só para conexões {origem}")
            if not messagebox.askyesno("Firewall do Windows",
                                       f"Vou {what}.\n\nO Windows vai pedir permissão de administrador. Continuar?"):
                return
            if not firewall_apply_windows(mode, port, DEFAULT_EXE):
                self.set_status("Firewall: permissão de administrador recusada", "err")
                return
            self.fw_status.configure(text="⏳ aplicando…", foreground=C["muted"])
            self.root.after(3000, self.check_firewall)
            return

        if not shutil.which("ufw"):
            messagebox.showinfo("Firewall", "O ufw não está instalado, então não há regra a criar.\n"
                                            f"Se usa outro firewall, libere a porta TCP {port} para "
                                            + ("a interface tailscale0." if mode == "tailscale" else "a rede local."))
            return
        script = firewall_script_linux(mode, port)
        if not shutil.which("pkexec"):
            cmd = f"sudo sh -c {shlex.quote(script)}"
            self.root.clipboard_clear()
            self.root.clipboard_append(cmd)
            messagebox.showinfo("Firewall", "Rode este comando no terminal (já copiado):\n\n" + cmd)
            return

        def done(status, r):
            if status == "ok" and r.returncode == 0:
                self.fw_status.configure(text="✔ regras do ufw aplicadas", foreground=C["ok"])
            else:
                err = r if status != "ok" else (r.stderr.strip() or f"código {r.returncode}")
                self.fw_status.configure(text=f"❌ ufw: {err}", foreground=C["err"])
        self.fw_status.configure(text="⏳ aplicando…", foreground=C["muted"])
        self.run_bg(lambda: run_quiet(["pkexec", "sh", "-c", script], timeout=180), done)

    def check_tailscale(self):
        def done(status, value):
            if status == "ok":
                me, peers = value
                online = sum(1 for p in peers if p["online"])
                self.ts_label.configure(
                    text=f"Tailscale: ✔ conectado como {me['name']} ({me['ip']}) · {online} outro(s) PC(s) online",
                    foreground=C["ok"])
                self.ts_link.pack_forget()
                self.ts_scan_btn.state(["!disabled"])
            else:
                self.ts_label.configure(text=f"Tailscale: {value}", foreground=C["warn"])
                if "instalado" in str(value):
                    self.ts_link.pack(side=tk.LEFT, padx=(10, 0))
                    self.ts_scan_btn.state(["disabled"])
        self.run_bg(tailscale_status, done)

    # --- Lista de PCs ---
    def _local_api(self):
        try:
            port = self._int(self.api_port.get(), "Porta da API", 1, 65535)
        except ValueError:
            port = DEFAULT_API_PORT
        return port, self.api_token.get().strip()

    def cluster_targets(self):
        port, token = self._local_api()
        my_watts = self.energy_inputs()[1]
        out = [{"key": "local", "name": "Este PC", "host": "127.0.0.1", "port": port, "token": token,
                "watts": my_watts}]
        if not self.api_enabled_var.get():
            out[0]["disabled"] = True
        for n in self.cluster_nodes:
            p = int(n.get("port") or port)
            out.append({"key": f"{n['host']}:{p}", "name": n.get("name") or n["host"], "host": n["host"],
                        "port": p, "token": n.get("token") or token,
                        "watts": parse_num(n["watts"]) if n.get("watts") not in (None, "") else my_watts})
        return out

    def _selected_target(self):
        sel = self.cl_tree.selection()
        return self._cl_targets.get(sel[0]) if sel else None

    def _cluster_auto_tick(self):
        if (self.cl_auto.get() and self.notebook.select() == str(self.cluster_frame)
                and time.time() - self._cl_last >= CLUSTER_REFRESH_S):
            self.refresh_cluster()
        self.root.after(1000, self._cluster_auto_tick)

    def refresh_cluster(self):
        if self._cl_busy:
            return
        targets = self.cluster_targets()
        self._cl_targets = {t["key"]: t for t in targets}
        # Linhas: remove as que saíram da lista e cria as novas (mantém a seleção)
        for iid in self.cl_tree.get_children():
            if iid not in self._cl_targets:
                self.cl_tree.delete(iid)
        for i, t in enumerate(targets):
            if not self.cl_tree.exists(t["key"]):
                self.cl_tree.insert("", i, iid=t["key"], values=(t["name"], "", "⏳ consultando…", "", "", "", ""),
                                    tags=("off",))
            self.cl_tree.move(t["key"], "", i)
        self._cl_busy = True
        self._cl_last = time.time()

        def one(t):
            if t.get("disabled"):
                return t["key"], ("err", "API desativada (aba Rede)")
            try:
                return t["key"], ("ok", api_request(t["host"], t["port"], "/2/summary", t["token"]))
            except Exception as e:
                return t["key"], ("err", api_error_text(e))

        def work():
            with ThreadPoolExecutor(max_workers=min(16, len(targets))) as ex:
                return dict(ex.map(one, targets))

        def done(status, res):
            self._cl_busy = False
            if status == "ok":
                self._cl_results = res
                self.update_cluster(res)
        self.run_bg(work, done)

    def update_cluster(self, res):
        total = total15 = 0.0
        online = mining = 0
        watts, watts_known = 0.0, True
        for key, t in self._cl_targets.items():
            if not self.cl_tree.exists(key):
                continue
            host = "este PC" if key == "local" else (t["host"] if t["port"] == self._local_api()[0]
                                                     else f"{t['host']}:{t['port']}")
            status, data = res.get(key, ("err", "sem resposta"))
            if status != "ok":
                tag = "off" if "parado" in data or "desativada" in data else "err"
                self.cl_tree.item(key, values=(t["name"], host, f"● {data}", "--", "--", "--", "--"), tags=(tag,))
                continue
            hr = ((data.get("hashrate") or {}).get("total") or []) + [None, None, None]
            results = data.get("results") or {}
            good, tot = results.get("shares_good", 0), results.get("shares_total", 0)
            shares = f"{good}/{tot}" + (f" ({tot - good} rej.)" if tot > good else "")
            paused = bool(data.get("paused"))
            name = t["name"] if key != "local" else f"Este PC ({data.get('worker_id') or '?'})"
            state = "⏸ pausado" if paused else f"● minerando · v{data.get('version', '?')}"
            self.cl_tree.item(key, tags=("paused" if paused else "ok",), values=(
                name, host, state, fmt_hashrate(hr[0]), fmt_hashrate(hr[2] or hr[1]), shares,
                fmt_duration(data.get("uptime"))))
            online += 1
            if not paused:
                total += hr[0] or 0.0
                total15 += hr[2] or hr[1] or hr[0] or 0.0
                mining += 1
                if t.get("watts") is None:
                    watts_known = False
                else:
                    watts += t["watts"]

        n = len(self._cl_targets)
        self.cl_total.configure(text=fmt_hashrate(total) if online else "-- H/s")
        label = f"hashrate total do cluster · {online} de {n} PC(s) respondendo"
        ctx = self._earn_ctx
        daily = estimate_daily_xmr(total15, ctx["net"], ctx["fee"]) if ctx else None
        if daily:
            brl = ctx.get("brl")
            label += f" · estimativa ~{fmt_xmr(round(daily, 8))} XMR/dia" + (
                f" ({fmt_money(daily * brl)}/dia, {fmt_money(daily * brl * 30)}/mês)" if brl else "")
        elif total15:
            label += " · abra a aba Ganhos uma vez para ver a estimativa"
        self.cl_total_lbl.configure(text=label)

        # Energia: soma o consumo extra dos PCs que estão minerando agora
        price = self.energy_inputs()[0]
        brl = ctx.get("brl") if ctx else None
        if not mining:
            self.cl_energy_lbl.configure(text="", foreground=C["fg"])
        elif price is None or not watts_known:
            self.cl_energy_lbl.configure(
                text="Informe o preço do kWh e os watts (aba Ganhos e, por PC, em Editar) para ver o lucro líquido",
                foreground=C["muted"])
        else:
            cost = energy_cost_day(watts, price)
            text = f"Energia: {watts:.0f} W · {fmt_money(cost)}/dia"
            color = C["fg"]
            if daily and brl:
                net = daily * brl - cost
                text += f" · lucro líquido {fmt_money(net)}/dia ({fmt_money(net * 30)}/mês)"
                color = C["ok"] if net >= 0 else C["err"]
            self.cl_energy_lbl.configure(text=text, foreground=color)
        self.cl_status.configure(text=f"● Atualizado às {time.strftime('%H:%M:%S')}", foreground=C["ok"])

    def discover_tailscale(self):
        port, token = self._local_api()
        self.ts_scan_btn.state(["disabled"])
        self.cl_status.configure(text="⏳ Procurando PCs com XMRig no Tailscale…", foreground=C["muted"])

        def probe(p):
            try:
                api_request(p["ip"], port, "/2/summary", token, timeout=3)
                return p, "ok"
            except urllib.error.HTTPError as e:
                return p, api_error_text(e)  # respondeu: tem XMRig ali, só o token não bate
            except Exception:
                return p, None

        def work():
            _me, peers = tailscale_status()
            online = [p for p in peers if p["online"]]
            if not online:
                return 0, []
            with ThreadPoolExecutor(max_workers=min(16, len(online))) as ex:
                return len(online), [(p, s) for p, s in ex.map(probe, online) if s]

        def done(status, value):
            self.ts_scan_btn.state(["!disabled"])
            if status != "ok":
                self.cl_status.configure(text=f"❌ {value}", foreground=C["err"])
                return
            n_online, found = value
            known = {n["host"] for n in self.cluster_nodes}
            added = []
            for p, s in found:
                if p["ip"] not in known:
                    self.cluster_nodes.append({"name": p["name"], "host": p["ip"], "port": port, "token": ""})
                    added.append(p["name"] + ("" if s == "ok" else f" ({s})"))
            if added:
                self.save_settings()
            self.cl_status.configure(
                text=f"✔ {len(found)} com XMRig entre {n_online} PC(s) online · {len(added)} novo(s)",
                foreground=C["ok"])
            self._cl_busy = False
            self.refresh_cluster()
            if not found:
                messagebox.showinfo(
                    "Procurar no Tailscale",
                    f"Nenhum XMRig respondeu na porta {port} dos {n_online} PC(s) online no Tailscale.\n\n"
                    "Em cada um dos outros PCs, no XMRig Control:\n"
                    "1. Aba Cluster → \"Quem pode ver este PC\" = Tailscale\n"
                    "2. Use a mesma porta e o mesmo token deste PC (aba Rede)\n"
                    "3. Salvar, reiniciar o XMRig e clicar em \"Liberar no firewall\"")
        self.run_bg(work, done)

    def node_dialog(self, node=None):
        port, _ = self._local_api()
        dlg = tk.Toplevel(self.root)
        dlg.title("Editar computador" if node else "Adicionar computador")
        dlg.configure(bg=C["bg"])
        dlg.transient(self.root)
        dlg.resizable(False, False)
        body = ttk.Frame(dlg, padding=16)
        body.pack(fill=tk.BOTH, expand=True)
        fields = {}
        spec = [("name", "Nome", node.get("name", "") if node else "", ""),
                ("host", "Endereço", node.get("host", "") if node else "", "IP ou nome do Tailscale (100.x.y.z)"),
                ("port", "Porta", node.get("port", port) if node else port, ""),
                ("token", "Token", node.get("token", "") if node else "", "vazio = o mesmo deste PC"),
                ("watts", "Consumo extra (W)", node.get("watts", "") if node else "",
                 "vazio = o mesmo deste PC (aba Ganhos)")]
        for r, (key, label, value, hint) in enumerate(spec):
            ttk.Label(body, text=label).grid(row=r, column=0, sticky=tk.W, pady=4, padx=(0, 12))
            e = ttk.Entry(body, width=30, show="•" if key == "token" else "")
            e.insert(0, fmt_input(value))
            e.grid(row=r, column=1, sticky=tk.W, pady=4)
            if hint:
                ttk.Label(body, text=hint, style="Muted.TLabel").grid(row=r, column=2, sticky=tk.W, padx=(10, 0))
            fields[key] = e

        def ok():
            host = fields["host"].get().strip()
            if not host:
                messagebox.showerror("Computador", "Informe o endereço.", parent=dlg)
                return
            try:
                p = self._int(fields["port"].get(), "Porta", 1, 65535)
            except ValueError as e:
                messagebox.showerror("Computador", str(e), parent=dlg)
                return
            w_text = fields["watts"].get().strip()
            w = parse_num(w_text)
            if w_text and w is None:
                messagebox.showerror("Computador", "Consumo extra: informe um número de watts.", parent=dlg)
                return
            new = {"name": fields["name"].get().strip() or host, "host": host, "port": p, "watts": w,
                   "token": fields["token"].get().strip()}
            if any(n is not node and n["host"] == host and int(n.get("port") or port) == p
                   for n in self.cluster_nodes):
                messagebox.showerror("Computador", "Esse computador já está na lista.", parent=dlg)
                return
            if node:
                node.clear()
                node.update(new)
            else:
                self.cluster_nodes.append(new)
            self.save_settings()
            dlg.destroy()
            self._cl_busy = False
            self.refresh_cluster()

        btns = ttk.Frame(body)
        btns.grid(row=len(spec), column=0, columnspan=3, sticky=tk.E, pady=(12, 0))
        ttk.Button(btns, text="Cancelar", command=dlg.destroy).pack(side=tk.RIGHT)
        ttk.Button(btns, text="Salvar", style="Accent.TButton", command=ok).pack(side=tk.RIGHT, padx=6)
        dlg.bind("<Return>", lambda e: ok())
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        fields["name" if not node else "host"].focus_set()
        dlg.grab_set()

    def _node_for(self, target):
        for n in self.cluster_nodes:
            if n["host"] == target["host"] and int(n.get("port") or target["port"]) == target["port"]:
                return n
        return None

    def edit_selected_node(self):
        t = self._selected_target()
        if not t or t["key"] == "local":
            return
        node = self._node_for(t)
        if node:
            self.node_dialog(node)

    def remove_node(self):
        t = self._selected_target()
        if not t:
            self.cl_status.configure(text="Selecione um computador na lista", foreground=C["warn"])
            return
        if t["key"] == "local":
            self.cl_status.configure(text="Este PC sempre aparece na lista", foreground=C["warn"])
            return
        if not messagebox.askyesno("Remover", f"Tirar {t['name']} da lista do cluster?\n"
                                              "(Não muda nada naquele PC.)"):
            return
        node = self._node_for(t)
        if node:
            self.cluster_nodes.remove(node)
            self.save_settings()
        self._cl_busy = False
        self.refresh_cluster()

    def remote_control(self, method):
        t = self._selected_target()
        if not t:
            self.cl_status.configure(text="Selecione um computador na lista", foreground=C["warn"])
            return
        verb = "Pausando" if method == "pause" else "Retomando"
        self.cl_status.configure(text=f"⏳ {verb} {t['name']}…", foreground=C["muted"])
        payload = {"jsonrpc": "2.0", "id": 1, "method": method}

        def done(status, value):
            if status == "ok" and not (isinstance(value, dict) and value.get("error")):
                feito = "pausado" if method == "pause" else "retomado"
                self.cl_status.configure(text=f"✔ {t['name']}: {feito}", foreground=C["ok"])
            else:
                if status == "ok":
                    err = value["error"]
                    msg = str(err.get("message", err)) if isinstance(err, dict) else str(err)
                else:
                    msg = api_error_text(value)
                if "controle remoto" in msg:
                    msg += " (marque a opção na aba Cluster daquele PC, salve e reinicie o XMRig)"
                self.cl_status.configure(text=f"❌ {t['name']}: {msg}", foreground=C["err"])
            self._cl_busy = False
            self.root.after(800, self.refresh_cluster)
        self.run_bg(lambda: api_request(t["host"], t["port"], "/json_rpc", t["token"], payload, timeout=5), done)

    # ------------------------------------------------------------------
    # Log (Linux): mostra o xmrig.log do XMRig iniciado pelo GUI
    # ------------------------------------------------------------------
    def setup_log_tab(self):
        f = self.log_frame
        bar = ttk.Frame(f)
        bar.pack(fill=tk.X, pady=(10, 6))
        hint = ("Saída do XMRig iniciado em segundo plano (marque a opção ao lado do botão Iniciar)."
                if IS_WINDOWS else
                "Saída do XMRig iniciado por aqui. Para o MSR mod, inicie pelo terminal com: sudo ./start.sh")
        ttk.Label(bar, text=f"{hint}  [{os.path.basename(LOG_FILE)}]", style="Muted.TLabel").pack(side=tk.LEFT)
        self.log_autoscroll = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Rolar automaticamente", variable=self.log_autoscroll).pack(side=tk.RIGHT)

        wrap = tk.Frame(f, bg=C["border"])
        wrap.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(wrap, wrap=tk.NONE, bg=C["surface"], fg=C["fg"], relief=tk.FLAT,
                                font=font_mono(9), padx=10, pady=8, selectbackground=C["blue"],
                                state=tk.DISABLED)
        sb = ttk.Scrollbar(wrap, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 1), pady=1)
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=(1, 0), pady=1)
        self._log_pos = 0
        self._poll_log()

    def _poll_log(self):
        try:
            if os.path.exists(LOG_FILE):
                size = os.path.getsize(LOG_FILE)
                if size < self._log_pos:  # arquivo recriado (novo início)
                    self._log_pos = 0
                    self._log_set("")
                if self._log_pos == 0 and size > 256 * 1024:
                    self._log_pos = size - 256 * 1024  # abre só o final de logs grandes
                if size > self._log_pos:
                    with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as fh:
                        fh.seek(self._log_pos)
                        data = fh.read()
                        self._log_pos = fh.tell()
                    self._log_append(data)
        except OSError:
            pass
        self.root.after(1000, self._poll_log)

    def _log_set(self, text):
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.insert(tk.END, text)
        self.log_text.configure(state=tk.DISABLED)

    def _log_append(self, text):
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, text)
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 3000:
            self.log_text.delete("1.0", f"{lines - 3000}.0")
        self.log_text.configure(state=tk.DISABLED)
        if self.log_autoscroll.get():
            self.log_text.see(tk.END)

    # ------------------------------------------------------------------
    # Monitor em tempo real (API HTTP do XMRig: /2/summary e /2/backends)
    # ------------------------------------------------------------------
    def setup_monitor_tab(self):
        f = self.monitor_frame
        self.monitoring = False
        self._mon_gen = 0
        self._fetch_busy = False
        self._api_queue = queue.Queue()
        self.hr_samples = deque(maxlen=CHART_SAMPLES)

        top = ttk.Frame(f)
        top.pack(fill=tk.X, pady=(10, 0))
        self.monitor_btn = ttk.Button(top, text="▶  Iniciar monitoramento", command=self.toggle_monitor)
        self.monitor_btn.pack(side=tk.LEFT)
        ttk.Label(top, text="Atualizar a cada (s)").pack(side=tk.LEFT, padx=(16, 6))
        self.poll_interval_var = tk.StringVar(value="2")
        ttk.Combobox(top, textvariable=self.poll_interval_var, values=["1", "2", "5", "10"],
                     width=4, state="readonly").pack(side=tk.LEFT)
        self.monitor_status = ttk.Label(top, text="⏹ Parado", style="Muted.TLabel")
        self.monitor_status.pack(side=tk.RIGHT)

        hero = ttk.Frame(f)
        hero.pack(fill=tk.X, pady=(8, 0))
        self.hr_big = tk.Label(hero, text="-- H/s", font=font_mono(32, "bold"), bg=C["bg"], fg=C["accent"])
        self.hr_big.pack()
        ttk.Label(hero, text="hashrate atual (média de 10s)", style="Muted.TLabel").pack()

        c = self.card(f, "Estatísticas")
        fields = [
            ("hr60", "Média 60s"), ("hr15m", "Média 15m"), ("hrmax", "Máximo"),
            ("shares", "Shares aceitas"), ("rejected", "Rejeitadas"), ("diff", "Dificuldade"),
            ("pool", "Pool"), ("ping", "Ping"), ("conn_up", "Conectado há"),
            ("algo", "Algoritmo"), ("hugepages", "Huge pages"), ("uptime", "Rodando há"),
        ]
        self.stat_labels = {}
        for i, (key, title) in enumerate(fields):
            r, col = divmod(i, 3)
            cell = ttk.Frame(c)
            cell.grid(row=r, column=col, sticky=tk.W, padx=(0, 24), pady=3)
            ttk.Label(cell, text=title, style="Muted.TLabel").pack(side=tk.LEFT)
            lbl = ttk.Label(cell, text="--", style="Value.TLabel")
            lbl.pack(side=tk.LEFT, padx=(8, 0))
            self.stat_labels[key] = lbl
        for col in range(3):
            c.columnconfigure(col, weight=1, uniform="stats")

        bottom = ttk.Frame(f)
        bottom.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        bottom.columnconfigure(0, weight=3)
        bottom.columnconfigure(1, weight=2)
        bottom.rowconfigure(0, weight=1)

        chart_card = ttk.LabelFrame(bottom, text="  Histórico  ", padding=8)
        chart_bar = ttk.Frame(chart_card)
        chart_bar.pack(fill=tk.X, pady=(0, 6))
        self.chart_range = ttk.Combobox(chart_bar, values=list(CHART_RANGES), width=15, state="readonly")
        self.chart_range.set(next(iter(CHART_RANGES)))
        self.chart_range.bind("<<ComboboxSelected>>", lambda e: self.draw_chart())
        self.chart_range.pack(side=tk.LEFT)
        self.chart_info = ttk.Label(chart_bar, text="", style="Muted.TLabel")
        self.chart_info.pack(side=tk.LEFT, padx=(10, 0))
        chart_card.grid(row=0, column=0, sticky=tk.NSEW, padx=(0, 8))
        self.chart = tk.Canvas(chart_card, height=170, bg=C["surface"], highlightthickness=0)
        self.chart.pack(fill=tk.BOTH, expand=True)
        self.chart.bind("<Configure>", lambda e: self.draw_chart())

        thr_card = ttk.LabelFrame(bottom, text="  Threads da CPU  ", padding=8)
        thr_card.grid(row=0, column=1, sticky=tk.NSEW)
        cols = ("thread", "cpu", "hr10", "hr60")
        self.thread_tree = ttk.Treeview(thr_card, columns=cols, show="headings", height=6)
        for col, title, w in [("thread", "#", 40), ("cpu", "CPU", 50), ("hr10", "10s", 100), ("hr60", "60s", 100)]:
            self.thread_tree.heading(col, text=title)
            self.thread_tree.column(col, width=w, minwidth=w, anchor=tk.CENTER, stretch=col.startswith("hr"))
        self.thread_tree.pack(fill=tk.BOTH, expand=True)

    def api_base_url(self):
        return f"http://127.0.0.1:{self._int(self.api_port.get(), 'Porta da API', 1, 65535)}"

    def toggle_monitor(self):
        if self.monitoring:
            self.stop_monitor()
        else:
            self.start_monitor()

    def start_monitor(self):
        if self.monitoring:
            return
        try:
            self.api_base_url()
        except ValueError as e:
            messagebox.showerror("Monitor", f"{e}\n(aba Rede)")
            return
        self.monitoring = True
        self._mon_gen += 1
        self.hr_samples.clear()
        self.draw_chart()
        self.monitor_btn.configure(text="⏸  Pausar monitoramento")
        self.monitor_status.configure(text="⏳ Conectando…", foreground=C["muted"])
        self._monitor_tick(self._mon_gen)
        self._drain_api_queue(self._mon_gen)

    def stop_monitor(self):
        self.monitoring = False
        self._mon_gen += 1
        self.api_online = False
        self.monitor_btn.configure(text="▶  Iniciar monitoramento")
        self.monitor_status.configure(text="⏹ Parado", foreground=C["muted"])
        if not self.xmrig_running():
            self.set_header_state("● Parado", C["muted"])
            self.hdr_hashrate.configure(text="")

    def _monitor_tick(self, gen):
        if not self.monitoring or gen != self._mon_gen:
            return
        if not self._fetch_busy:
            self._fetch_busy = True
            try:
                base = self.api_base_url()
            except ValueError:
                base = f"http://127.0.0.1:{DEFAULT_API_PORT}"
            threading.Thread(target=self._fetch_api, args=(base, self.api_token.get().strip()),
                             daemon=True).start()
        try:
            interval = max(1.0, float(self.poll_interval_var.get()))
        except ValueError:
            interval = 2.0
        self.root.after(int(interval * 1000), lambda: self._monitor_tick(gen))

    def _fetch_api(self, base, token):
        # Thread separada: não toca na UI, só coloca o resultado na fila
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            summary = self._get_json(base + "/2/summary", headers)
            try:
                backends = self._get_json(base + "/2/backends", headers)
            except Exception:
                backends = []
            self._api_queue.put(("ok", summary, backends))
        except Exception as e:
            self._api_queue.put(("err", e, None))
        finally:
            self._fetch_busy = False

    @staticmethod
    def _get_json(url, headers, timeout=3):
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _drain_api_queue(self, gen):
        if gen != self._mon_gen:
            return
        try:
            while True:
                status, a, b = self._api_queue.get_nowait()
                if not self.monitoring:
                    continue
                if status == "ok":
                    self.update_monitor(a, b)
                else:
                    self.show_monitor_error(a)
        except queue.Empty:
            pass
        if self.monitoring:
            self.root.after(200, lambda: self._drain_api_queue(gen))

    def show_monitor_error(self, err):
        was_online = self.api_online
        self.api_online = False
        msg = str(getattr(err, "reason", err))
        if getattr(err, "code", None) == 401:
            msg = "token da API incorreto"
        elif "10061" in msg or "refused" in msg.lower():
            msg = "XMRig não está rodando ou API desativada"
        self.monitor_status.configure(text=f"● {msg}", foreground=C["muted"] if "não está" in msg else C["err"])
        if self.xmrig_running():
            self.set_header_state("● Iniciando…", C["warn"])
        else:
            self.set_header_state("● Parado", C["muted"])
            self.hdr_hashrate.configure(text="")
        if was_online:
            self.hr_big.configure(text="-- H/s")
        self._refresh_buttons()

    def update_monitor(self, summary, backends):
        self.api_online = True
        hr = summary.get("hashrate", {}) or {}
        total = (hr.get("total") or []) + [None, None, None]
        results = summary.get("results", {}) or {}
        conn = summary.get("connection", {}) or {}

        self.hr_big.configure(text=fmt_hashrate(total[0]))
        # Média mais estável disponível, usada na estimativa de ganhos
        self.local_hr = total[2] or total[1] or total[0]
        self.hdr_hashrate.configure(text=fmt_hashrate(total[0]))
        L = self.stat_labels
        L["hr60"].configure(text=fmt_hashrate(total[1]))
        L["hr15m"].configure(text=fmt_hashrate(total[2]))
        L["hrmax"].configure(text=fmt_hashrate(hr.get("highest")))

        good = results.get("shares_good", 0)
        tot = results.get("shares_total", 0)
        pct = f" ({good / tot * 100:.1f}%)" if tot else ""
        L["shares"].configure(text=f"{good}/{tot}{pct}")
        L["rejected"].configure(text=str(conn.get("rejected", tot - good)))
        L["diff"].configure(text=f"{results.get('diff_current', 0):,}".replace(",", "."))
        L["pool"].configure(text=conn.get("pool") or "--")
        L["ping"].configure(text=f"{conn.get('ping')} ms" if conn.get("ping") else "--")
        L["conn_up"].configure(text=fmt_duration(conn.get("uptime")))
        L["algo"].configure(text=summary.get("algo") or "--")
        hp = summary.get("hugepages")
        if isinstance(hp, list) and len(hp) == 2 and hp[1]:
            L["hugepages"].configure(text=f"{hp[0] / hp[1] * 100:.0f}%")
        else:
            L["hugepages"].configure(text=str(hp) if hp is not None else "--")
        L["uptime"].configure(text=fmt_duration(summary.get("uptime")))

        if summary.get("paused"):
            self.monitor_status.configure(text="⏸ XMRig pausado (bateria/atividade)", foreground=C["warn"])
            self.set_header_state("⏸ Pausado", C["warn"])
        else:
            who = summary.get("worker_id") or ""
            self.monitor_status.configure(text=f"● Online — {who} · v{summary.get('version', '?')}",
                                          foreground=C["ok"])
            self.set_header_state("● Minerando", C["ok"])

        self._check_zero_hashrate(total[0], bool(summary.get("paused")), summary.get("uptime") or 0)
        self.record_history(total[1] or total[0], results, bool(summary.get("paused")))
        self.hr_samples.append(total[0] or 0.0)
        self.draw_chart()

        self.thread_tree.delete(*self.thread_tree.get_children())
        for backend in backends or []:
            if backend.get("type") != "cpu" or not backend.get("enabled", True):
                continue
            for i, t in enumerate(backend.get("threads", [])):
                thr = (t.get("hashrate") or []) + [None, None, None]
                aff = t.get("affinity")
                self.thread_tree.insert("", tk.END, values=(
                    i, aff if aff is not None and aff >= 0 else "auto",
                    fmt_hashrate(thr[0]), fmt_hashrate(thr[1]),
                ))
        self._refresh_buttons()

    # ------------------------------------------------------------------
    # Histórico (xmrig_history.csv): uma amostra por minuto, guardada por 8 dias
    # ------------------------------------------------------------------
    @staticmethod
    def load_history():
        rows, dropped = deque(), 0
        cutoff = time.time() - HISTORY_KEEP_DAYS * 86400
        try:
            with open(HISTORY_FILE, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        ts, hr, good, tot, paused = line.strip().split(",")[:5]
                        row = (float(ts), float(hr), int(good), int(tot), paused == "1")
                    except ValueError:
                        dropped += 1  # cabeçalho ou linha corrompida
                        continue
                    if row[0] >= cutoff:
                        rows.append(row)
                    else:
                        dropped += 1
        except OSError:
            return rows
        if dropped > 1:  # reescreve sem as linhas antigas
            try:
                with open(HISTORY_FILE, "w", encoding="utf-8") as fh:
                    fh.write(HISTORY_HEADER)
                    fh.writelines(f"{r[0]:.0f},{r[1]:.1f},{r[2]},{r[3]},{int(r[4])}\n" for r in rows)
            except OSError:
                pass
        return rows

    def record_history(self, hr, results, paused):
        now = time.time()
        if now - self._hist_last < HISTORY_SAMPLE_S:
            return
        self._hist_last = now
        row = (now, float(hr or 0.0), int(results.get("shares_good", 0)), int(results.get("shares_total", 0)), paused)
        self.history.append(row)
        cutoff = now - HISTORY_KEEP_DAYS * 86400
        while self.history and self.history[0][0] < cutoff:
            self.history.popleft()
        try:
            new = not os.path.exists(HISTORY_FILE)
            with open(HISTORY_FILE, "a", encoding="utf-8") as fh:
                if new:
                    fh.write(HISTORY_HEADER)
                fh.write(f"{row[0]:.0f},{row[1]:.1f},{row[2]},{row[3]},{int(row[4])}\n")
        except OSError:
            pass

    def history_series(self, span, bucket):
        """Médias por intervalo (None onde não houve amostra) e um resumo do período."""
        now = time.time()
        start = now - span
        n = int(span // bucket)
        sums, counts = [0.0] * n, [0] * n
        good = bad = mining_s = 0
        prev = None
        for ts, hr, g_, t_, paused in self.history:
            if ts < start:
                prev = (g_, t_)
                continue
            i = min(n - 1, int((ts - start) // bucket))
            sums[i] += hr
            counts[i] += 1
            if hr > 0 and not paused:
                mining_s += HISTORY_SAMPLE_S
            # Shares: soma os aumentos; contador menor que o anterior = o XMRig reiniciou
            if prev is not None:
                dg, dt = g_ - prev[0], t_ - prev[1]
                if dg < 0 or dt < 0:
                    dg, dt = g_, t_
                good += dg
                bad += max(0, dt - dg)
            prev = (g_, t_)
        series = [sums[i] / counts[i] if counts[i] else None for i in range(n)]
        vals = [v for v in series if v is not None]
        info = {"avg": sum(vals) / len(vals) if vals else None, "good": good, "bad": bad, "mining_s": mining_s}
        return series, info

    def draw_chart(self):
        c = self.chart
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 50 or h < 50:
            return
        rng = CHART_RANGES.get(self.chart_range.get())
        if rng is None:  # ao vivo: as últimas amostras do Monitor, alinhadas à direita
            samples = list(self.hr_samples)
            series = [None] * (CHART_SAMPLES - len(samples)) + samples
            try:
                interval = float(self.poll_interval_var.get())
            except ValueError:
                interval = 2.0
            span = int(interval * (CHART_SAMPLES - 1))
            left = f"-{span // 60} min" if span >= 60 else f"-{span}s"
            empty = "Aguardando dados do XMRig…"
            self.chart_info.configure(text="")
        else:
            span, bucket = rng
            series, info = self.history_series(span, bucket)
            left = "-24 h" if span <= 86400 else "-7 dias"
            empty = "Sem histórico neste período: ele é gravado enquanto o Monitor está ligado"
            if info["avg"] is not None:
                rej = f" ({info['bad']} rejeitadas)" if info["bad"] else ""
                self.chart_info.configure(text=f"média {fmt_hashrate(info['avg'])} · {info['good']} shares{rej} · "
                                               f"minerando {fmt_duration(info['mining_s'])}")
            else:
                self.chart_info.configure(text="")

        pad_l, pad_r, pad_t, pad_b = 72, 12, 12, 22
        pw, ph = w - pad_l - pad_r, h - pad_t - pad_b
        vals = [v for v in series if v is not None]
        top = max(vals) * 1.15 if vals and max(vals) > 0 else 1.0

        for i in range(5):
            y = pad_t + ph * i / 4
            c.create_line(pad_l, y, w - pad_r, y, fill=C["border"], dash=(2, 4) if i < 4 else None)
            if vals:
                c.create_text(pad_l - 6, y, text=fmt_hashrate(top * (4 - i) / 4), anchor=tk.E,
                              fill=C["muted"], font=font_mono(8))
        c.create_text(pad_l, h - 4, text=left, anchor=tk.SW, fill=C["muted"], font=font_mono(8))
        c.create_text(w - pad_r, h - 4, text="agora", anchor=tk.SE, fill=C["muted"], font=font_mono(8))
        if not vals:
            c.create_text(w / 2, h / 2, text=empty, fill=C["muted"], font=font_ui(10))
            return

        # Trechos contínuos: intervalo sem amostra vira um buraco no gráfico
        step = pw / max(len(series) - 1, 1)
        segments, cur = [], []
        for i, v in enumerate(series):
            if v is None:
                if cur:
                    segments.append(cur)
                cur = []
            else:
                cur += [pad_l + step * i, pad_t + ph - (v / top) * ph]
        if cur:
            segments.append(cur)
        for pts in segments:
            if len(pts) >= 4:
                c.create_polygon([pts[0], pad_t + ph] + pts + [pts[-2], pad_t + ph], fill=C["accent_fill"], outline="")
                c.create_line(pts, fill=C["accent"], width=2, smooth=rng is None)
            else:
                c.create_oval(pts[0] - 2, pts[1] - 2, pts[0] + 2, pts[1] + 2, fill=C["accent"], outline="")
        last = segments[-1]
        if rng is None:
            c.create_oval(last[-2] - 4, last[-1] - 4, last[-2] + 4, last[-1] + 4, fill=C["accent"], outline=C["surface"])


def single_instance():
    """Garante uma janela só. Se já houver uma aberta, pede para ela aparecer e retorna None."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if IS_WINDOWS:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        srv.bind(("127.0.0.1", INSTANCE_PORT))
        srv.listen(2)
        return srv
    except OSError:
        srv.close()
        try:
            with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=2) as s:
                s.sendall(b"show")
        except OSError:
            pass
        return None


def serve_instance(srv, app):
    """Recebe pedidos de outra instância ("show") e mostra a janela."""
    def loop():
        while True:
            try:
                conn, _ = srv.accept()
                with conn:
                    if conn.recv(16).startswith(b"show"):
                        app._tray_queue.put("show")
            except OSError:
                return
    threading.Thread(target=loop, daemon=True).start()


def main():
    start_hidden = "--tray" in sys.argv[1:]
    srv = single_instance()
    if srv is None:
        return  # já estava aberto: a janela existente foi trazida para a frente
    try:  # texto nítido em telas com escala > 100%
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    app = XMRigConfigGUI(root, start_hidden=start_hidden)
    serve_instance(srv, app)
    try:
        root.mainloop()
    finally:
        if app.tray:  # a thread do ícone manteria o processo vivo
            try:
                app.tray.stop()
            except Exception:
                pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log = os.path.join(BASE_DIR, "xmrig_config_gui_error.log")
        with open(log, "w", encoding="utf-8") as fh:
            traceback.print_exc(file=fh)
        try:
            messagebox.showerror("XMRig Control", f"Erro inesperado. Detalhes em:\n{log}")
        except Exception:
            pass
        raise
