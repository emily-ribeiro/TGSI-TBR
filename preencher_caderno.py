"""Preenche o Caderno_de_Testes_Inventario_Odoo_v3.xlsx com os resultados da automação.

Escreve SOMENTE nas colunas amarelas da aba Caderno:
  L Resultado obtido | M Status | N Tempo (min) | P Evidência | Q Data de execução
e registra os defeitos na aba Defeitos.
Não toca na coluna O (Nº de defeitos), que é fórmula e conta sozinha a partir da aba Defeitos.
"""
import os
import time
import datetime
from openpyxl import load_workbook

CADERNO_ORIGINAL = "Caderno_de_Testes_Inventario_Odoo_v3.xlsx"
CADERNO_DESTINO = "Caderno_preenchido.xlsx"
PRIMEIRA_LINHA, ULTIMA_LINHA = 5, 44


def _resolver_caminho(pasta_script, caminho, fallback_dupla_ext=False):
    alvo = caminho if os.path.isabs(caminho) else os.path.join(pasta_script, caminho)
    if not os.path.exists(alvo) and fallback_dupla_ext:
        alternativa = os.path.join(pasta_script, f"{caminho}.xlsx")
        if os.path.exists(alternativa):
            return alternativa
    return alvo


def preencher_caderno(resultados, origem=CADERNO_ORIGINAL, destino=None):
    """resultados: lista de [id, obtido, status, tempo_min, n_defeitos, detalhe, prints(, lista_falhas, observacoes)]"""
    pasta_script = os.path.dirname(os.path.abspath(__file__))
    destino_nome = destino or os.environ.get("CADERNO_SAIDA") or CADERNO_DESTINO
    destino = destino_nome if os.path.isabs(destino_nome) else os.path.join(pasta_script, destino_nome)

    # Se o arquivo de destino já existe, atualiza ele mesmo para acumular execuções
    if os.path.exists(destino):
        caminho_origem = destino
    else:
        caminho_origem = _resolver_caminho(
            pasta_script, origem, fallback_dupla_ext=(origem == CADERNO_ORIGINAL)
        )

    if not os.path.exists(caminho_origem):
        raise FileNotFoundError(
            f"Caderno não encontrado: {caminho_origem} "
            f"(esperado: {os.path.join(pasta_script, CADERNO_ORIGINAL)})"
        )

    wb = load_workbook(caminho_origem)
    ws, wd = wb["Caderno"], wb["Defeitos"]
    hoje = datetime.date.today()

    linhas = {ws.cell(r, 1).value: r
              for r in range(PRIMEIRA_LINHA, ULTIMA_LINHA + 1) if ws.cell(r, 1).value}

    def limpar_defeitos_do_caso(id_caso):
        for r in range(PRIMEIRA_LINHA, ULTIMA_LINHA + 1):
            if wd.cell(r, 2).value == id_caso:
                wd.cell(r, 2).value = None
                for c in range(5, 13):
                    wd.cell(r, c).value = None

    def proxima_linha_defeito():
        for r in range(PRIMEIRA_LINHA, ULTIMA_LINHA + 1):
            if not wd.cell(r, 2).value:
                return r
        raise RuntimeError("Aba Defeitos cheia (limite de 40 linhas)")

    for item in resultados:
        id_caso, obtido, status, tempo, _n, detalhe, prints = item[:7]
        falhas = item[7] if len(item) > 7 else [f for f in detalhe.split("; ") if f]
        observacoes = item[8] if len(item) > 8 else None
        r = linhas.get(id_caso)
        if r is None:
            print(f"Aviso: {id_caso} não existe na aba Caderno; ignorado.")
            continue

        limpar_defeitos_do_caso(id_caso)

        nomes_prints = "; ".join(os.path.basename(p) for p in prints.split("; ") if p)
        ws.cell(r, 12).value = obtido          # L
        ws.cell(r, 13).value = status          # M  (Passou / Falhou / Bloqueado)
        ws.cell(r, 14).value = tempo           # N
        ws.cell(r, 16).value = nomes_prints    # P
        ws.cell(r, 17).value = hoje            # Q
        ws.cell(r, 17).number_format = "dd/mm/yyyy"
        if observacoes is not None:
            ws.cell(r, 18).value = observacoes # R

        for falha in falhas:
            d = proxima_linha_defeito()
            wd.cell(d, 2).value = id_caso                 # B Caso de teste
            wd.cell(d, 5).value = falha                   # E Descrição
            wd.cell(d, 6).value = ws.cell(r, 9).value     # F Passos (do caderno)
            wd.cell(d, 7).value = ws.cell(r, 10).value    # G Esperado (do caderno)
            wd.cell(d, 8).value = obtido                  # H Obtido
            # I Severidade: deixe para você decidir
            wd.cell(d, 10).value = nomes_prints           # J Evidência
            wd.cell(d, 11).value = "Aberto"               # K Status (mude para Descartado se for erro do script)
            wd.cell(d, 12).value = hoje                   # L Data
            wd.cell(d, 12).number_format = "dd/mm/yyyy"

    try:
        wb.save(destino)
    except PermissionError as exc:
        raise PermissionError(
            f"Não foi possível salvar '{destino}'. Feche o arquivo no Excel e tente novamente."
        ) from exc
    print(f"Caderno preenchido salvo em: {destino}")
    return destino