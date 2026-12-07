"""Executor principal dos testes automatizados do Caderno de Testes (Inventário Odoo 19)."""
import os
import time
from playwright.sync_api import sync_playwright
from casos.test_cases import TODOS_OS_CASOS
from odoo_helpers import Bloqueado, OdooRPC, login
from preencher_caderno import preencher_caderno

os.makedirs("prints", exist_ok=True)
resultados = []


def selecionar_casos():
    """Permite filtrar casos via variável CASOS='TC-01,TC-04' (padrão: todos os 21)."""
    filtro = os.environ.get("CASOS", "").strip()
    if not filtro or filtro.lower() == "all":
        return TODOS_OS_CASOS
    desejados = {c.strip().upper() for c in filtro.split(",") if c.strip()}
    return [(cid, fn) for cid, fn in TODOS_OS_CASOS if cid in desejados]


def executar_caso(page, rpc, id_caso, funcao):
    inicio = time.time()
    prints, obtido, falhas = [], "", []
    bloqueado = False
    try:
        obtido, falhas = funcao(page, rpc, prints)
    except Bloqueado as e:
        bloqueado = True
        obtido = f"Bloqueado: pré-condição de ambiente não atendida. {e}"
        falhas = []
        caminho = f"prints/{id_caso}_bloqueado.png"
        page.screenshot(path=caminho, full_page=True)
        prints.append(caminho)
    except Exception as e:
        falhas = [f"Erro na execução: {e}"]
        obtido = str(e)
        caminho = f"prints/{id_caso}_erro.png"
        page.screenshot(path=caminho, full_page=True)
        prints.append(caminho)

    status = "Bloqueado" if bloqueado else ("Passou" if not falhas else "Falhou")
    tempo = round((time.time() - inicio) / 60, 2)
    resultados.append([
        id_caso, obtido, status, tempo, len(falhas), "; ".join(falhas), "; ".join(prints), falhas
    ])
    print(f"{id_caso}: {status} ({len(falhas)} defeito(s))")
    for f in falhas:
        print(f"   - {f}")


if __name__ == "__main__":
    casos_ativos = selecionar_casos()
    rpc = OdooRPC()
    headless = os.environ.get("HEADLESS", "0") == "1"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless, slow_mo=200)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            login(page)
            for id_caso, funcao in casos_ativos:
                executar_caso(page, rpc, id_caso, funcao)
            context.close()
            browser.close()
    finally:
        if resultados:
            preencher_caderno(resultados)
