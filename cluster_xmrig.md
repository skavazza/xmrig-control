# Cluster de mineração com XMRig

Sim! É possível utilizar dois ou mais computadores para minerar com XMRig, combinando o poder de processamento de todos eles para a mesma carteira de criptomoedas.

Existem três arquiteturas possíveis, dependendo de como você deseja organizar a mineração.

## 1. Mineração direta na mesma pool

```text
Computador 01 (XMRig) ─┐
                      ├── Pool de mineração ── Carteira Monero
Computador 02 (XMRig) ─┘
```

É a maneira mais simples. Cada computador executa sua própria instância do XMRig, utilizando:

- A mesma pool;
- A mesma carteira;
- Um identificador diferente para cada computador (worker).

A pool contabiliza o poder de processamento dos dois computadores na mesma carteira.

Por exemplo:

| Equipamento | Hashrate |
|---|---:|
| Computador 01 | 3.000 H/s |
| Computador 02 | 5.000 H/s |
| **Total** | **8.000 H/s** |

Não é necessário criar um cluster tradicional para isso.

## 2. Cluster centralizado com XMRig Proxy

```text
PC 01 (XMRig) ─┐
               ├── XMRig Proxy ── Pool ── Carteira Monero
PC 02 (XMRig) ─┘
```

Nesse modelo, um computador funciona como servidor central.

Você instala o XMRig Proxy no servidor e os demais computadores se conectam a ele.

Vantagens:

- Gerenciamento centralizado;
- Possibilidade de adicionar mais computadores;
- Redução de conexões externas;
- Configuração centralizada da pool e da carteira;
- Possibilidade de expansão futura.

## 3. Mineração descentralizada com P2Pool

Outra possibilidade é utilizar o P2Pool, sem depender de uma pool centralizada convencional.

Você pode manter um nó Monero e o P2Pool em um computador, enquanto os demais executam o XMRig.

## Qual arquitetura utilizar?

| Característica | Pool direta | XMRig Proxy | P2Pool |
|---|:---:|:---:|:---:|
| Facilidade | Alta | Média | Baixa |
| Servidor central | Não | Sim | Sim |
| Escalabilidade | Alta | Alta | Alta |
| Gestão centralizada | Não | Sim | Sim |
| Necessita nó Monero próprio | Não | Não | Sim |

## Minha recomendação para sua estrutura

Considerando que você já possui experiência com servidores Linux, Docker e computadores em rede, podemos montar uma estrutura centralizada, com monitoramento de:

- Hashrate individual e total;
- Temperatura dos processadores;
- Consumo de energia;
- Tempo de funcionamento;
- Shares aceitas e rejeitadas;
- Estimativa de produção.

**Importante:** o cluster não transforma os dois processadores em um único processador. O ganho é a soma do poder de mineração de cada máquina.

## Vamos dimensionar seu cluster

Preciso saber quais são os processadores dos dois computadores.

Pode me informar o **modelo do processador e a quantidade de RAM de cada máquina**?

Com isso, consigo estruturar o cluster XMRig e estimar o desempenho e o consumo energético.
