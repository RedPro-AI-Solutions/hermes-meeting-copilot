"""Hermes Meeting Copilot: motor de análise + janela ao vivo.

Lê a conversa da reunião que a captura grava na pasta da sessão:
  <pasta>/eventos.jsonl   trechos de legenda (um JSON por linha)
  <pasta>/chat.txt        mensagens do chat do Meet ("[HH:MM:SS] Nome: texto")
  <pasta>/status.json     fase da captura (espera, admitido, gravando, fim, erro, negado)
A cada N segundos (só se houve fala nova) pede uma leitura ao modelo e serve a janela em
http://<host>:<porta>/<token>/ .

Motores de análise (--motor):
  claude     usa o Claude Code instalado na máquina (`claude -p`), pela sua assinatura. Sem chave.
  anthropic  usa a API da Anthropic. Precisa de ANTHROPIC_API_KEY no ambiente.
  openai     qualquer API compatível com OpenAI (OpenRouter, OpenAI, Groq...). Precisa de COPILOTO_API_KEY
             e de --base-url.

Uso direto (sem o Hermes):
  python ao_vivo.py <pasta> [--porta 8791] [--token xyz] [--host 127.0.0.1] [--intervalo 30]
                    [--modo escuta|analise|sugestao] [--motor claude] [--modelo claude-sonnet-5-5]
"""
import argparse, json, subprocess, threading, time, hashlib, re, os, secrets, unicodedata, urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

AQUI = Path(__file__).resolve().parent
ap = argparse.ArgumentParser()
ap.add_argument("pasta")
ap.add_argument("--porta", type=int, default=8791)
ap.add_argument("--host", default="127.0.0.1", help="127.0.0.1 = só este computador; 0.0.0.0 ou o IP da Tailscale para abrir no celular")
ap.add_argument("--token", default="", help="segredo que vai no link da janela (gerado sozinho se vazio)")
ap.add_argument("--intervalo", type=float, default=30)
ap.add_argument("--janela-min", type=float, default=10, help="minutos de conversa que entram em cada leitura")
ap.add_argument("--motor", default="claude", choices=("claude", "anthropic", "openai"))
ap.add_argument("--modelo", default="claude-sonnet-5-5")
ap.add_argument("--base-url", default="https://openrouter.ai/api/v1", help="só para o motor openai")
ap.add_argument("--modo", default="sugestao", choices=("escuta", "analise", "sugestao"))
ap.add_argument("--fechar-apos-fim-min", type=float, default=30, help="a janela fica no ar esse tempo depois que a reunião acaba")
a = ap.parse_args()
PASTA = Path(a.pasta)
TOKEN = a.token or secrets.token_urlsafe(18)
EST = {"analisando": False, "ultima": None, "erro": None, "n_falas": 0, "n_chat": 0, "modo": a.modo,
       "intervalo": a.intervalo, "duracao_s": None, "inicio": time.time()}
ANALISES = {}; HASHES = {}   # uma leitura e um hash por modo
LOCK = threading.Lock(); FORCAR = threading.Event()
N_PERGUNTAS = 6   # o modelo gera 6 perguntas; a janela mostra 3 e guarda o resto como reserva
BRIEFING = {"texto": "", "v": 0}   # instrução de foco do usuário (vale para a sessão e para quem abrir a janela)
DESCARTES = []     # [{"modo", "texto", "k"}]: itens que o usuário descartou nesta sessão (não voltam)
GER = [0]          # sobe a cada leitura pedida (analisar, modo, briefing): evita guardar hash de leitura velha


def norm(t):
    """Mesma normalização do front (função norm em janela_viva.html)."""
    t = unicodedata.normalize("NFD", str(t or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in t if not unicodedata.combining(c))).strip()


def parecido(k, d):
    """Igual ou muito parecido (sobreposição de palavras >= 70%) com um descartado."""
    if not k or not d: return False
    if k == d: return True
    x, y = set(k.split()), set(d.split())
    return len(x) >= 3 and len(y) >= 3 and len(x & y) / len(x | y) >= 0.7


def descartado(txt):
    k = norm(txt)
    return any(parecido(k, d["k"]) for d in DESCARTES)


def texto_do_item(x):
    if isinstance(x, dict): return x.get("texto") or x.get("o_que") or ""
    return x


def filtra(r):
    """Tira de uma leitura tudo o que o usuário já descartou."""
    if not r or not DESCARTES: return r
    return {k: ([x for x in v if not descartado(texto_do_item(x))] if isinstance(v, list) else v) for k, v in r.items()}


def falas():
    """Estado atual de cada bloco de legenda (o Meet reescreve o fim): última versão por id, em ordem."""
    f = PASTA / "eventos.jsonl"
    if not f.exists(): return []
    por = {}; ordem = []
    for l in f.read_text(errors="replace").splitlines():
        try: e = json.loads(l)
        except Exception: continue
        if e.get("tipo") == "chat": continue   # chat simulado vai por chat()
        i = e["id"]
        if i not in por: ordem.append(i)
        por[i] = e
    return [por[i] for i in ordem]


RE_CHAT = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]\s*([^:]+?):\s*(.*\S)\s*$")


def chat():
    """Mensagens do chat do Meet: <pasta>/chat.txt mais eventos {"tipo": "chat"} do eventos.jsonl (simulação)."""
    msgs = []; agora = time.time(); hoje = time.localtime(agora)
    f = PASTA / "chat.txt"
    if f.exists():
        try: linhas = f.read_text(errors="replace").splitlines()
        except Exception: linhas = []
        for l in linhas:
            m = RE_CHAT.match(l)
            if not m: continue
            h, mi, se = int(m[1]), int(m[2]), int(m[3])
            ts = time.mktime((hoje.tm_year, hoje.tm_mon, hoje.tm_mday, h, mi, se, 0, 0, -1))
            if ts > agora + 3600: ts -= 86400   # virou o dia no meio da reunião
            msgs.append({"ts": ts, "falante": m[4], "texto": m[5]})
    j = PASTA / "eventos.jsonl"
    if j.exists():
        for l in j.read_text(errors="replace").splitlines():
            try: e = json.loads(l)
            except Exception: continue
            if e.get("tipo") == "chat": msgs.append({"ts": e["ts"], "falante": e["falante"], "texto": e["texto"]})
    return sorted(msgs, key=lambda m: m["ts"])


def transcricao(fs, cs=()):
    """Falas e mensagens do chat juntas, em ordem de hora; o chat leva a marca "(chat)"."""
    itens = [(e["ts"], f"{e['falante']}: {e['texto']}") for e in fs] + [(c["ts"], f"(chat) {c['falante']}: {c['texto']}") for c in cs]
    if not itens: return ""
    itens.sort(key=lambda x: x[0])
    corte = itens[-1][0] - a.janela_min * 60
    return "\n".join(f"[{time.strftime('%H:%M:%S', time.localtime(ts))}] {x}" for ts, x in itens if ts >= corte)


MODOS = ("escuta", "analise", "sugestao")
BASE = """Você é o Hermes Meeting Copilot, no modo "{nome}": {papel}
Abaixo, a transcrição ao vivo (legenda automática do Meet, pode ter erros) dos últimos {min} min. As linhas marcadas com "(chat)" são mensagens escritas no chat da reunião (não faladas): considere-as parte da conversa, com o mesmo peso das falas (perguntas, links, objeções e decisões ditas por escrito). Responda SOMENTE com um JSON, sem texto fora dele, neste formato:
{formato}
Listas vazias quando não houver nada. Português do Brasil, frases curtas, sem travessão longo. Só cite o que está na transcrição, sem inventar. Sempre informe o falante (ou quem escreveu, no chat) no campo "quem", com o nome que aparece na transcrição; o campo "texto" NÃO repete o nome.
{extra}
{briefing}{descartes}Leitura anterior deste modo (mantenha o que ainda vale e acrescente o novo): {anterior}

TRANSCRIÇÃO:
{t}
"""
MODO_CFG = {
 "escuta": dict(nome="Escuta", papel="você só anota o que está ouvindo, sem julgar, sem criticar e sem sugerir nada.",
  formato='{"resumo": "2 a 4 frases do que está sendo discutido agora",\n "apontamentos": [{"quem": "falante", "texto": "o que a pessoa disse, em uma frase curta"}],\n "temas": ["temas que surgiram, 1 a 3 palavras cada"]}',
  extra="Até 10 apontamentos, os mais recentes por último. Nada de opinião."),
 "analise": dict(nome="Análise", papel="você faz a análise crítica do que é dito, com rigor e sem inventar.",
  formato='{"resumo": "2 a 4 frases do que está sendo discutido agora",\n "alertas": [{"tipo": "Contradição|Número sem fonte|Promessa sem prazo|Afirmação sem base", "quem": "falante", "texto": "..."}],\n "observacoes": [{"quem": "falante", "texto": "observação crítica sobre o que ESSA pessoa falou"}]}',
  extra="Alertas: contradições (inclusive entre falas de pessoas diferentes), números sem fonte e promessas sem prazo. Observações: pelo menos uma por pessoa que falou, sempre citando o falante."),
 "sugestao": dict(nome="Sugestão", papel="você ajuda quem está na reunião a conduzir a conversa.",
  formato='{"resumo": "2 a 4 frases do que está sendo discutido agora",\n "perguntas": ["até {np} perguntas úteis que o usuário poderia fazer agora, da mais importante para a menos"],\n "encaminhamentos": [{"o_que": "próximo passo", "quem": "responsável ou não definido", "prazo": "... ou não definido"}],\n "direcionamentos": ["até 3 sugestões de para onde levar a conversa agora"]}',
  extra="Perguntas: sempre traga perguntas NOVAS, diferentes das da leitura anterior e das descartadas, cada uma curta e dita em voz alta. Encaminhamentos: só próximos passos que a conversa já indica, com responsável e prazo quando citados. Direcionamentos: para onde levar a conversa (tema a aprofundar, ponto a fechar, assunto a retomar)."),
}


def bloco_briefing():
    b = BRIEFING["texto"].strip()
    if not b: return ""
    return ("INSTRUÇÃO PRIORITÁRIA DO USUÁRIO (foco da análise). Priorize isto em tudo o que produzir, mas mantenha exatamente o formato JSON pedido acima, "
            "sem texto fora dele:\n<<<\n" + b + "\n>>>\n")


def bloco_descartes():
    if not DESCARTES: return ""
    return ("O usuário descartou estes itens; não repita nem proponha nada parecido; ajuste o rumo das sugestões a isso:\n"
            + "\n".join("- " + d["texto"] for d in DESCARTES[-40:]) + "\n")


def _post_json(url, corpo, cab):
    req = urllib.request.Request(url, data=json.dumps(corpo).encode(), headers={"Content-Type": "application/json", **cab})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode())


def perguntar_modelo(p):
    """Manda o prompt ao motor escolhido e devolve o texto da resposta."""
    if a.motor == "claude":
        r = subprocess.run(["claude", "-p", "--model", a.modelo, "--output-format", "json", "--tools", ""],
                           input=p, capture_output=True, text=True, timeout=180, cwd=str(PASTA))
        if r.returncode != 0: raise RuntimeError((r.stderr or r.stdout)[:300])
        return json.loads(r.stdout).get("result", "")
    if a.motor == "anthropic":
        chave = os.environ.get("ANTHROPIC_API_KEY")
        if not chave: raise RuntimeError("falta ANTHROPIC_API_KEY")
        out = _post_json("https://api.anthropic.com/v1/messages",
                         {"model": a.modelo, "max_tokens": 4000, "messages": [{"role": "user", "content": p}]},
                         {"x-api-key": chave, "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
    chave = os.environ.get("COPILOTO_API_KEY")
    if not chave: raise RuntimeError("falta COPILOTO_API_KEY")
    out = _post_json(a.base_url.rstrip("/") + "/chat/completions",
                     {"model": a.modelo, "messages": [{"role": "user", "content": p}]},
                     {"Authorization": "Bearer " + chave})
    return out["choices"][0]["message"]["content"] or ""


def analisar(t, modo):
    ant = json.dumps({k: v for k, v in (filtra(ANALISES.get(modo)) or {}).items() if k != "resumo"}, ensure_ascii=False) if ANALISES.get(modo) else "nenhuma"
    cfg = {k: v.replace("{np}", str(N_PERGUNTAS)) for k, v in MODO_CFG[modo].items()}
    p = BASE.format(min=int(a.janela_min), anterior=ant, t=t, briefing=bloco_briefing(), descartes=bloco_descartes(), **cfg)
    txt = perguntar_modelo(p)
    m = re.search(r"\{.*\}", txt, re.S)
    if not m: raise RuntimeError("resposta sem JSON: " + txt[:200])
    return json.loads(m.group(0))


def laco():
    prox = 0
    while True:
        FORCAR.wait(1)
        forcado = FORCAR.is_set(); FORCAR.clear()
        if not forcado and time.time() < prox: continue
        fs = falas(); cs = chat(); EST["n_falas"] = len(fs); EST["n_chat"] = len(cs)
        t = transcricao(fs, cs)
        if not t: continue
        modo = EST["modo"]
        h = hashlib.sha1(t.encode()).hexdigest()
        if h == HASHES.get(modo): prox = time.time() + 2; continue   # sem fala nova: não reanalisa
        EST["analisando"] = True; t0 = time.time(); g = GER[0]; bv = BRIEFING["v"]
        try:
            r = analisar(t, modo); r["modo"] = modo; r["briefing_v"] = bv
            if bv != BRIEFING["v"]: EST["analisando"] = False; continue   # briefing mudou durante a leitura: relê já
            r = filtra(r)
            with LOCK:
                ANALISES[modo] = r
                if g == GER[0]: HASHES[modo] = h   # se pediram outra leitura no meio, o hash não vale
                EST.update(ultima=time.time(), erro=None, duracao_s=round(time.time() - t0, 1))
            (PASTA / "analise.json").write_text(json.dumps(r, ensure_ascii=False, indent=1))
            with open(PASTA / "analises.jsonl", "a") as f:
                f.write(json.dumps({"ts": time.time(), **r}, ensure_ascii=False) + "\n")
        except Exception as ex:
            EST["erro"] = str(ex)[:300]
        EST["analisando"] = False
        prox = time.time() + EST["intervalo"]


def status():
    try: return json.loads((PASTA / "status.json").read_text())
    except Exception: return {}


def vigia_fim():
    """Desliga a janela um tempo depois que a reunião acaba (ou se a captura deu erro)."""
    fim_desde = None
    while True:
        time.sleep(10)
        fase = status().get("fase")
        if fase in ("fim", "erro", "negado") or (PASTA / "PARAR").exists():
            fim_desde = fim_desde or time.time()
            if time.time() - fim_desde > a.fechar_apos_fim_min * 60: os._exit(0)
        else:
            fim_desde = None


def estado_json():
    fs = falas(); cs = chat(); s = status()
    ult = fs[-1] if fs else None
    return {**EST, "analise": ANALISES.get(EST["modo"]), "briefing": BRIEFING["texto"], "briefing_v": BRIEFING["v"],
            "descartados": [{"modo": d["modo"], "texto": d["texto"]} for d in DESCARTES], "n_falas": len(fs), "n_chat": len(cs),
            "fase": s.get("fase", "desconhecida"),
            "ultima_fala": ult and {"falante": ult["falante"], "texto": ult["texto"][-160:], "ts": ult["ts"]},
            "reuniao": (PASTA / "url.txt").read_text().strip() if (PASTA / "url.txt").exists() else "", "agora": time.time()}


ARQS = {"": ("janela_viva.html", "text/html; charset=utf-8"), "index.html": ("janela_viva.html", "text/html; charset=utf-8"),
        "janela.css": ("janela.css", "text/css; charset=utf-8"), "hermes-logo.png": ("hermes-logo.png", "image/png")}


class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass

    def _send(self, code, body, ct, extra=None):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code); self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store"); self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def _rota(self):
        """Tudo fica atrás de /<token>/. Devolve a rota depois do token, ou None se o token não bate."""
        p = self.path.split("?")[0]
        pref = "/" + TOKEN
        if p == pref: return ""   # sem barra final: redireciona
        if not p.startswith(pref + "/"): return None
        return p[len(pref) + 1:]

    def do_GET(self):
        r = self._rota()
        if r is None: return self._send(404, "nao achei", "text/plain")
        if self.path.split("?")[0] == "/" + TOKEN:
            return self._send(302, "", "text/plain", {"Location": "/" + TOKEN + "/"})
        if r in ARQS:
            nome, ct = ARQS[r]
            return self._send(200, (AQUI / nome).read_bytes(), ct)
        if r == "estado": return self._send(200, json.dumps(estado_json(), ensure_ascii=False), "application/json")
        self._send(404, "nao achei", "text/plain")

    def do_POST(self):
        r = self._rota()
        if r is None: return self._send(404, "nao achei", "text/plain")
        n = int(self.headers.get("Content-Length") or 0); corpo = self.rfile.read(min(n, 20000)).decode(errors="replace") if n else ""
        try: j = json.loads(corpo) if corpo else {}
        except Exception: j = {}
        if r == "analisar": GER[0] += 1; HASHES.pop(EST["modo"], None); FORCAR.set()
        elif r == "modo":
            m = j.get("modo")
            if m in MODOS and m != EST["modo"]:
                EST["modo"] = m; GER[0] += 1; HASHES.pop(m, None); FORCAR.set()   # analisa já, sem esperar o intervalo
        elif r == "descartar":
            txt = str(j.get("texto") or "").strip()[:400]; k = norm(txt)
            if k and not any(d["k"] == k for d in DESCARTES):
                with LOCK:
                    DESCARTES.append({"modo": j.get("modo") if j.get("modo") in MODOS else EST["modo"], "texto": txt, "k": k})
                    del DESCARTES[:-200]
                    for m in list(ANALISES): ANALISES[m] = filtra(ANALISES[m])
        elif r == "briefing":
            t = str(j.get("texto") or "").strip()[:800]
            if t != BRIEFING["texto"]:
                BRIEFING["texto"] = t; BRIEFING["v"] += 1; GER[0] += 1
                HASHES.clear(); FORCAR.set()   # leitura imediata, em qualquer modo
        elif r == "intervalo":
            try: EST["intervalo"] = min(max(float(j.get("s", 30)), 10.0), 600.0)
            except (TypeError, ValueError): pass
        else:
            return self._send(404, "nao achei", "text/plain")
        self._send(200, "{}", "application/json")


if __name__ == "__main__":
    PASTA.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=laco, daemon=True).start()
    threading.Thread(target=vigia_fim, daemon=True).start()
    srv = ThreadingHTTPServer((a.host, a.porta), H)
    porta = srv.server_address[1]
    host = "localhost" if a.host in ("127.0.0.1", "0.0.0.0") else a.host
    link = f"http://{host}:{porta}/{TOKEN}/"
    (PASTA / "janela.json").write_text(json.dumps({"link": link, "porta": porta, "token": TOKEN, "pid": os.getpid()}))
    print(f"janela: {link}", flush=True)
    srv.serve_forever()
