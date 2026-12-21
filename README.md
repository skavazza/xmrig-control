# XMRig Control

Interface gráfica para configurar, iniciar e monitorar o [XMRig](https://github.com/xmrig/xmrig) (mineração de Monero), com instaladores que baixam o XMRig oficial e conferem o SHA256.

Funciona no **Windows x64** e no **Linux x86_64**.

> ⚠️ **Use apenas em computadores seus ou com autorização explícita do dono.**
> Minerar em máquinas de terceiros (trabalho, escola, clientes, nuvem) sem permissão é *cryptojacking*: viola políticas de uso, termos de serviço de provedores e é crime em vários países, inclusive no Brasil.
> Num notebook, o custo de energia e o desgaste costumam superar o ganho. Faça a conta antes.

## Recursos

- **Monitor em tempo real**: hashrate (10s/60s/15m), gráfico, shares, ping, huge pages e hashrate por thread, via API HTTP local do XMRig (somente leitura, por padrão só em `127.0.0.1`).
  - **Histórico:** enquanto o Monitor está ligado, uma amostra por minuto (hashrate e shares) vai para o `xmrig_history.csv`, guardado por 8 dias. O gráfico pode mostrar os últimos 5 min ao vivo, 24 horas ou 7 dias, com média, shares aceitas e rejeitadas e o tempo minerando no período.
- **Ganhos** (pool supportxmr): saldo pendente e total pago (em XMR e R$), progresso até o pagamento mínimo, estimativa por dia e por mês, previsão do próximo pagamento, computadores ativos e pagamentos recentes. A supportxmr identifica cada PC pela **senha**, não pelo `rig-id`: com a senha `x`, o app envia o Rig ID no lugar dela. Usa a API pública da pool com o endereço da sua carteira e a cotação do CoinGecko. Nenhum outro dado é enviado.
  - **Energia elétrica:** informe o preço do kWh (o da conta de luz, com impostos) e o consumo extra do PC ao minerar, ou seja, a diferença entre minerando e parado. Sem medidor de tomada, use o TDP do processador. O app mostra o custo por dia e por mês, o **lucro líquido** (em verde ou vermelho) e o preço do kWh em que a mineração empata. A conta usa a média de hashrate do XMRig deste PC.
- **Cluster** (aba 🖥): veja vários PCs que mineram para a mesma carteira numa tela só, com nome, status, hashrate (10s e média 15m), shares, tempo rodando, hashrate total e estimativa de ganho do conjunto. Com o preço do kWh preenchido, mostra também a energia somada dos PCs que estão minerando e o lucro líquido do cluster. O consumo de cada PC se ajusta em **Editar**; vazio usa o mesmo deste PC.
  - **Tailscale (recomendado):** funciona com PCs em casas ou redes diferentes, sem abrir porta no roteador, e o tráfego vai criptografado. O botão **Procurar no Tailscale** lista os PCs online e adiciona sozinho os que têm o XMRig respondendo. Também dá para adicionar PCs pelo IP, pela rede local.
  - Em cada PC que vai ser visto: escolha **Quem pode ver este PC** = Tailscale (ou Rede local), use **o mesmo token e a mesma porta** em todos (copiar a pasta já leva os dois), clique em **Salvar**, reinicie o XMRig e clique em **Liberar no firewall**.
  - Opcional: **pausar e retomar** a mineração de outro PC. Fica desligado por padrão e precisa ser liberado no PC que vai ser controlado.
- **Configuração por abas**: pool, carteira (com validação do endereço), CPU, rede e opções avançadas. Ao salvar, os campos que o GUI não edita são preservados.
- **Iniciar e parar** o XMRig pelo GUI, no console ou **em segundo plano** (sem janela, com a saída na aba **Log**). No Linux ele sempre roda em segundo plano. Se você fechar o GUI e mantiver o XMRig minerando, reabra o GUI e clique em **Parar** para encerrá-lo.
- **Automação** (aba ⏰):
  - **Bandeja do sistema:** minimizar (e, se quiser, fechar) manda o app para perto do relógio. O ícone fica verde minerando, amarelo pausado e cinza parado, e o menu dele tem Abrir, Iniciar/Parar e Sair. Exige `pystray` e `Pillow` (`python -m pip install -r requirements.txt`), que os instaladores já tentam instalar.
  - **Iniciar com o sistema:** abre o XMRig Control direto na bandeja ao entrar no Windows (registro `HKCU\...\Run`, sem precisar de administrador) ou no Linux (`~/.config/autostart`). Opcionalmente, já começa a minerar.
  - **Agendamento:** escolha o horário de começar e de parar e os dias da semana. Horários que passam da meia-noite (ex.: 22:00 → 07:00) funcionam. O app inicia e para o XMRig sozinho, em segundo plano.
  - **Uso do PC:** minera com menos threads enquanto você usa o computador e volta para as threads da aba CPU depois de alguns minutos sem mouse e teclado. Cada troca reinicia o XMRig (no máximo uma por minuto), que passa a rodar em segundo plano. No Linux, isso exige o `xprintidle` (X11).
  - **Vigia e alertas:** reinicia o XMRig se ele fechar sozinho (só quando roda em segundo plano, já que fechar a janela do console é o jeito normal de parar) ou se o hashrate ficar zerado por alguns minutos. São no máximo 5 reinícios por hora, e nada é reiniciado fora do horário agendado. Também avisa na bandeja quando a supportxmr faz um pagamento, consultando a pool a cada 10 min.
  - **Atualização do XMRig:** uma vez por dia, o app consulta o último release oficial no GitHub e avisa na bandeja se houver versão nova. O botão **Atualizar…** para o XMRig e abre o instalador, que só instala se o SHA256 conferir. No Linux, ele copia o comando do `setup_linux.sh` para você rodar no terminal.
  - Tudo isso depende do XMRig Control aberto (pode ficar só na bandeja). Abrir o app de novo só traz a janela existente para a frente.
- **Portátil**: ao copiar a pasta para outro PC, o GUI detecta a troca e ajusta as threads (`auto`) e o Rig ID (nome do PC).
- **Instaladores** para Windows e Linux: baixam o release oficial do GitHub e só instalam se o SHA256 conferir.

## Instalação

### Windows

1. Instale o [Python 3](https://www.python.org/downloads/) marcando **"Add python.exe to PATH"** (o Tkinter já vem junto).
2. Clone ou baixe este repositório.
3. Rode **`Instalar XMRig.bat`**. Ele baixa o XMRig, confere o SHA256 e cria o `config.json`.
4. Rode **`Abrir XMRig Control.bat`**, informe sua carteira na aba **Pool**, clique em **Salvar** e depois em **▶ Iniciar XMRig**.
5. Opcional: **`Criar atalhos.bat`** cria atalhos na Área de Trabalho. O atalho de mineração roda como administrador, o que ativa o MSR mod e aumenta o hashrate.

> O Windows Defender e outros antivírus costumam bloquear mineradores (`xmrig.exe`, `WinRing0x64.sys`). Se os arquivos sumirem, restaure-os pela Segurança do Windows. Faça isso só se você confia na origem: o instalador confere o hash do release oficial.

### Linux

```bash
git clone <url-deste-repositorio> xmrig-control
cd xmrig-control
bash setup_linux.sh          # baixa o XMRig, confere o SHA256, cria os atalhos no menu
./xmrig_control.sh           # abre o GUI
./start.sh                   # ou minera direto no terminal (sudo ./start.sh ativa o MSR mod)
```

O `setup_linux.sh` avisa se faltar o Tkinter (`python3-tk` / `python3-tkinter` / `tk`) e oferece reservar huge pages. Isso **prende ~2,5 GB de RAM**, então ele pergunta antes. Opções: `--version X.Y.Z`, `--force`, `--hugepages`, `--no-hugepages`, `--dry-run`.

Não há binário oficial do XMRig para Linux ARM64. Nesse caso é preciso [compilar a partir do código-fonte](https://xmrig.com/docs/miner/build/ubuntu).

## Ajuste de threads (importante)

Em alguns CPUs o XMRig **ignora** as listas de threads do `config.json` e usa menos threads do que o processador aguenta. Só a opção de linha de comando `--threads=N` funciona. Por isso o número de threads fica no campo **CPU → Threads de mineração** do GUI (salvo em `xmrig_control.json`) e é repassado por `start.cmd`, `start.sh` e pelo botão Iniciar.

Para achar o melhor valor no seu PC, com o XMRig fechado:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\benchmark.ps1 -Threads 2,4,6
```

Exemplo real (Intel Core 5 320, 6 núcleos): 2 threads → 1.199 H/s · 4 → 1.671 H/s · **6 → 1.947 H/s (+62%)**.

## Estrutura

```
├── xmrig_config_gui.py       # o XMRig Control (Python + Tkinter)
├── config.example.json       # modelo de configuração (sem dados pessoais)
├── requirements.txt          # opcionais do GUI: pystray e Pillow (ícone na bandeja)
├── Instalar XMRig.bat        # Windows: baixa e instala o XMRig
├── Abrir XMRig Control.bat   # Windows: abre o GUI
├── Criar atalhos.bat         # Windows: atalhos com os caminhos deste PC
├── start.cmd                 # Windows: minera no console
├── setup_linux.sh            # Linux: baixa e instala o XMRig
├── xmrig_control.sh          # Linux: abre o GUI
├── start.sh                  # Linux: minera no terminal
└── scripts/
    ├── instalar_windows.ps1
    ├── criar_atalhos.ps1
    └── benchmark.ps1
```

Ficam **fora do Git** (ver `.gitignore`): `config.json` (sua carteira), `xmrig_control.json` (dados do PC), os binários do XMRig, atalhos e logs.

## Segurança

- Os instaladores conferem o SHA256 do pacote contra o `SHA256SUMS` publicado no mesmo release, e também os hashes internos do executável. Isso garante que o download chegou íntegro, mas **não** valida a assinatura GPG (`SHA256SUMS.sig`).
- Por padrão, a API HTTP do XMRig fica só em `127.0.0.1` e em modo somente leitura.
- Com a aba **Cluster** liberando o acesso pela rede, a API passa a escutar em todas as interfaces (`0.0.0.0`) e exige token. A regra de firewall criada pelo app só aceita conexões ao `xmrig.exe`, naquela porta, vindas do Tailscale (`100.64.0.0/10`) ou da sub-rede local. No Windows ela se chama `XMRig-Control-API` e pede administrador uma vez. No Linux são regras do `ufw`. A API usa HTTP simples, então pela rede local o token trafega sem criptografia. Pelo Tailscale, tudo vai criptografado.
- Com **pausar e retomar** liberado, a API sai do modo somente leitura: quem tem o token também consegue alterar o config daquele PC pela API. Trate o token como uma senha.
- Prefira TLS na conexão com a pool (ex.: `pool.supportxmr.com:443` com **Usar TLS** marcado).

## Créditos

[XMRig](https://github.com/xmrig/xmrig) é um projeto independente, licenciado sob GPL-3.0. Este repositório não inclui os binários do XMRig: eles são baixados do release oficial pelos instaladores.
