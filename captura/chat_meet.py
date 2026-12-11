"""Chat do Google Meet: abre o painel "Chat com todos", lê as mensagens e grava <pasta>/chat.txt em append.

Formato: uma linha por mensagem, "[HH:MM:SS] Nome: texto" (quebras de linha viram espaço, sem duplicar).
A hora vem do id da mensagem (microssegundos desde 1970); se não der, usa a hora em que foi vista.
Mensagens da própria conta (o Meet não mostra nome nelas, ou mostra "Você") saem com o nome dado em `eu`.
Uso no laço do robô: cm = ChatMeet(OUT, "Copiloto"); ... cm.passo(pg) a cada volta (ele mesmo se limita a 1 leitura a cada 2 s).
Nunca levanta exceção para o robô: erro vira linha no log e a legenda segue.
"""
import os, re, time
from pathlib import Path

JS_CHAT = r"""() => {
  const out = [];
  const vistos = new Set();
  document.querySelectorAll('div[data-message-id]').forEach(m => {
    const id = m.getAttribute('data-message-id');
    if (!id || vistos.has(id)) return;
    const t = m.querySelector('[jsname="dTKtvb"]');
    if (!t) return;
    vistos.add(id);
    let g = m.parentElement, nome = '';
    while (g && !g.querySelector('[jsname="biJjHb"]')) g = g.parentElement;
    if (g) {
      const hora = g.querySelector('[jsname="biJjHb"]');
      const cab = hora.parentElement;
      nome = [...cab.children].filter(c => c !== hora).map(c => c.innerText || '').join(' ').trim();
      if (!nome && cab.parentElement) {
        nome = [...cab.parentElement.children].filter(c => c !== cab && !c.querySelector('[data-message-id]'))
          .map(c => c.innerText || '').join(' ').trim();
      }
    }
    out.push({id, texto: t.innerText || '', nome});
  });
  return out;
}"""

JS_PAINEL_ABERTO = """() => !!document.querySelector('[role="heading"][aria-label="Mensagens na chamada"], [role="heading"][aria-label="In-call messages"]')"""
EU = re.compile(r"^(Você|You|Voce)$", re.I)


class ChatMeet:
    def __init__(self, pasta, eu="Copiloto", log=print, intervalo=2.0):
        self.arq = Path(pasta) / "chat.txt"
        self.eu, self.log, self.intervalo = eu, log, intervalo
        self.vistos = set(); self.recentes = {}; self.prox = 0; self.prox_abrir = 0; self.erros = 0
        self.debug = bool(os.environ.get("CHAT_DEBUG")); self.dump_feito = False

    def _abre(self, pg):
        if time.time() < self.prox_abrir: return
        self.prox_abrir = time.time() + 10
        try:
            if pg.evaluate(JS_PAINEL_ABERTO): return
            for b in pg.locator('button[aria-label]').all():
                r = b.get_attribute("aria-label") or ""
                if re.fullmatch(r"(Chat com todos|Chat with everyone)", r) and b.is_visible():
                    b.click(timeout=3000); self.log("chat: painel aberto"); return
        except Exception as e:
            self.log("chat: não abriu o painel:", str(e)[:120])

    @staticmethod
    def _hora(i):
        m = re.search(r"(\d{13,17})$", i or "")
        if m:
            n = int(m[1]); s = n / 1e6 if n > 1e15 else n / 1e3
            if abs(s - time.time()) < 86400 * 2: return time.strftime("%H:%M:%S", time.localtime(s))
        return time.strftime("%H:%M:%S")

    def passo(self, pg):
        if time.time() < self.prox: return 0
        self.prox = time.time() + self.intervalo
        try:
            self._abre(pg)
            msgs = pg.evaluate(JS_CHAT) or []
        except Exception as e:
            self.erros += 1
            if self.erros <= 3: self.log("chat: erro ao ler:", str(e)[:120])
            return 0
        novas = []; agora = time.time()
        if self.debug:
            with open(self.arq.with_name("chat-ids.log"), "a") as f:
                f.write(time.strftime("%H:%M:%S ") + " | ".join(f"{m['id']}={m.get('nome')!r}" for m in msgs) + "\n")
        for m in msgs:
            if m["id"] in self.vistos: continue
            # Mensagem recém-enviada aparece primeiro com id provisório e depois com o definitivo (/messages/<número>):
            # só grava o definitivo, e ainda descarta o mesmo nome+texto visto nos últimos 10 min.
            if not re.search(r"/messages/\d{13,17}$", m["id"] or ""): continue
            texto = re.sub(r"\s+", " ", m.get("texto") or "").strip()
            if not texto: continue
            self.vistos.add(m["id"])
            nome = re.sub(r"\s+", " ", m.get("nome") or "").strip().replace(":", "")
            if not nome or EU.match(nome): nome = self.eu
            k = (nome, texto)
            if agora - self.recentes.get(k, 0) < 600: continue
            self.recentes[k] = agora
            novas.append(f"[{self._hora(m['id'])}] {nome}: {texto}")
        if novas:
            with open(self.arq, "a") as f: f.write("\n".join(novas) + "\n")
        if self.debug and not self.dump_feito and any((m.get("nome") or "").strip() for m in msgs):
            # Só com CHAT_DEBUG=1: na 1ª mensagem com nome guarda o HTML do chat uma vez, para conferir o nome do remetente.
            self.dump_feito = True
            try:
                self.arq.with_name("chat-dom.html").write_text(pg.evaluate(
                    """() => { const m = document.querySelector('div[data-message-id]'); let n = m;
                    for (let i = 0; i < 8 && n && n.parentElement; i++) n = n.parentElement; return n ? n.outerHTML : '' }"""))
            except Exception: pass
        return len(novas)
