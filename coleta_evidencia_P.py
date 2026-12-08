#!/usr/bin/env python3
"""
Coleta de evidência para a nota de Probabilidade de Falha (P)
Fonte: PRs "[FIX] stock: ..." do repositório odoo/odoo (branches 17.0, 18.0, 19.0)

Uso:
    pip install requests
    export GITHUB_TOKEN=ghp_xxx      # opcional, mas recomendado (30 buscas/min em vez de 10)
    python coleta_evidencia_P.py

Saídas:
    prs_stock_raw.csv      -> todos os PRs coletados (um por linha, por branch)
    resumo_componentes.csv -> contagem por componente e nota P sugerida (1-5)
"""
import csv
import datetime as dt
import os
import re
import time
from collections import defaultdict

import requests

# ----------------------------- CONFIGURAÇÃO -----------------------------
REPO = "odoo/odoo"
BASES = ["17.0", "18.0", "19.0"]
PERIODO = ("2023-01-01", dt.date.today().isoformat())

# EDITE AQUI: use os componentes do seu Quadro 3.
# Cada componente = lista de palavras-chave procuradas no TÍTULO do PR (minúsculas).
COMPONENTES = {
    "RC01 Motor de Movimentações":   ["picking", "transfer", "receipt", "delivery", "move", "reserv", "backorder"],
    "RC02 Regras Logísticas":        ["route", "rule", "push", "pull", "mto", "procurement"],
    "RC03 Saldos e Ajustes":         ["quant", "inventory adjust", "inventory count", "stock level"],
    "RC04 Rastreabilidade e Pacotes":["lot", "serial", "package", "packaging", "traceab"],
    "RC05 Estrutura Física e Locais":["warehouse", "location", "putaway", "storage categor"],
    "RC06 Reabastecimento":          ["orderpoint", "reorder", "replenish", "min/max", "forecast"],
    "RC07 Operações Excepcionais":   ["scrap", "return"],
}

# Só PRs cujo título começa EXATAMENTE com "[FIX] stock:" (exclui stock_account etc.)
TITULO_REGEX = re.compile(r"^\[FIX\]\s+stock\s*:", re.IGNORECASE)
# ------------------------------------------------------------------------

TOKEN = os.getenv("GITHUB_TOKEN")
SESSION = requests.Session()
SESSION.headers["Accept"] = "application/vnd.github+json"
if TOKEN:
    SESSION.headers["Authorization"] = f"Bearer {TOKEN}"
PAUSA = 2.5 if TOKEN else 6.5  # respeita o limite de taxa da Search API


def buscar(q, page):
    for _ in range(5):
        r = SESSION.get(
            "https://api.github.com/search/issues",
            params={"q": q, "per_page": 100, "page": page},
            timeout=40,
        )
        time.sleep(PAUSA)
        if r.status_code == 200:
            return r.json()
        print(f"  aviso: HTTP {r.status_code}, aguardando 30s...")
        time.sleep(30)
    raise RuntimeError(f"Falha na consulta: {q}")


def coletar(base, lo, hi, saida):
    """A Search API devolve no máximo 1000 resultados por consulta;
    se passar disso, divide o intervalo de datas ao meio."""
    q = f'repo:{REPO} is:pr base:{base} in:title "[FIX] stock:" created:{lo}..{hi}'
    d = buscar(q, 1)
    total = d["total_count"]
    if total > 950 and lo != hi:
        a, b = dt.date.fromisoformat(lo), dt.date.fromisoformat(hi)
        meio = a + (b - a) / 2
        coletar(base, lo, meio.isoformat(), saida)
        coletar(base, (meio + dt.timedelta(days=1)).isoformat(), hi, saida)
        return
    itens, pagina = d["items"], 1
    while len(itens) < total and pagina < 10:
        pagina += 1
        itens += buscar(q, pagina)["items"]
    for i in itens:
        saida.append(
            {
                "base": base,
                "numero": i["number"],
                "titulo": i["title"],
                "criado_em": i["created_at"][:10],
                "estado": i["state"],
                "url": i["html_url"],
            }
        )
    print(f"  {base} {lo}..{hi}: {len(itens)}/{total}")


def classificar(titulo):
    t = titulo.lower()
    return [c for c, kws in COMPONENTES.items() if any(k in t for k in kws)] or ["(sem componente)"]


def normalizar(titulo):
    return re.sub(r"\s+", " ", titulo.lower()).strip()


def nota_por_quintil(contagens):
    """Converte contagem -> nota 1-5 por posição relativa (quintis)."""
    ordenado = sorted(contagens.items(), key=lambda kv: kv[1])
    n = len(ordenado)
    return {c: min(5, 1 + int(5 * idx / n)) for idx, (c, _) in enumerate(ordenado)}


def main():
    brutos = []
    for base in BASES:
        print(f"Coletando {base}...")
        coletar(base, *PERIODO, brutos)

    # filtra pelo prefixo exato do módulo
    brutos = [p for p in brutos if TITULO_REGEX.match(p["titulo"])]
    # remove duplicatas de uma mesma branch (a mesma busca pode repetir itens na divisão de datas)
    vistos, unicos = set(), []
    for p in brutos:
        k = (p["base"], p["numero"])
        if k not in vistos:
            vistos.add(k)
            unicos.append(p)
    brutos = unicos

    with open("prs_stock_raw.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(brutos[0].keys()))
        w.writeheader()
        w.writerows(brutos)

    # Contagem por componente.
    # "bruta"  = conta cada PR por branch (inclui forward-ports do mesmo fix)
    # "unica"  = conta cada título normalizado uma vez (aproxima defeitos distintos)
    bruta, unica = defaultdict(int), defaultdict(set)
    for p in brutos:
        for c in classificar(p["titulo"]):
            bruta[c] += 1
            unica[c].add(normalizar(p["titulo"]))
    unica_n = {c: len(s) for c, s in unica.items()}

    comp_validos = {c: v for c, v in unica_n.items() if c != "(sem componente)"}
    notas = nota_por_quintil(comp_validos)

    with open("resumo_componentes.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["componente", "prs_brutos", "defeitos_unicos", "nota_P_sugerida"])
        for c in sorted(unica_n, key=unica_n.get, reverse=True):
            w.writerow([c, bruta[c], unica_n[c], notas.get(c, "")])

    print(f"\nTotal de PRs '[FIX] stock:' coletados: {len(brutos)}")
    print("Veja prs_stock_raw.csv e resumo_componentes.csv")
    print("IMPORTANTE: revise por amostragem a classificação por palavra-chave.")


if __name__ == "__main__":
    main()