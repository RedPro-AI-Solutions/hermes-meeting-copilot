# Hermes Meeting Copilot

Um copiloto para as suas reuniões do Google Meet, como plugin do Hermes.

Você manda o link da reunião para o seu agente. Um robô entra na sala, liga as legendas e lê o chat. A cada 30 segundos o modelo lê a conversa e uma janela no navegador mostra, ao vivo:

- o resumo do que está sendo discutido;
- alertas (contradição, número sem fonte, promessa sem prazo);
- perguntas que você pode fazer agora e os próximos passos.

No fim, o agente monta a ata com decisões, responsáveis e prazos.

> O robô **só escuta**: microfone e câmera ficam desligados. Avise os participantes que a reunião está sendo transcrita.

---

## O que você precisa

| Item | Para quê |
|---|---|
| Hermes instalado e funcionando | o plugin roda dentro dele |
| Python 3.10 ou mais novo | o ambiente do robô |
| Claude Code instalado e logado (`claude`) | o motor padrão; usa a sua assinatura, sem chave de API |
| Uma conta Google só para o robô | ele entra na reunião com essa conta |

Não tem Claude Code? Dá para usar a API da Anthropic ou qualquer API compatível com OpenAI (OpenRouter, Groq...). Veja [Motor de análise](#motor-de-análise).

---

## Instalação

### 1. Instale o plugin no Hermes

```bash
hermes plugins install <dono>/<repositorio> --no-enable
hermes plugins enable copiloto
```

Troque `<dono>/<repositorio>` pelo endereço deste repositório no GitHub.

O plugin fica em `~/.hermes/plugins/copiloto/`. Se você usa perfis no Hermes, rode os comandos com o perfil ativo.

### 2. Prepare o robô (uma vez)

```bash
bash ~/.hermes/plugins/copiloto/scripts/instalar.sh
```

O script:

1. confere o Python;
2. cria um ambiente próprio em `~/.local/share/hermes-meeting-copilot/venv`, sem mexer no Python do Hermes;
3. instala o Playwright e baixa o Chromium (cerca de 130 MB);
4. confere se o Claude Code está instalado.

Leva menos de um minuto numa conexão boa.

### 3. Reinicie o Hermes

Feche e abra o Hermes (ou o gateway, se você usa pelo Telegram ou WhatsApp) para ele carregar as ferramentas novas.

Para conferir:

```bash
hermes plugins list        # copiloto deve aparecer como enabled
hermes tools list          # o toolset Copiloto deve aparecer
```

---

## Login Google do robô

O Meet barra convidado anônimo em muitas reuniões, principalmente de empresas com Google Workspace. Por isso o robô entra com uma conta Google dele.

1. Crie uma conta Google para o robô (ex.: `copiloto.suaempresa@gmail.com`). **Não use a sua conta pessoal.**
2. Rode:

   ```bash
   hermes copiloto login
   ```

3. Abre uma janela do navegador. Entre na conta do robô (com a verificação em duas etapas, se pedir).
4. Quando aparecer a página da conta, feche a janela.

Pronto: o login fica salvo no perfil do robô (`~/.local/share/hermes-meeting-copilot/perfil-google`). Você só repete se o Google derrubar a sessão. Quando isso acontece, o status mostra `erro` e o log diz `LOGIN PEDIDO`.

> Dica: o nome que aparece na reunião é o nome da conta Google do robô. Use algo claro, como "Copiloto (transcrição)".

---

## Como usar

### Pelo agente (o jeito normal)

Fale com o seu agente do Hermes, por onde você já fala com ele:

> "Entra nessa reunião e me ajuda: https://meet.google.com/abc-defg-hij. É uma reunião de venda, quero descobrir orçamento e prazo."

O agente chama `copiloto_iniciar` e devolve o **link da janela**. Então:

1. **Admita o robô na sala.** Ele pede para entrar e alguém da reunião precisa clicar em "Admitir".
2. **Abra o link da janela** no navegador. Ela mostra a fase ("Pedindo para entrar", "Gravando"...) e as leituras a cada 30 s.
3. Durante a reunião, você pode pedir ao agente: "muda para análise", "foca em objeções de preço", "lê a cada 15 segundos".
4. No fim: "sai da reunião e me manda a ata". O agente chama `copiloto_parar` e depois `copiloto_resumo`.

O robô também sai sozinho quando a reunião acaba, quando é removido da sala ou depois de 2 horas (dá para mudar).

### As ferramentas que o agente ganha

| Ferramenta | O que faz |
|---|---|
| `copiloto_iniciar` | robô entra na reunião e a janela abre (devolve o link) |
| `copiloto_ajustar` | troca a postura, a frequência ou o briefing |
| `copiloto_status` | fase da reunião, quantas falas, link da janela |
| `copiloto_parar` | tira o robô da reunião |
| `copiloto_resumo` | entrega transcrição, chat e leituras para o agente fazer a ata |

### Pelo terminal

```bash
hermes copiloto iniciar https://meet.google.com/abc-defg-hij --modo analise --briefing "reunião de venda"
hermes copiloto status
hermes copiloto parar
```

### Onde ficam os arquivos

Cada reunião ganha uma pasta em `~/.hermes/plugin-data/copiloto/sessoes/<data>-<codigo>/`:

| Arquivo | Conteúdo |
|---|---|
| `transcricao.txt` | a transcrição limpa |
| `chat.txt` | as mensagens do chat do Meet |
| `analises.jsonl` | todas as leituras do modelo |
| `bot.log` e `*.png` | diário do robô e prints para entender um erro |

---

## Posturas e controles da janela

O copiloto tem três posturas. Você troca na janela ou pedindo ao agente.

| Postura | O que mostra | Quando usar |
|---|---|---|
| **Escuta** | resumo, apontamentos de quem disse o quê, temas | quando você só quer acompanhar sem distração |
| **Análise** | alertas (contradição, número sem fonte, promessa sem prazo) e uma observação crítica por pessoa | negociação, reunião com fornecedor, quando precisa de rigor |
| **Sugestão** (padrão) | perguntas para fazer agora (3 na tela e 3 de reserva), próximos passos com responsável e prazo, para onde levar a conversa | venda, descoberta, reunião que você conduz |

Controles:

- **Briefing:** diga o foco da reunião ("quero fechar o prazo de entrega"). Tudo o que o modelo produz passa a priorizar isso. Vale na hora.
- **Descartar:** tirou uma pergunta ou alerta que não serve? Ela não volta, e o modelo ajusta o rumo.
- **Ler agora** (a seta circular ao lado da frequência): pede uma leitura imediata, sem esperar o intervalo.
- **Frequência:** 15 s (mais ao vivo e mais caro), 30 s (padrão) ou 60 s (econômico).

O chat da reunião entra na leitura com o mesmo peso das falas: links, perguntas e objeções escritas também aparecem.

> O modelo só lê de novo quando há fala nova. Silêncio não gasta nada.

---

## Custo

Cada leitura manda ao modelo os últimos 10 minutos de conversa. Medido em reuniões reais:

| Modelo | Por leitura | 1 hora, a cada 30 s | Tempo de resposta |
|---|---|---|---|
| Haiku (`claude-haiku-5-5`), o padrão | cerca de US$ 0,0015 | cerca de US$ 0,19 | 7 a 10 s |
| Sonnet (`claude-sonnet-5-5`) | cerca de US$ 0,018 | cerca de US$ 2,07 | 7 a 10 s |

- A cada 15 s o custo dobra; a cada 60 s cai pela metade.
- **Na assinatura do Claude (motor `claude`)** você não paga por leitura: uma reunião de 1 hora com Haiku a cada 30 s gasta cerca de 0,3% da janela de 5 horas.
- O Haiku dá conta da leitura contínua. Use Sonnet quando a reunião for crítica e você quiser leituras mais finas.

Para trocar o modelo: `hermes plugins config copiloto` (campo "Modelo").

---

## Configurações

Abra o editor com `hermes plugins config copiloto` (ou na aba Plugins do Hermes Desktop).

| Campo | Padrão | O que é |
|---|---|---|
| Motor de análise | `claude` | `claude`, `anthropic` ou `openai` |
| Modelo | `claude-haiku-5-5` | qualquer modelo do motor escolhido |
| Frequência da leitura | `30` | segundos entre leituras |
| Postura inicial | `sugestao` | `escuta`, `analise` ou `sugestao` |
| Endereço da janela | `127.0.0.1` | veja [Abrir a janela no celular](#abrir-a-janela-no-celular) |
| Porta da janela | `0` | `0` escolhe uma porta livre |
| Perfil do Chrome do robô | `~/.local/share/hermes-meeting-copilot/perfil-google` | onde fica o login do robô |
| Navegador do robô | `chromium` | `chrome` usa o Google Chrome já instalado |
| Robô sem janela | desligado | veja [Rodar num servidor](#rodar-num-servidor-sem-tela) |
| Duração máxima | `120` | minutos |

### Motor de análise

- **`claude`** (padrão): usa o Claude Code da máquina, pela sua assinatura. Não precisa de chave.
- **`anthropic`**: usa a API da Anthropic. Cadastre a `ANTHROPIC_API_KEY` no editor de configurações do plugin.
- **`openai`**: qualquer API compatível com OpenAI. Cadastre a `COPILOTO_API_KEY`, ajuste a "URL da API" (padrão: OpenRouter) e o modelo (ex.: `anthropic/claude-haiku-5-5` no OpenRouter).

As chaves ficam no cofre do Hermes, nunca no `config.yaml` nem no Git. Veja o `.env.example`.

### Abrir a janela no celular

Por padrão a janela só abre no próprio computador. Para abrir no celular:

1. Instale a [Tailscale](https://tailscale.com) no computador e no celular.
2. Em "Endereço da janela", coloque o IP da Tailscale do computador (começa com `100.`).
3. O link que o agente devolve já sai com esse endereço e com um **token secreto**. Sem o token, a janela responde "não achei".

Não use `0.0.0.0` em rede pública: qualquer um na rede chegaria na porta, mesmo que o token proteja as leituras.

### Rodar num servidor sem tela

O Meet desconfia de navegador sem janela (headless). Num servidor (VPS), instale o Xvfb, um monitor virtual:

```bash
sudo apt-get install -y xvfb
```

Com o Xvfb instalado e sem tela no servidor, o plugin usa `xvfb-run` sozinho. Deixe "Robô sem janela" desligado.

O login Google do robô precisa de uma tela uma vez. Faça o login no seu computador e copie a pasta `perfil-google` para o servidor, ou rode `hermes copiloto login` com acesso gráfico remoto.

---

## Testar sem reunião

Dá para ver a janela funcionando com uma reunião de exemplo, sem Meet:

```bash
cd ~/.hermes/plugins/copiloto
mkdir -p /tmp/teste-copiloto
python3 exemplos/simular.py exemplos/reuniao_exemplo.jsonl /tmp/teste-copiloto/eventos.jsonl 0.2
python3 janela/ao_vivo.py /tmp/teste-copiloto --modelo claude-haiku-5-5
```

Abra o link que aparece (`janela: http://localhost:.../`). Em cerca de 10 s surge a primeira leitura.

---

## Problemas comuns

| O que aparece | O que fazer |
|---|---|
| `O ambiente do robô não está instalado` | rode `scripts/instalar.sh` |
| status `erro` e log `LOGIN PEDIDO` | rode `hermes copiloto login` de novo |
| status `negado` e log `SALA RECUSOU O ROBÔ` | confira o link; a reunião pode ter acabado ou só aceitar convidados da organização. Convide o e-mail do robô no evento do Google Agenda |
| fica em "Pedindo para entrar" | ninguém admitiu. O robô desiste depois de 10 minutos |
| entra mas não aparece fala | as legendas do Meet precisam estar disponíveis no idioma da reunião. Veja os prints `1-legendas.png` na pasta da sessão |
| janela mostra erro do modelo | motor `claude`: rode `claude` no terminal e confira o login. Outros motores: confira a chave |
| nomes trocados na transcrição | é a legenda automática do Meet; o modelo é instruído a considerar isso |

---

## Como funciona por dentro

```
Agente do Hermes ──copiloto_iniciar──► plugin (__init__.py)
                                         │
              ┌──────────────────────────┴───────────────────────────┐
              ▼                                                      ▼
 captura/capturar.py (robô, Playwright)              janela/ao_vivo.py (motor + janela HTTP)
 entra no Meet, liga legendas,                       lê eventos.jsonl + chat.txt a cada N s,
 grava eventos.jsonl, chat.txt, status.json  ──►     pergunta ao modelo e serve a janela
```

- Os dois processos rodam separados do Hermes. Se a conversa com o agente acabar, a reunião continua.
- A janela se desliga sozinha 30 minutos depois que a reunião acaba.
- O robô usa um ambiente Python próprio, separado do Hermes. Uma atualização do Hermes não quebra o robô, e vice-versa.

Estrutura:

```
plugin.yaml            manifesto do plugin
__init__.py            ferramentas e comando "hermes copiloto"
captura/
  capturar.py          robô do Meet (legendas e chat)
  chat_meet.py         leitor do chat do Meet
  login_google.py      login Google do robô
janela/
  ao_vivo.py           motor de análise e servidor da janela
  janela_viva.html     a janela
  janela.css, hermes-logo.png
exemplos/
  reuniao_exemplo.jsonl  reunião fictícia para teste
  simular.py           reproduz o exemplo como se fosse ao vivo
scripts/
  instalar.sh          prepara o ambiente do robô
requirements.txt       dependências do robô
.env.example           variáveis opcionais
```

---

## Privacidade e boas práticas

- Avise os participantes de que a reunião está sendo transcrita por um assistente.
- As transcrições ficam só no seu computador, em `~/.hermes/plugin-data/copiloto/`. O texto vai para o modelo que você escolheu.
- O robô nunca fala, nunca liga câmera e não clica em nada além de entrar, ligar legendas, abrir o chat e sair.
