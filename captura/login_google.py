"""Login Google do robô: abre o Chrome com o perfil do robô para você entrar na conta Google UMA vez.

O login fica salvo no perfil (cookies), e o robô reaproveita nas próximas reuniões.
Use uma conta Google só para o robô (ex.: copiloto.suaempresa@gmail.com), não a sua pessoal.

Uso: python login_google.py [--perfil ~/.local/share/hermes-meeting-copilot/perfil-google]
Feche a janela do navegador quando terminar (ou aperte Enter aqui).
"""
import argparse, os, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("--perfil", default=os.path.expanduser(os.environ.get("COPILOTO_PERFIL", "~/.local/share/hermes-meeting-copilot/perfil-google")))
ap.add_argument("--canal", default=os.environ.get("COPILOTO_CANAL", "chromium"))
a = ap.parse_args()
Path(a.perfil).mkdir(parents=True, exist_ok=True)
for f in Path(a.perfil).glob("Singleton*"): f.unlink(missing_ok=True)

with sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(
        a.perfil, channel=None if a.canal == "chromium" else a.canal, headless=False, locale="pt-BR",
        ignore_default_args=["--enable-automation"], args=["--disable-blink-features=AutomationControlled"])
    pg = ctx.pages[0] if ctx.pages else ctx.new_page()
    pg.goto("https://accounts.google.com/", wait_until="domcontentloaded")
    print("Entre na conta Google do robô na janela que abriu.")
    print("Quando aparecer a página da conta, feche a janela ou aperte Enter aqui.")
    fechou = threading.Event()
    ctx.on("close", lambda *_: fechou.set())
    threading.Thread(target=lambda: (sys.stdin.readline(), fechou.set()), daemon=True).start()
    while not fechou.is_set():
        try: pg.wait_for_timeout(500)
        except Exception: break
    try:
        pg.goto("https://meet.google.com/", wait_until="domcontentloaded", timeout=30000)
        logado = "accounts.google.com" not in pg.url
        print("Login OK: o robô já pode entrar em reuniões." if logado else "Ainda sem login. Rode de novo.")
    except Exception:
        print("Janela fechada. Se o robô pedir login de novo, rode este passo outra vez.")
    try: ctx.close()
    except Exception: pass
