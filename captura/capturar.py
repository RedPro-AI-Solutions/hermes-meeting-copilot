"""Robô do Hermes Meeting Copilot: entra numa reunião do Google Meet e grava legendas e chat.

Abre o Chrome (Playwright) com o perfil persistente da conta Google do robô, entra na sala, liga as legendas
e grava na pasta da sessão:
  eventos.jsonl    cada mudança de legenda: {seq, ts, falante, texto, final, id}
  transcricao.txt  a transcrição limpa, uma linha por bloco de fala
  chat.txt         mensagens do chat do Meet ("[HH:MM:SS] Nome: texto")
  status.json      fase: espera | admitido | gravando | fim | erro | negado
  estado.json, bot.log e prints *.png para diagnóstico

Para parar: crie o arquivo <pasta>/PARAR, mande SIGTERM, ou simplesmente encerre a reunião.

Uso: python capturar.py <url-do-meet> <pasta> [--max-min 120] [--perfil ...] [--headless]
Antes da primeira vez, faça o login Google do robô: python login_google.py
"""
import argparse, json, re, signal, sys, time, os
from pathlib import Path
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chat_meet import ChatMeet

PERFIL_PADRAO = os.path.expanduser(os.environ.get("COPILOTO_PERFIL", "~/.local/share/hermes-meeting-copilot/perfil-google"))
ap = argparse.ArgumentParser()
ap.add_argument("url"); ap.add_argument("out")
ap.add_argument("--max-min", type=float, default=120, help="tempo máximo dentro da reunião")
ap.add_argument("--perfil", default=PERFIL_PADRAO, help="pasta do perfil do Chrome com a conta Google do robô")
ap.add_argument("--final-seg", type=float, default=2.5, help="segundos sem mudar o bloco para marcá-lo como final")
ap.add_argument("--canal", default=os.environ.get("COPILOTO_CANAL", "chromium"),
                help="chromium (o que o instalador baixa) ou chrome (o Google Chrome instalado na máquina)")
ap.add_argument("--headless", action="store_true", help="sem janela. Em servidor, prefira xvfb-run: o Meet desconfia de navegador headless")
ap.add_argument("--nome-robo", default="Copiloto", help="nome usado nas mensagens de chat da própria conta do robô")
ap.add_argument("--espera-min", type=float, default=10, help="minutos esperando alguém admitir o robô na sala")
ap.add_argument("--sem-chat", action="store_true", help="não abre nem lê o chat do Meet")
a = ap.parse_args()
if not re.fullmatch(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}(\?.*)?", a.url):
    sys.exit("URL do Meet inválida (formato: https://meet.google.com/abc-defg-hij)")
OUT = Path(a.out); OUT.mkdir(parents=True, exist_ok=True)
PARAR = {"v": False}
for s in (signal.SIGTERM, signal.SIGINT):
    signal.signal(s, lambda *_: PARAR.__setitem__("v", True))


def log(*m):
    line = time.strftime("%H:%M:%S ") + " ".join(map(str, m))
    print(line, flush=True)
    with open(OUT / "bot.log", "a") as f: f.write(line + "\n")


def estado(**kw):
    kw |= {"atualizado": time.strftime("%H:%M:%S")}
    (OUT / "estado.json").write_text(json.dumps(kw, ensure_ascii=False, indent=1))
    mapa = {"espera": "espera", "na-reuniao": "admitido", "gravando": "gravando", "terminou": "fim", "fora-da-sala": "fim",
            "erro": "erro", "negado": "negado", "login-pedido": "erro"}
    if kw.get("fase") in mapa:
        (OUT / "status.json").write_text(json.dumps({"fase": mapa[kw["fase"]], "t": time.time(), "detalhe": kw.get("fase")}))


# Observer dentro da página: a cada mudança na região de legendas manda o estado dos blocos via binding.
JS_OBS = r"""
() => {
  if (window.__obs) return true;
  const LER = () => {
    const reg = document.querySelector('[role="region"][aria-label*="egenda" i], [role="region"][aria-label*="aption" i]');
    if (!reg) return null;
    window.__jn = window.__jn || 0;
    const out = [];
    for (const img of reg.querySelectorAll('img')) {
      let b = img.parentElement;
      while (b && b !== reg && b.parentElement !== reg) b = b.parentElement;
      if (!b || b === reg) continue;
      const nomeEl = b.querySelector('span');
      const nome = nomeEl ? nomeEl.innerText.trim() : '?';
      const divs = [...b.children].filter(d => !d.contains(img));
      const txt = divs.map(d => d.innerText).join(' ').replace(/\s+/g, ' ').trim();
      if (!b.dataset.jn) b.dataset.jn = String(++window.__jn);
      out.push({id: b.dataset.jn, falante: nome, texto: txt});
    }
    return out;
  };
  window.__ler = LER;
  let ult = '', agendado = false;
  const empurra = () => {
    agendado = false;
    const r = LER(); if (!r) return;
    const s = JSON.stringify(r); if (s === ult) return; ult = s;
    window.__cap(JSON.stringify({t: Date.now() / 1000, blocos: r}));
  };
  const ob = new MutationObserver(() => { if (!agendado) { agendado = true; setTimeout(empurra, 0); } });
  ob.observe(document.body, {subtree: true, childList: true, characterData: true});
  window.__obs = ob;
  return true;
}
"""


def clica_aria(pg, padrao):
    for b in pg.locator("button[aria-label]").all():
        try:
            if b.is_visible() and re.search(padrao, b.get_attribute("aria-label") or "", re.I):
                rot = b.get_attribute("aria-label"); b.click(timeout=3000); return rot
        except Exception:
            pass
    return None


def texto(pg):
    try: return pg.evaluate("document.body ? document.body.innerText : ''")
    except Exception: return ""


def na_chamada(pg):
    if re.search(r"Aguarde até que|Pedindo para participar|Asking to join|Please wait until", texto(pg)): return False
    return bool(pg.locator('button[aria-label*="Sair da chamada" i], button[aria-label*="Leave call" i]').count()) \
        and bool(pg.locator('button[aria-label*="legenda" i], button[aria-label*="caption" i]').count())


blocos = {}   # id -> dict(hora, falante, texto, ultimo_t, final)
ordem = []
seq = [0]
fev = open(OUT / "eventos.jsonl", "a", buffering=1)


def emite(t, b, i, final):
    seq[0] += 1
    ev = {"seq": seq[0], "ts": round(t, 3), "falante": b["falante"], "texto": b["texto"], "final": final, "id": i}
    fev.write(json.dumps(ev, ensure_ascii=False) + "\n")


def grava_transcricao():
    with open(OUT / "transcricao.txt", "w") as f:
        for i in ordem:
            b = blocos[i]; f.write(f"[{b['hora']}] {b['falante']}: {b['texto']}\n")


def on_cap(src, payload):
    d = json.loads(payload); t = d["t"]; mudou = False
    for c in d["blocos"]:
        i = c["id"]
        if not c["texto"]: continue
        if i not in blocos:
            blocos[i] = {"hora": time.strftime("%H:%M:%S", time.localtime(t)), "falante": c["falante"], "texto": c["texto"], "ultimo_t": t, "final": False}
            ordem.append(i); emite(t, blocos[i], i, False); mudou = True
        else:
            b = blocos[i]
            if c["texto"] != b["texto"] or c["falante"] != b["falante"]:
                b["texto"], b["falante"], b["ultimo_t"], b["final"] = c["texto"], c["falante"], t, False
                emite(t, b, i, False); mudou = True
    if mudou: grava_transcricao()


def fecha_finais(agora):
    for i in ordem:
        b = blocos[i]
        if not b["final"] and agora - b["ultimo_t"] >= a.final_seg:
            b["final"] = True; emite(b["ultimo_t"] + a.final_seg, b, i, True)


# Microfone e câmera falsos: o robô só escuta (legendas), nunca fala nem aparece.
args = ["--disable-blink-features=AutomationControlled", "--autoplay-policy=no-user-gesture-required",
        "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"]

with sync_playwright() as p:
    Path(a.perfil).mkdir(parents=True, exist_ok=True)
    for f in Path(a.perfil).glob("Singleton*"): f.unlink(missing_ok=True)   # trava de uma sessão anterior que caiu
    ctx = p.chromium.launch_persistent_context(
        a.perfil, channel=None if a.canal == "chromium" else a.canal, headless=a.headless, locale="pt-BR",
        viewport={"width": 1280, "height": 800}, permissions=["microphone", "camera"],
        ignore_default_args=["--mute-audio", "--enable-automation"], args=args)
    ctx.expose_binding("__cap", on_cap)
    pg = ctx.pages[0] if ctx.pages else ctx.new_page()
    pg.goto(a.url, wait_until="domcontentloaded", timeout=60000)
    estado(fase="tela-de-entrada")
    RECUSA = r"Não é possível participar|You can't join this|Check your meeting code|Verifique o código"
    for _ in range(40):
        if pg.locator('button[aria-label*="microfone" i], button[aria-label*="microphone" i]').count(): break
        if re.search(RECUSA, texto(pg), re.I) or re.search(r"accounts\.google\.com|signin", pg.url): break
        time.sleep(1)
    time.sleep(2)
    log("url:", pg.url)
    if re.search(r"accounts\.google\.com|signin", pg.url):
        pg.screenshot(path=str(OUT / "erro-login.png")); estado(fase="login-pedido")
        log("LOGIN PEDIDO: rode `hermes copiloto login` (ou scripts/login_google.py) e entre na conta Google do robô"); sys.exit(6)
    (OUT / "url.txt").write_text(pg.url)
    log("mic:", clica_aria(pg, r"^(Desativar microfone|Turn off microphone)"))
    log("cam:", clica_aria(pg, r"^(Desativar câmera|Turn off camera)"))
    pg.screenshot(path=str(OUT / "0-entrada.png"))
    entrou = None
    for _ in range(30):
        for bt in pg.get_by_role("button").all():
            try:
                t = (bt.inner_text() or "").strip()
                if bt.is_visible() and re.fullmatch(r"(Participar agora|Participar mesmo assim|Pedir para participar|Join now|Join anyway|Ask to join)", t):
                    bt.click(); entrou = t; break
            except Exception: pass
        if entrou: break
        if re.search(RECUSA, texto(pg), re.I):
            pg.screenshot(path=str(OUT / "erro-sala.png")); log("SALA RECUSOU O ROBÔ (link errado, reunião encerrada ou só para convidados)")
            estado(fase="negado", motivo="sala-recusou"); sys.exit(4)
        time.sleep(1)
    log("botão:", entrou)
    if not entrou:
        pg.screenshot(path=str(OUT / "erro-entrada.png")); estado(fase="erro", motivo="sem-botao-de-entrar"); sys.exit(3)
    estado(fase="espera", botao=entrou)
    limite_espera = time.time() + a.espera_min * 60
    admitido = False
    while time.time() < limite_espera and not PARAR["v"]:
        if na_chamada(pg): admitido = True; break
        if re.search(r"Insira o código|Voltando à tela inicial|Enter a code|Returning to home", texto(pg), re.I) and not na_chamada(pg):
            pg.screenshot(path=str(OUT / "erro-negado.png")); log("RECUSADO NA ESPERA (pedido negado ou expirado)"); estado(fase="negado"); sys.exit(4)
        if re.search(r"Você não pode participar|Seu pedido (foi )?negado|You can't join|denied your request|foi removido", texto(pg), re.I):
            pg.screenshot(path=str(OUT / "erro-negado.png")); log("PEDIDO NEGADO"); estado(fase="negado"); sys.exit(4)
        if (OUT / "PARAR").exists(): break
        time.sleep(2)
    if not admitido:
        pg.screenshot(path=str(OUT / "erro-espera.png")); log("NÃO ADMITIDO no prazo"); estado(fase="erro", motivo="nao-admitido"); sys.exit(5)
    log("dentro da reunião"); estado(fase="na-reuniao", url=pg.url, entrou_as=time.time())
    (OUT / "url.txt").write_text(pg.url)
    time.sleep(4)
    for _ in range(3): clica_aria(pg, r"^(Fechar|Close|Entendi|Got it|Dispensar)$")
    leg = clica_aria(pg, r"^(Ativar legendas|Turn on captions)")
    log("legendas:", leg)
    if not leg:
        rots = [b.get_attribute("aria-label") for b in pg.locator("button[aria-label]").all()]
        if not any(re.search(r"Desativar legendas|Turn off captions", r or "", re.I) for r in rots):
            pg.keyboard.press("c")   # atalho do Meet para legendas
    time.sleep(2)
    pg.screenshot(path=str(OUT / "1-legendas.png"))
    pg.evaluate(JS_OBS)
    chat = None if a.sem_chat else ChatMeet(OUT, a.nome_robo, log)
    estado(fase="gravando", url=pg.url, inicio=time.time())
    fim = time.time() + a.max_min * 60; ult_print = 0; ult_check = 0
    CODIGO = (re.search(r"[a-z]{3}-[a-z]{4}-[a-z]{3}", pg.url) or [None])[0]
    while not PARAR["v"] and time.time() < fim:
        try:
            pg.evaluate(JS_OBS)   # idempotente: religa se a página recarregou
            fecha_finais(time.time())
            if chat: chat.passo(pg)
        except Exception:
            if pg.is_closed(): break
        if (OUT / "PARAR").exists(): break
        if time.time() - ult_check > 2:
            ult_check = time.time()
            if re.search(r"Você saiu da reunião|A chamada terminou|You left the meeting|The call has ended|Retornar à tela inicial|Nenhuma reunião agendada", texto(pg)) \
               or (CODIGO and CODIGO not in (pg.url or "")):
                log("FORA DA SALA (a reunião acabou ou o robô foi removido):", pg.url); estado(fase="fora-da-sala", eventos=seq[0]); break
        if time.time() - ult_print > 120:
            pg.screenshot(path=str(OUT / "2-andamento.png")); ult_print = time.time()
        pg.wait_for_timeout(200)   # bombeia os eventos do binding
    fecha_finais(time.time() + 99)
    grava_transcricao()
    clica_aria(pg, r"^(Sair da chamada|Leave call)")
    estado(fase="terminou", eventos=seq[0], blocos=len(ordem))
    ctx.close()
