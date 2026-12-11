"""Reproduz um eventos.jsonl como se fosse ao vivo (ts = agora). Uso: simular.py <entrada.jsonl> <saida.jsonl> [intervalo_s]"""
import sys, json, time
ent, sai = sys.argv[1], sys.argv[2]; dt = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
with open(sai, "a", buffering=1) as f:
    for l in open(ent):
        e = json.loads(l); e["ts"] = round(time.time(), 3); f.write(json.dumps(e, ensure_ascii=False) + "\n"); time.sleep(dt)
