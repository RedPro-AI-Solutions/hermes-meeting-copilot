#!/usr/bin/env bash
# Prepara o ambiente do robô do Hermes Meeting Copilot (rode uma vez, e de novo depois de atualizar).
# Cria um venv próprio, instala o Playwright e baixa o Chromium. Não mexe no Python do Hermes.
set -euo pipefail
AQUI="$(cd "$(dirname "$0")/.." && pwd)"
VENV="${COPILOTO_VENV:-$HOME/.local/share/hermes-meeting-copilot/venv}"
PY="${PYTHON:-python3}"

echo "1/4 Conferindo o Python..."
"$PY" -c 'import sys; assert sys.version_info >= (3, 10), "precisa de Python 3.10 ou mais novo"; print("   Python", sys.version.split()[0])'

echo "2/4 Criando o ambiente do robô em $VENV ..."
mkdir -p "$(dirname "$VENV")"
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q -r "$AQUI/requirements.txt"

echo "3/4 Baixando o navegador do robô (Chromium)..."
if [ "$(uname)" = "Linux" ] && command -v apt-get >/dev/null 2>&1 && [ "$(id -u)" = "0" ]; then
  "$VENV/bin/python" -m playwright install --with-deps chromium
else
  "$VENV/bin/python" -m playwright install chromium
fi

echo "4/4 Conferindo o motor de análise..."
if command -v claude >/dev/null 2>&1; then
  echo "   Claude Code encontrado: o motor padrão (claude) vai funcionar."
else
  echo "   Claude Code NÃO encontrado. Instale o Claude Code, ou use o motor anthropic/openai com chave (veja o README)."
fi

echo
echo "Pronto. Próximo passo: faça o login Google do robô"
echo "   hermes copiloto login"
echo "   (ou: $VENV/bin/python $AQUI/captura/login_google.py)"
