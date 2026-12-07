"""Casos de teste automatizados (TC-01 a TC-21) do Caderno de Testes — Inventário Odoo 19."""
import os
import time
from odoo_helpers import (
    Bloqueado,
    OdooRPC,
    abrir_formulario_id,
    abrir_lista,
    abrir_registro,
    ajustar_estoque_lote,
    app_instalado,
    capturar_alerta,
    clicar_botao,
    criar_entrega,
    criar_picking,
    criar_produto,
    definir_quantidade,
    exigir_apps,
    fechar_modais,
    garantir_parceiro,
    garantir_usuario_teste,
    habilitar_config_estoque,
    local_estoque,
    login,
)


def _shot(page, prints, id_caso, nome):
    caminho = f"prints/{id_caso}_{nome}.png"
    page.screenshot(path=caminho, full_page=True)
    prints.append(caminho)


# ---------- TC-01: Transferência simples (saída) ----------
def tc01(page, rpc, prints):
    falhas, obtido = [], []
    picking_env = os.environ.get("PICKING_NAME")
    if picking_env:
        pk = rpc.call(
            "stock.picking",
            "search_read",
            [["name", "=", picking_env]],
            fields=["state", "location_id", "location_dest_id"],
            limit=1,
        )
        assert pk, f"Transferência {picking_env} não encontrada"
        pk = pk[0]
        assert pk["state"] == "assigned", f"Pré-condição falhou: estado = {pk['state']} (esperado 'assigned')"
        picking_name = picking_env
    else:
        origem_auto = local_estoque(rpc)
        prod_auto, _ = criar_produto(rpc, "Produto TC01", 10, origem_auto)
        pk_id, picking_name = criar_entrega(rpc, prod_auto, 5, origem_auto)
        definir_quantidade(rpc, pk_id, 5)
        pk = rpc.call(
            "stock.picking", "read", [pk_id], fields=["state", "location_id", "location_dest_id"]
        )[0]

    origem, destino = pk["location_id"][0], pk["location_dest_id"][0]
    moves = rpc.call(
        "stock.move",
        "search_read",
        [["picking_id", "=", pk["id"]]],
        fields=["product_id", "product_uom_qty", "quantity"],
    )
    antes = {}
    for m in moves:
        pid = m["product_id"][0]
        antes[pid] = (rpc.estoque(pid, origem), rpc.estoque(pid, destino))
        if antes[pid][0] <= 0:
            falhas.append(f"Sem estoque na origem para {m['product_id'][1]}")

    abrir_registro(page, "stock.picking", picking_name)
    _shot(page, prints, "TC-01", "passo1_antes_validar")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(1500)
    _shot(page, prints, "TC-01", "passo1_depois_validar")

    final = rpc.call("stock.picking", "read", [pk["id"]], fields=["state"])[0]
    obtido.append(f"Estado: {final['state']}")
    if final["state"] != "done":
        falhas.append(f"Transferência não concluída (estado {final['state']})")

    linhas = rpc.call(
        "stock.move.line",
        "search_read",
        [["picking_id", "=", pk["id"]]],
        fields=["product_id", "quantity", "state", "move_id"],
    )
    obtido.append(f"{len(linhas)} stock.move.line")
    if not linhas:
        falhas.append("Nenhuma stock.move.line criada")
    for l in linhas:
        if l["state"] != "done" or l["quantity"] <= 0:
            falhas.append(f"Linha {l['id']} inválida (state={l['state']}, qty={l['quantity']})")
    _shot(page, prints, "TC-01", "passo2_estado_final")

    for m in moves:
        pid, nome = m["product_id"][0], m["product_id"][1]
        qtd = m["quantity"] or m["product_uom_qty"]
        o_antes, d_antes = antes[pid]
        o_dep, d_dep = rpc.estoque(pid, origem), rpc.estoque(pid, destino)
        obtido.append(f"{nome}: origem {o_antes}->{o_dep}, destino {d_antes}->{d_dep}")
        if abs((o_antes - qtd) - o_dep) > 1e-6:
            falhas.append(f"{nome}: origem esperada {o_antes - qtd}, obtida {o_dep}")
        if abs((d_antes + qtd) - d_dep) > 1e-6:
            falhas.append(f"{nome}: destino esperado {d_antes + qtd}, obtido {d_dep}")

    orfas = rpc.call(
        "stock.move.line",
        "search_count",
        [["picking_id", "=", pk["id"]], ["move_id", "=", False]],
    )
    pendentes = rpc.call(
        "stock.move",
        "search_count",
        [["picking_id", "=", pk["id"]], ["state", "not in", ["done", "cancel"]]],
    )
    obtido.append(f"órfãos: {orfas} linhas sem move, {pendentes} moves pendentes")
    if orfas:
        falhas.append(f"{orfas} stock.move.line sem stock.move")
    if pendentes:
        falhas.append(f"{pendentes} stock.move não finalizados")

    return " | ".join(obtido), falhas


# ---------- TC-02: Venda -> entrega parcial (backorder) -> faturamento ----------
def _preparar_tc02(rpc):
    sufixo = int(time.time())
    estoque_id = local_estoque(rpc)
    vals = {"name": f"Produto TC02 {sufixo}", "type": "consu", "list_price": 100.0}
    if rpc.tem_campo("product.template", "is_storable"):
        vals["is_storable"] = True
    if rpc.tem_campo("product.template", "invoice_policy"):
        vals["invoice_policy"] = "delivery"
    template = rpc.create("product.template", vals)
    produto = rpc.call(
        "product.template", "read", [template], fields=["product_variant_id"]
    )[0]["product_variant_id"][0]

    quant = rpc.create(
        "stock.quant",
        {"product_id": produto, "location_id": estoque_id, "inventory_quantity": 10},
        context={"inventory_mode": True},
    )
    rpc.call("stock.quant", "action_apply_inventory", [quant])
    cliente = garantir_parceiro(rpc, "Cliente Teste")
    return rpc.create(
        "sale.order",
        {
            "partner_id": cliente,
            "order_line": [[0, 0, {"product_id": produto, "product_uom_qty": 10}]],
        },
    )


def tc02(page, rpc, prints):
    exigir_apps(rpc, ["sale", "account"])
    falhas, obtido = [], []

    QTD_PEDIDO, QTD_PARCIAL = 10, 6
    pedido = _preparar_tc02(rpc)
    pedido_nome = rpc.call("sale.order", "read", [pedido], fields=["name"])[0]["name"]

    abrir_registro(page, "sale.order", pedido_nome)
    _shot(page, prints, "TC-02", "passo1_antes_confirmar")
    clicar_botao(page, ["Confirmar", "Confirm"])
    page.wait_for_timeout(2500)
    _shot(page, prints, "TC-02", "passo1_pedido_confirmado")

    so = rpc.call("sale.order", "read", [pedido], fields=["state", "picking_ids"])[0]
    obtido.append(f"Pedido: {so['state']}, {len(so['picking_ids'])} entrega(s)")
    if so["state"] != "sale":
        falhas.append(f"Pedido não confirmado (estado {so['state']})")
    if len(so["picking_ids"]) != 1:
        falhas.append(f"Esperada 1 entrega automática, encontradas {len(so['picking_ids'])}")
        return " | ".join(obtido), falhas
    entrega1 = so["picking_ids"][0]
    entrega1_nome = rpc.call("stock.picking", "read", [entrega1], fields=["name"])[0]["name"]

    definir_quantidade(rpc, entrega1, QTD_PARCIAL)
    abrir_registro(page, "stock.picking", entrega1_nome)
    _shot(page, prints, "TC-02", "passo2_antes_validar_parcial")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply", "Criar pend", "Criar pedido pendente", "Create Backorder"])
    page.wait_for_timeout(2000)
    _shot(page, prints, "TC-02", "passo2_depois_validar_parcial")

    e1 = rpc.call("stock.picking", "read", [entrega1], fields=["state"])[0]
    if e1["state"] != "done":
        falhas.append(f"Entrega parcial não concluída (estado {e1['state']})")

    back = rpc.call(
        "stock.picking", "search_read", [["backorder_id", "=", entrega1]], fields=["name", "state"]
    )
    obtido.append(f"Backorders: {len(back)}")
    if len(back) != 1:
        falhas.append(f"Backorder esperado: 1, encontrado: {len(back)}")
        return " | ".join(obtido), falhas
    if back[0]["state"] in ("done", "cancel"):
        falhas.append(f"Backorder em estado inesperado ({back[0]['state']})")
    entrega2, entrega2_nome = back[0]["id"], back[0]["name"]

    linha = rpc.call(
        "sale.order.line",
        "search_read",
        [["order_id", "=", pedido]],
        fields=["qty_delivered", "qty_to_invoice"],
    )[0]
    obtido.append(
        f"Após entrega 1: entregue={linha['qty_delivered']}, a faturar={linha['qty_to_invoice']}"
    )
    if linha["qty_delivered"] != QTD_PARCIAL:
        falhas.append(f"Qtd entregue esperada {QTD_PARCIAL}, obtida {linha['qty_delivered']}")
    if linha["qty_to_invoice"] != QTD_PARCIAL:
        falhas.append(f"Qtd a faturar esperada {QTD_PARCIAL}, obtida {linha['qty_to_invoice']}")

    abrir_registro(page, "stock.picking", entrega2_nome)
    _shot(page, prints, "TC-02", "passo3_antes_validar_saldo")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(2000)
    _shot(page, prints, "TC-02", "passo3_depois_validar_saldo")

    e2 = rpc.call("stock.picking", "read", [entrega2], fields=["state"])[0]
    if e2["state"] != "done":
        falhas.append(f"Backorder não concluído (estado {e2['state']})")

    feitas = rpc.call(
        "stock.move",
        "search_read",
        [["picking_id", "in", [entrega1, entrega2]], ["state", "=", "done"]],
        fields=["quantity"],
    )
    total = sum(m["quantity"] for m in feitas)
    obtido.append(f"Soma entregue: {total} de {QTD_PEDIDO}")
    if abs(total - QTD_PEDIDO) > 1e-6:
        falhas.append(f"Soma das entregas {total} difere do pedido {QTD_PEDIDO}")

    linha = rpc.call(
        "sale.order.line",
        "search_read",
        [["order_id", "=", pedido]],
        fields=["qty_delivered", "qty_to_invoice"],
    )[0]
    if linha["qty_delivered"] != QTD_PEDIDO:
        falhas.append(f"Qtd entregue final esperada {QTD_PEDIDO}, obtida {linha['qty_delivered']}")

    try:
        ctx = {"active_model": "sale.order", "active_ids": [pedido]}
        wiz = rpc.create(
            "sale.advance.payment.inv", {"advance_payment_method": "delivered"}, context=ctx
        )
        rpc.call("sale.advance.payment.inv", "create_invoices", [wiz], context=ctx)
        inv_lines = rpc.call(
            "account.move.line",
            "search_read",
            [["sale_line_ids.order_id", "=", pedido], ["display_type", "=", "product"]],
            fields=["quantity"],
        )
        qtd_fat = sum(l["quantity"] for l in inv_lines)
        obtido.append(f"Fatura: quantidade {qtd_fat}")
        if abs(qtd_fat - QTD_PEDIDO) > 1e-6:
            falhas.append(f"Quantidade faturada {qtd_fat} difere da entregue {QTD_PEDIDO}")
    except Exception as e:
        falhas.append(f"Não foi possível gerar/ler a fatura: {e}")

    abrir_registro(page, "sale.order", pedido_nome)
    _shot(page, prints, "TC-02", "final_pedido_faturado")
    return " | ".join(obtido), falhas


# ---------- TC-03: Concorrência em stock.picking (2 usuários) ----------
def tc03(page, rpc, prints):
    falhas, obtido = [], []
    origem = local_estoque(rpc)
    produto, _ = criar_produto(rpc, "Produto TC03", 10, origem)
    pk_id, pk_nome = criar_entrega(rpc, produto, 4, origem)
    definir_quantidade(rpc, pk_id, 4)

    _, login_b, senha_b = garantir_usuario_teste(rpc, "operador_tc03", "Teste@123")
    antes = rpc.estoque(produto, origem)

    ctx_b = page.context.browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page_b = ctx_b.new_page()
        login(page_b, login_b, senha_b)
        abrir_formulario_id(page, "stock.picking", pk_id)
        abrir_formulario_id(page_b, "stock.picking", pk_id)
        _shot(page, prints, "TC-03", "passo1_sessaoA_antes_validar")
        _shot(page_b, prints, "TC-03", "passo1_sessaoB_antes_validar")

        # Dispara os cliques quase simultaneamente
        btn_a = page.locator("button[name='button_validate']").first
        btn_b = page_b.locator("button[name='button_validate']").first
        btn_a.wait_for(state="visible", timeout=8000)
        btn_b.wait_for(state="visible", timeout=8000)
        btn_a.click(no_wait_after=True)
        btn_b.click(no_wait_after=True)
        page.wait_for_timeout(3000)
        page_b.wait_for_timeout(1500)

        alerta_b = capturar_alerta(page_b)
        _shot(page, prints, "TC-03", "passo2_sessaoA_depois")
        _shot(page_b, prints, "TC-03", "passo2_sessaoB_depois")
    finally:
        ctx_b.close()

    depois = rpc.estoque(produto, origem)
    estado = rpc.call("stock.picking", "read", [pk_id], fields=["state"])[0]["state"]
    linhas = rpc.call(
        "stock.move.line",
        "search_read",
        [["picking_id", "=", pk_id]],
        fields=["quantity", "state"],
    )
    soma_linhas = sum(l["quantity"] for l in linhas)
    obtido.append(
        f"Estado: {estado}; estoque: {antes}->{depois}; move_lines: {len(linhas)} (soma={soma_linhas})"
    )
    if alerta_b:
        obtido.append(f"Resposta sessão B: {alerta_b[:120]}")

    if estado != "done":
        falhas.append(f"Transferência não concluída (estado {estado})")
    if abs((antes - 4) - depois) > 1e-6:
        falhas.append(f"Dupla baixa ou saldo incorreto: esperado {antes - 4}, obtido {depois}")
    if abs(soma_linhas - 4) > 1e-6:
        falhas.append(f"Soma de stock.move.line ({soma_linhas}) difere de 4 (possível duplicidade)")

    return " | ".join(obtido), falhas


# ---------- TC-04: Validar sem estoque suficiente ----------
def tc04(page, rpc, prints):
    falhas, obtido = [], []
    origem = local_estoque(rpc)

    if rpc.tem_campo("stock.location", "allow_negative_stock"):
        loc = rpc.call("stock.location", "read", [origem], fields=["allow_negative_stock"])[0]
        if loc["allow_negative_stock"]:
            raise Bloqueado(
                "Estoque negativo permitido na localização de origem (o caso exige que seja proibido)"
            )

    produto, _ = criar_produto(rpc, "Produto TC04", 5, origem)
    if rpc.tem_campo("product.category", "allow_negative_stock"):
        categ = rpc.call("product.product", "read", [produto], fields=["categ_id"])[0]["categ_id"][0]
        c = rpc.call("product.category", "read", [categ], fields=["allow_negative_stock"])[0]
        if c["allow_negative_stock"]:
            raise Bloqueado(
                "Estoque negativo permitido na categoria do produto (o caso exige que seja proibido)"
            )

    pk, pk_nome = criar_entrega(rpc, produto, 10, origem)
    antes = rpc.estoque(produto, origem)
    definir_quantidade(rpc, pk, 10)

    abrir_registro(page, "stock.picking", pk_nome)
    _shot(page, prints, "TC-04", "passo1_antes_validar")
    clicar_botao(page, ["Validar", "Validate"])
    page.wait_for_timeout(2500)

    mensagem = capturar_alerta(page)
    _shot(page, prints, "TC-04", "passo1_mensagem_do_sistema")
    page.keyboard.press("Escape")

    estado = rpc.call("stock.picking", "read", [pk], fields=["state"])[0]["state"]
    depois = rpc.estoque(produto, origem)
    obtido.append(f"Mensagem do sistema: {mensagem or 'nenhuma'}")
    obtido.append(f"Estado da transferência: {estado}")
    obtido.append(f"Estoque na origem: {antes} -> {depois}")

    if estado == "done":
        falhas.append("Sistema validou a transferência com quantidade maior que o disponível")
    if depois < 0:
        falhas.append(f"Estoque ficou negativo ({depois})")
    elif estado != "done" and depois != antes:
        falhas.append(f"Estoque foi alterado sem a validação concluir ({antes} -> {depois})")
    if estado != "done" and not mensagem:
        falhas.append("Validação bloqueada, mas nenhum alerta/mensagem foi exibido")

    return " | ".join(obtido), falhas


# ---------- TC-05: Cancelar transferência confirmada ----------
def tc05(page, rpc, prints):
    falhas, obtido = [], []
    QTD = 6
    origem = local_estoque(rpc)
    produto, _ = criar_produto(rpc, "Produto TC05", 10, origem)
    pk, pk_nome = criar_entrega(rpc, produto, QTD, origem)

    pre = rpc.call("stock.picking", "read", [pk], fields=["state"])[0]["state"]
    reservado_antes = rpc.reservado(produto, origem)
    assert pre in ("assigned", "confirmed"), f"Pré-condição falhou: estado {pre}"
    assert abs(reservado_antes - QTD) < 1e-6, (
        f"Pré-condição falhou: reserva esperada {QTD}, obtida {reservado_antes}"
    )
    obtido.append(f"Antes: estado {pre}, reservado {reservado_antes}")

    abrir_registro(page, "stock.picking", pk_nome)
    _shot(page, prints, "TC-05", "passo1_antes_cancelar")
    clicar_botao(page, ["Cancelar", "Cancel"])
    fechar_modais(page, ["Confirmar", "Confirm", "Ok", "Sim"])
    page.wait_for_timeout(2000)
    _shot(page, prints, "TC-05", "passo1_depois_cancelar")

    estado = rpc.call("stock.picking", "read", [pk], fields=["state"])[0]["state"]
    reservado_depois = rpc.reservado(produto, origem)
    moves = rpc.call("stock.move", "search_read", [["picking_id", "=", pk]], fields=["state"])
    linhas = rpc.call("stock.move.line", "search_count", [["picking_id", "=", pk]])
    disponivel = rpc.estoque(produto, origem)
    obtido.append(
        f"Depois: estado {estado}, reservado {reservado_depois}, "
        f"{len(moves)} move(s), {linhas} linha(s), on-hand {disponivel}"
    )

    if estado != "cancel":
        falhas.append(f"Transferência não foi cancelada (estado {estado})")
    if abs(reservado_depois) > 1e-6:
        falhas.append(f"Reserva não liberada (reservado {reservado_depois})")
    fantasmas = [m["state"] for m in moves if m["state"] != "cancel"]
    if fantasmas:
        falhas.append(f"stock.move fora de 'cancel' após o cancelamento: {fantasmas}")
    if linhas:
        falhas.append(f"{linhas} stock.move.line permanecem na transferência cancelada")
    if abs(disponivel - 10) > 1e-6:
        falhas.append(f"Quantidade on-hand foi alterada pelo cancelamento ({disponivel}, esperado 10)")

    return " | ".join(obtido), falhas


# ---------- TC-06: Ajuste de inventário / contagem física ----------
def tc06(page, rpc, prints):
    falhas, obtido = [], []
    X, Y = 10, 7
    origem = local_estoque(rpc)
    produto, pnome = criar_produto(rpc, "Produto TC06", X, origem)

    dom_inv = [
        ["product_id", "=", produto],
        "|",
        ["location_id.usage", "=", "inventory"],
        ["location_dest_id.usage", "=", "inventory"],
    ]
    ids_antes = set(rpc.call("stock.move", "search", dom_inv))
    quant = rpc.call(
        "stock.quant", "search", [["product_id", "=", produto], ["location_id", "=", origem]], limit=1
    )[0]
    obtido.append(f"Quantidade teórica (X): {X}; contada (Y): {Y}")

    rpc.call(
        "stock.quant", "write", [quant], {"inventory_quantity": Y}, context={"inventory_mode": True}
    )
    abrir_lista(page, "stock.quant", pnome)
    _shot(page, prints, "TC-06", "passo2_contagem_informada")

    linha = page.locator(".o_data_row").filter(has_text=pnome).first
    linha.wait_for(state="visible", timeout=10000)
    try:
        linha.locator("button[name=action_apply_inventory]").first.click(timeout=4000)
    except Exception:
        linha.locator("input[type=checkbox]").first.check()
        clicar_botao(page, ["Aplicar", "Apply"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(2000)
    _shot(page, prints, "TC-06", "passo3_depois_aplicar")

    final = rpc.estoque(produto, origem)
    novos = rpc.call(
        "stock.move",
        "search_read",
        dom_inv + [["id", "not in", list(ids_antes)], ["state", "=", "done"]],
        fields=["quantity", "create_uid", "create_date"],
    )
    obtido.append(f"On-hand final: {final} (esperado {Y})")
    obtido.append(f"{len(novos)} stock.move de ajuste novo(s)")

    if abs(final - Y) > 1e-6:
        falhas.append(f"On-hand final {final} difere da quantidade contada {Y}")
    if len(novos) != 1:
        falhas.append(f"Esperado 1 stock.move de ajuste, encontrado {len(novos)}")
    else:
        m = novos[0]
        obtido.append(
            f"Move de ajuste: qty {m['quantity']}, criado por {m['create_uid']}, em {m['create_date']}"
        )
        if abs(m["quantity"] - abs(Y - X)) > 1e-6:
            falhas.append(f"Quantidade do move {m['quantity']} difere de |Y-X| = {abs(Y - X)}")
        if not m["create_uid"] or not m["create_date"]:
            falhas.append("Histórico de auditoria (create_uid/create_date) não registrado")

    return " | ".join(obtido), falhas


# ---------- TC-07: Concorrência em ajuste de stock.quant ----------
def tc07(page, rpc, prints):
    falhas, obtido = [], []
    origem = local_estoque(rpc)
    produto, pnome = criar_produto(rpc, "Produto TC07", 10, origem)
    quant = rpc.call(
        "stock.quant", "search", [["product_id", "=", produto], ["location_id", "=", origem]], limit=1
    )[0]

    _, login_b, senha_b = garantir_usuario_teste(rpc, "operador_tc07", "Teste@123")
    rpc_b = OdooRPC(login_b, senha_b)

    # Ambos abrem a tela de ajuste de inventário antes de aplicar
    ctx_b = page.context.browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page_b = ctx_b.new_page()
        login(page_b, login_b, senha_b)
        abrir_lista(page, "stock.quant", pnome)
        abrir_lista(page_b, "stock.quant", pnome)
        _shot(page, prints, "TC-07", "passo1_sessaoA_lista")
        _shot(page_b, prints, "TC-07", "passo1_sessaoB_lista")

        # Operador A define 15, Operador B define 20 e ambos aplicam em sequência imediata
        rpc.call("stock.quant", "write", [quant], {"inventory_quantity": 15}, context={"inventory_mode": True})
        rpc_b.call("stock.quant", "write", [quant], {"inventory_quantity": 20}, context={"inventory_mode": True})

        abrir_lista(page, "stock.quant", pnome)
        abrir_lista(page_b, "stock.quant", pnome)

        btn_a = page.locator(".o_data_row").filter(has_text=pnome).first.locator("button[name=action_apply_inventory]").first
        btn_b = page_b.locator(".o_data_row").filter(has_text=pnome).first.locator("button[name=action_apply_inventory]").first
        btn_a.click(no_wait_after=True)
        btn_b.click(no_wait_after=True)
        page.wait_for_timeout(1200)
        fechar_modais(page, ["Aplicar", "Apply"])
        fechar_modais(page_b, ["Aplicar", "Apply"])
        page.wait_for_timeout(2000)

        _shot(page, prints, "TC-07", "passo2_sessaoA_depois")
        _shot(page_b, prints, "TC-07", "passo2_sessaoB_depois")
    finally:
        ctx_b.close()

    final = rpc.estoque(produto, origem)
    obtido.append(f"Saldo inicial: 10 | Contagens concorrentes: 15 e 20 | Saldo final: {final}")
    if final not in (15.0, 20.0):
        falhas.append(f"Saldo final inconsistente ({final}): esperado 15 ou 20 sem soma indevida")

    return " | ".join(obtido), falhas


# ---------- TC-08: Integração contábil em ajuste de inventário ----------
def tc08(page, rpc, prints):
    exigir_apps(rpc, ["account"])
    if not rpc.tem_campo("product.category", "property_valuation"):
        raise Bloqueado("Valoração automatizada (property_valuation) indisponível nesta base.")

    falhas, obtido = [], []
    origem = local_estoque(rpc)
    categ_id = rpc.create(
        "product.category",
        {
            "name": f"Cat Contábil TC08 {int(time.time())}",
            "property_cost_method": "average",
            "property_valuation": "real_time",
        },
    )
    produto, pnome = criar_produto(
        rpc, "Produto TC08", 0, origem, extra={"categ_id": categ_id, "standard_price": 50.0}
    )
    quant = rpc.create(
        "stock.quant",
        {"product_id": produto, "location_id": origem, "inventory_quantity": 4},
        context={"inventory_mode": True},
    )
    abrir_lista(page, "stock.quant", pnome)
    _shot(page, prints, "TC-08", "passo1_antes_ajuste")
    rpc.call("stock.quant", "action_apply_inventory", [quant])
    abrir_lista(page, "stock.quant", pnome)
    _shot(page, prints, "TC-08", "passo2_depois_ajuste")

    moves = rpc.call(
        "stock.move",
        "search_read",
        [["product_id", "=", produto], ["state", "=", "done"]],
        fields=["id", "quantity"],
    )
    acc_moves = rpc.call(
        "account.move",
        "search_read",
        [["stock_move_id", "in", [m["id"] for m in moves]]]
        if rpc.tem_campo("account.move", "stock_move_id")
        else [["ref", "ilike", pnome]],
        fields=["name", "amount_total", "state"],
    )
    obtido.append(f"Stock moves: {len(moves)}, Lançamentos contábeis: {len(acc_moves)}")
    if not acc_moves:
        falhas.append("Nenhum lançamento contábil gerado após ajuste com valoração em tempo real")

    return " | ".join(obtido), falhas


# ---------- TC-09: Ajuste de inventário por lote ----------
def tc09(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_production_lot=True)
    origem = local_estoque(rpc)
    produto, pnome = criar_produto(rpc, "Produto TC09", 0, origem, tracking="lot")

    lote_a, q_a = ajustar_estoque_lote(rpc, produto, origem, f"LOTE-A-{int(time.time())}", 10)
    lote_b, _ = ajustar_estoque_lote(rpc, produto, origem, f"LOTE-B-{int(time.time())}", 8)

    rpc.call("stock.quant", "write", [q_a], {"inventory_quantity": 14}, context={"inventory_mode": True})
    abrir_lista(page, "stock.quant", pnome)
    _shot(page, prints, "TC-09", "passo1_contagem_lote_a")

    linha_a = page.locator(".o_data_row").filter(has_text="LOTE-A").first
    linha_a.wait_for(state="visible", timeout=10000)
    try:
        linha_a.locator("button[name=action_apply_inventory]").first.click(timeout=4000)
    except Exception:
        linha_a.locator("input[type=checkbox]").first.check()
        clicar_botao(page, ["Aplicar", "Apply"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(1500)
    _shot(page, prints, "TC-09", "passo2_lote_a_aplicado")

    qtd_a = rpc.call(
        "stock.quant",
        "search_read",
        [["product_id", "=", produto], ["lot_id", "=", lote_a], ["location_id", "=", origem]],
        fields=["quantity"],
    )[0]["quantity"]
    qtd_b = rpc.call(
        "stock.quant",
        "search_read",
        [["product_id", "=", produto], ["lot_id", "=", lote_b], ["location_id", "=", origem]],
        fields=["quantity"],
    )[0]["quantity"]

    obtido.append(f"LOTE-A: 10->{qtd_a} (esperado 14) | LOTE-B: {qtd_b} (esperado 8)")
    if abs(qtd_a - 14) > 1e-6:
        falhas.append(f"Saldo do LOTE-A esperado 14, obtido {qtd_a}")
    if abs(qtd_b - 8) > 1e-6:
        falhas.append(f"Saldo do LOTE-B foi alterado indevidamente ({qtd_b}, esperado 8)")

    return " | ".join(obtido), falhas


# ---------- TC-10: Rota multi-etapas (Recebimento em 2 passos) ----------
def tc10(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_multi_locations=True, group_stock_adv_location=True)

    wh = rpc.call("stock.warehouse", "search_read", [["code", "=", "T10"]], fields=["id"], limit=1)
    if wh:
        wh_id = wh[0]["id"]
        rpc.call("stock.warehouse", "write", [wh_id], {"reception_steps": "two_steps"})
    else:
        wh_id = rpc.create(
            "stock.warehouse",
            {"name": "Armazém TC10", "code": "T10", "reception_steps": "two_steps"},
        )

    wh_data = rpc.call(
        "stock.warehouse",
        "read",
        [wh_id],
        fields=["wh_input_stock_loc_id", "lot_stock_id"],
    )[0]
    input_loc = wh_data["wh_input_stock_loc_id"][0]
    stock_loc = wh_data["lot_stock_id"][0]

    fornecedor_loc = rpc.call("stock.location", "search", [["usage", "=", "supplier"]], limit=1)[0]
    produto, _ = criar_produto(rpc, "Produto TC10", 0, stock_loc)
    antes_stock = rpc.estoque(produto, stock_loc)

    pk_in, pk_in_nome = criar_picking(
        rpc, "incoming", produto, 10, fornecedor_loc, input_loc, warehouse_id=wh_id, confirmar=True
    )
    definir_quantidade(rpc, pk_in, 10)

    abrir_registro(page, "stock.picking", pk_in_nome)
    _shot(page, prints, "TC-10", "passo1_recebimento_input")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(2000)

    # Localiza transferência interna gerada pela regra Input -> Estoque
    moves_in = rpc.call("stock.move", "search_read", [["picking_id", "=", pk_in]], fields=["move_dest_ids"])
    dest_ids = [d for m in moves_in for d in m["move_dest_ids"]]
    if dest_ids:
        pk_int_id = rpc.call("stock.move", "read", [dest_ids[0]], fields=["picking_id"])[0]["picking_id"][0]
        pk_int_nome = rpc.call("stock.picking", "read", [pk_int_id], fields=["name"])[0]["name"]
    else:
        pks_int = rpc.call(
            "stock.picking",
            "search_read",
            [
                ["location_id", "=", input_loc],
                ["location_dest_id", "=", stock_loc],
                ["state", "not in", ["done", "cancel"]],
                ["move_ids.product_id", "=", produto],
            ],
            fields=["id", "name"],
            limit=1,
        )
        if not pks_int:
            falhas.append("Regra push Input -> Estoque não gerou transferência interna")
            _shot(page, prints, "TC-10", "passo1_sem_etapa2")
            return "Recebimento validado sem gerar etapa 2", falhas
        pk_int_id, pk_int_nome = pks_int[0]["id"], pks_int[0]["name"]

    definir_quantidade(rpc, pk_int_id, 10)
    abrir_registro(page, "stock.picking", pk_int_nome)
    _shot(page, prints, "TC-10", "passo2_interna_antes_validar")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(2000)
    _shot(page, prints, "TC-10", "passo2_interna_concluida")

    s_in = rpc.call("stock.picking", "read", [pk_in], fields=["state"])[0]["state"]
    s_int = rpc.call("stock.picking", "read", [pk_int_id], fields=["state"])[0]["state"]
    depois_stock = rpc.estoque(produto, stock_loc)

    obtido.append(
        f"Etapa 1 ({pk_in_nome}): {s_in} | Etapa 2 ({pk_int_nome}): {s_int} | Estoque final: {antes_stock}->{depois_stock}"
    )
    if s_in != "done" or s_int != "done":
        falhas.append(f"Cadeia incompleta: etapa1={s_in}, etapa2={s_int}")
    if abs((antes_stock + 10) - depois_stock) > 1e-6:
        falhas.append(f"Estoque esperado {antes_stock + 10}, obtido {depois_stock}")

    return " | ".join(obtido), falhas


# ---------- TC-11: Regressão ao alterar stock.rule ----------
def tc11(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_multi_locations=True, group_stock_adv_location=True)

    wh_loc = local_estoque(rpc)
    parent_loc = rpc.call("stock.location", "read", [wh_loc], fields=["location_id"])[0]["location_id"][0]
    suf = int(time.time())
    loc_orig = rpc.create("stock.location", {"name": f"TC11 Origem {suf}", "location_id": parent_loc, "usage": "internal"})
    loc_meio = rpc.create("stock.location", {"name": f"TC11 Meio {suf}", "location_id": parent_loc, "usage": "internal"})
    loc_a = rpc.create("stock.location", {"name": f"TC11 DestA {suf}", "location_id": parent_loc, "usage": "internal"})
    loc_b = rpc.create("stock.location", {"name": f"TC11 DestB {suf}", "location_id": parent_loc, "usage": "internal"})

    tipo_int = rpc.call("stock.picking.type", "search", [["code", "=", "internal"]], limit=1)[0]
    rota = rpc.create("stock.route", {"name": f"Rota TC11 {suf}", "product_selectable": True})
    regra = rpc.create(
        "stock.rule",
        {
            "name": f"Push TC11 {suf}",
            "route_id": rota,
            "action": "push",
            "picking_type_id": tipo_int,
            "location_src_id": loc_meio,
            "location_dest_id": loc_a,
            "auto": "manual",
        },
    )

    produto, _ = criar_produto(rpc, "Produto TC11", 10, loc_orig, extra={"route_ids": [[6, 0, [rota]]]})

    # Fluxo 1 (antes de alterar a regra)
    pk1, _ = criar_picking(rpc, "internal", produto, 4, loc_orig, loc_meio, confirmar=True)
    definir_quantidade(rpc, pk1, 4)
    rpc.call("stock.picking", "button_validate", [pk1])
    pk_push1 = rpc.call(
        "stock.picking",
        "search_read",
        [["location_id", "=", loc_meio], ["move_ids.product_id", "=", produto]],
        fields=["id", "name", "location_dest_id"],
        order="id desc",
        limit=1,
    )
    assert pk_push1, "Regra push inicial não gerou transferência"
    pk_push1 = pk_push1[0]

    # Altera a regra para DestB enquanto pk_push1 ainda está aberto
    rpc.call("stock.rule", "write", [regra], {"location_dest_id": loc_b})

    # Fluxo 2 (após alterar a regra)
    pk2, _ = criar_picking(rpc, "internal", produto, 4, loc_orig, loc_meio, confirmar=True)
    definir_quantidade(rpc, pk2, 4)
    rpc.call("stock.picking", "button_validate", [pk2])
    pk_push2 = rpc.call(
        "stock.picking",
        "search_read",
        [["location_id", "=", loc_meio], ["move_ids.product_id", "=", produto], ["id", "!=", pk_push1["id"]]],
        fields=["id", "name", "location_dest_id"],
        order="id desc",
        limit=1,
    )
    assert pk_push2, "Regra push atualizada não gerou nova transferência"
    pk_push2 = pk_push2[0]

    # Valida ambas na interface
    definir_quantidade(rpc, pk_push1["id"], 4)
    abrir_registro(page, "stock.picking", pk_push1["name"])
    _shot(page, prints, "TC-11", "passo1_picking_anterior")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(1500)

    definir_quantidade(rpc, pk_push2["id"], 4)
    abrir_registro(page, "stock.picking", pk_push2["name"])
    _shot(page, prints, "TC-11", "passo2_picking_novo")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(1500)
    _shot(page, prints, "TC-11", "passo2_picking_novo_concluido")

    saldo_a = rpc.estoque(produto, loc_a)
    saldo_b = rpc.estoque(produto, loc_b)
    obtido.append(
        f"Anterior ({pk_push1['name']})->DestA={saldo_a} | Novo ({pk_push2['name']})->DestB={saldo_b}"
    )
    if pk_push1["location_dest_id"][0] != loc_a or abs(saldo_a - 4) > 1e-6:
        falhas.append("Transferência em andamento antes da mudança foi corrompida")
    if pk_push2["location_dest_id"][0] != loc_b or abs(saldo_b - 4) > 1e-6:
        falhas.append("Novo fluxo não seguiu a regra atualizada para DestB")

    return " | ".join(obtido), falhas


# ---------- TC-12: Drop-shipping ----------
def tc12(page, rpc, prints):
    exigir_apps(rpc, ["sale", "purchase", "stock_dropshipping"])
    falhas, obtido = [], []

    fornecedor = garantir_parceiro(rpc, "Fornecedor Teste")
    cliente = garantir_parceiro(rpc, "Cliente Teste")
    rota_drop = rpc.xmlid_res_id("stock_dropshipping", "route_drop_shipping")
    assert rota_drop, "Rota Dropship não encontrada"

    produto, _ = criar_produto(
        rpc,
        "Produto TC12",
        0,
        local_estoque(rpc),
        extra={
            "route_ids": [[6, 0, [rota_drop]]],
            "seller_ids": [[0, 0, {"partner_id": fornecedor, "price": 50.0}]],
        },
    )
    pedido = rpc.create(
        "sale.order",
        {"partner_id": cliente, "order_line": [[0, 0, {"product_id": produto, "product_uom_qty": 3}]]},
    )
    pedido_nome = rpc.call("sale.order", "read", [pedido], fields=["name"])[0]["name"]

    abrir_registro(page, "sale.order", pedido_nome)
    _shot(page, prints, "TC-12", "passo1_antes_confirmar")
    clicar_botao(page, ["Confirmar", "Confirm"])
    page.wait_for_timeout(2500)
    _shot(page, prints, "TC-12", "passo2_confirmado")

    pos = rpc.call("purchase.order", "search_read", [["origin", "ilike", pedido_nome]], fields=["id", "name", "partner_id"])
    obtido.append(f"Pedido {pedido_nome} -> PO(s) gerados: {[p['name'] for p in pos]}")
    if not pos:
        falhas.append("Nenhum pedido de compra dropship gerado automaticamente")
    elif pos[0]["partner_id"][0] != fornecedor:
        falhas.append(f"Fornecedor incorreto no PO: {pos[0]['partner_id']}")

    return " | ".join(obtido), falhas


# ---------- TC-13: Rotas concorrentes (produto vs armazém) ----------
def tc13(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_multi_locations=True, group_stock_adv_location=True)

    wh_loc = local_estoque(rpc)
    parent_loc = rpc.call("stock.location", "read", [wh_loc], fields=["location_id"])[0]["location_id"][0]
    suf = int(time.time())
    loc_meio = rpc.create("stock.location", {"name": f"TC13 Meio {suf}", "location_id": parent_loc, "usage": "internal"})
    loc_wh = rpc.create("stock.location", {"name": f"TC13 RotaWH {suf}", "location_id": parent_loc, "usage": "internal"})
    loc_prod = rpc.create("stock.location", {"name": f"TC13 RotaProd {suf}", "location_id": parent_loc, "usage": "internal"})

    tipo_int = rpc.call("stock.picking.type", "search", [["code", "=", "internal"]], limit=1)[0]
    rota_wh = rpc.create("stock.route", {"name": f"Rota Armazem TC13 {suf}", "sequence": 20, "product_selectable": True})
    rota_prod = rpc.create("stock.route", {"name": f"Rota Produto TC13 {suf}", "sequence": 10, "product_selectable": True})

    rpc.create(
        "stock.rule",
        {
            "name": f"Regra WH TC13 {suf}",
            "route_id": rota_wh,
            "sequence": 20,
            "action": "push",
            "picking_type_id": tipo_int,
            "location_src_id": loc_meio,
            "location_dest_id": loc_wh,
            "auto": "manual",
        },
    )
    rpc.create(
        "stock.rule",
        {
            "name": f"Regra Prod TC13 {suf}",
            "route_id": rota_prod,
            "sequence": 10,
            "action": "push",
            "picking_type_id": tipo_int,
            "location_src_id": loc_meio,
            "location_dest_id": loc_prod,
            "auto": "manual",
        },
    )

    produto, _ = criar_produto(
        rpc, "Produto TC13", 10, wh_loc, extra={"route_ids": [[6, 0, [rota_wh, rota_prod]]]}
    )

    destinos = []
    for rodada in (1, 2):
        pk, pk_nome = criar_picking(rpc, "internal", produto, 2, wh_loc, loc_meio, confirmar=True)
        definir_quantidade(rpc, pk, 2)
        abrir_registro(page, "stock.picking", pk_nome)
        clicar_botao(page, ["Validar", "Validate"])
        fechar_modais(page, ["Aplicar", "Apply"])
        page.wait_for_timeout(1500)
        if rodada == 1:
            _shot(page, prints, "TC-13", "passo1_execucao1")
        else:
            _shot(page, prints, "TC-13", "passo2_execucao2")

        pks = rpc.call(
            "stock.picking",
            "search_read",
            [["location_id", "=", loc_meio], ["move_ids.product_id", "=", produto]],
            fields=["name", "location_dest_id"],
            order="id desc",
            limit=1,
        )
        if not pks:
            falhas.append(f"Rodada {rodada}: nenhuma regra push disparou")
        else:
            destinos.append(pks[0]["location_dest_id"][1])

    obtido.append(f"Destinos escolhidos nas 2 execuções: {destinos}")
    if len(destinos) == 2 and destinos[0] != destinos[1]:
        falhas.append(f"Prioridade inconsistente entre execuções: {destinos}")

    return " | ".join(obtido), falhas


# ---------- TC-14: Regras de reposição (orderpoint) ----------
def tc14(page, rpc, prints):
    if not (app_instalado(rpc, "purchase") or app_instalado(rpc, "mrp")):
        raise Bloqueado("Apps não instalados: requer 'purchase' (Compras) ou 'mrp' (Fabricação).")

    falhas, obtido = [], []
    origem = local_estoque(rpc)
    fornecedor = garantir_parceiro(rpc, "Fornecedor Teste")
    extra = {"seller_ids": [[0, 0, {"partner_id": fornecedor, "price": 20.0}]]} if app_instalado(rpc, "purchase") else {}
    rota_buy = rpc.xmlid_res_id("purchase_stock", "route_warehouse0_buy")
    if rota_buy:
        extra["route_ids"] = [[6, 0, [rota_buy]]]

    produto, pnome = criar_produto(rpc, "Produto TC14", 2, origem, extra=extra)
    op = rpc.create(
        "stock.warehouse.orderpoint",
        {"product_id": produto, "location_id": origem, "product_min_qty": 5, "product_max_qty": 15},
    )

    abrir_lista(page, "stock.warehouse.orderpoint", pnome)
    _shot(page, prints, "TC-14", "passo1_orderpoint")
    linha = page.locator(".o_data_row").filter(has_text=pnome).first
    linha.wait_for(state="visible", timeout=10000)
    try:
        linha.locator("button[name='action_replenish']").first.click(timeout=4000)
    except Exception:
        rpc.call("stock.warehouse.orderpoint", "action_replenish", [op])
    page.wait_for_timeout(2000)
    _shot(page, prints, "TC-14", "passo2_apos_reposicao")

    pos = rpc.call(
        "purchase.order.line",
        "search_read",
        [["product_id", "=", produto]],
        fields=["product_qty", "order_id"],
    ) if app_instalado(rpc, "purchase") else []
    obtido.append(f"Linhas de compra geradas: {pos}")
    if not pos:
        falhas.append("Nenhum pedido de compra/reposição foi gerado pelo orderpoint")
    elif abs(sum(p["product_qty"] for p in pos) - 13) > 1e-6:
        falhas.append(f"Quantidade reposta {sum(p['product_qty'] for p in pos)} difere de 13 (15 - 2)")

    return " | ".join(obtido), falhas


# ---------- TC-15: Execução do cron de reposição ----------
def tc15(page, rpc, prints):
    falhas, obtido = [], []
    cron_id = rpc.xmlid_res_id("stock", "ir_cron_scheduler_action")
    if not cron_id:
        crons = rpc.call(
            "ir.cron",
            "search",
            [["name", "ilike", "scheduler"]],
            limit=1,
        )
        cron_id = crons[0] if crons else None
    assert cron_id, "Cron de reposição (stock.ir_cron_scheduler_action) não encontrado"

    cron_info = rpc.call("ir.cron", "read", [cron_id], fields=["name", "active", "lastcall"])[0]
    abrir_formulario_id(page, "ir.cron", cron_id, debug=True)
    _shot(page, prints, "TC-15", "passo1_cron_formulario")

    # Executa 2 vezes para validar execução sem erro e idempotência
    for idx in (1, 2):
        clicar_botao(page, ["Executar manualmente", "Run Manually"])
        page.wait_for_timeout(2000)
        alerta = capturar_alerta(page)
        if alerta:
            falhas.append(f"Execução {idx} exibiu alerta: {alerta}")

    _shot(page, prints, "TC-15", "passo2_apos_execucoes")
    cron_dep = rpc.call("ir.cron", "read", [cron_id], fields=["lastcall"])[0]
    obtido.append(f"Cron '{cron_info['name']}' (ativo={cron_info['active']}), lastcall={cron_dep['lastcall']}")

    return " | ".join(obtido), falhas


# ---------- TC-16: Orderpoint sem fornecedor/rota ----------
def tc16(page, rpc, prints):
    falhas, obtido = [], []
    origem = local_estoque(rpc)
    produto, pnome = criar_produto(rpc, "Produto TC16", 2, origem, extra={"route_ids": [[6, 0, []]]})
    op = rpc.create(
        "stock.warehouse.orderpoint",
        {"product_id": produto, "location_id": origem, "product_min_qty": 5, "product_max_qty": 10},
    )

    abrir_lista(page, "stock.warehouse.orderpoint", pnome)
    _shot(page, prints, "TC-16", "passo1_orderpoint_sem_rota")
    linha = page.locator(".o_data_row").filter(has_text=pnome).first
    linha.wait_for(state="visible", timeout=10000)

    alerta = ""
    try:
        linha.locator("button[name='action_replenish']").first.click(timeout=4000)
        page.wait_for_timeout(2000)
        alerta = capturar_alerta(page)
    except Exception:
        try:
            rpc.call("stock.warehouse.orderpoint", "action_replenish", [op])
        except Exception as exc:
            alerta = str(exc)

    _shot(page, prints, "TC-16", "passo2_alerta_sistema")
    page.keyboard.press("Escape")

    moves_novos = rpc.call(
        "stock.move",
        "search_count",
        [["product_id", "=", produto], ["state", "not in", ["done", "cancel"]]],
    )
    obtido.append(f"Alerta: {alerta or 'nenhum'} | Movimentos pendentes criados: {moves_novos}")
    if not alerta:
        falhas.append("Sistema não exibiu alerta claro para reposição sem fornecedor/rota")
    if moves_novos:
        falhas.append(f"Criou {moves_novos} movimento(s) incompleto(s) mesmo sem rota/fornecedor")

    return " | ".join(obtido), falhas


# ---------- TC-17: Hierarquia de localizações pai/filho ----------
def tc17(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_multi_locations=True)

    wh_loc = local_estoque(rpc)
    parent_loc = rpc.call("stock.location", "read", [wh_loc], fields=["location_id"])[0]["location_id"][0]
    suf = int(time.time())

    dep = rpc.create("stock.location", {"name": f"Depósito TC17 {suf}", "location_id": parent_loc, "usage": "view"})
    zona = rpc.create("stock.location", {"name": f"Zona TC17 {suf}", "location_id": dep, "usage": "view"})
    prat1 = rpc.create("stock.location", {"name": f"Prateleira 1 TC17 {suf}", "location_id": zona, "usage": "internal"})
    prat2 = rpc.create("stock.location", {"name": f"Prateleira 2 TC17 {suf}", "location_id": zona, "usage": "internal"})

    produto, pnome = criar_produto(rpc, "Produto TC17", 10, prat1)
    pk, pk_nome = criar_picking(rpc, "internal", produto, 4, prat1, prat2, confirmar=True)
    definir_quantidade(rpc, pk, 4)

    abrir_registro(page, "stock.picking", pk_nome)
    _shot(page, prints, "TC-17", "passo1_mover_entre_filhas")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(1500)

    abrir_lista(page, "stock.quant", pnome)
    _shot(page, prints, "TC-17", "passo2_saldos_filhas_e_pai")

    s1 = rpc.estoque(produto, prat1)
    s2 = rpc.estoque(produto, prat2)
    s_pai = rpc.estoque(produto, dep)
    obtido.append(f"Prateleira 1: {s1} | Prateleira 2: {s2} | Agregado Depósito pai: {s_pai}")
    if abs(s1 - 6) > 1e-6 or abs(s2 - 4) > 1e-6:
        falhas.append(f"Saldos nas filhas incorretos: P1={s1} (esp. 6), P2={s2} (esp. 4)")
    if abs(s_pai - (s1 + s2)) > 1e-6:
        falhas.append(f"Agregado na localização pai ({s_pai}) difere da soma ({s1 + s2})")

    return " | ".join(obtido), falhas


# ---------- TC-18: Regressão ao arquivar/renomear localização em uso ----------
def tc18(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_multi_locations=True, group_stock_adv_location=True)

    wh_loc = local_estoque(rpc)
    parent_loc = rpc.call("stock.location", "read", [wh_loc], fields=["location_id"])[0]["location_id"][0]
    suf = int(time.time())
    prod_tc18, _ = criar_produto(rpc, "Produto TC18", 0, wh_loc)
    loc_id = rpc.create("stock.location", {"name": f"Loc TC18 {suf}", "location_id": parent_loc, "usage": "internal"})
    put_id = rpc.create("stock.putaway.rule", {"location_in_id": wh_loc, "location_out_id": loc_id, "product_id": prod_tc18})

    # Renomeia e tenta arquivar via UI
    novo_nome = f"Loc TC18 Renomeada {suf}"
    rpc.call("stock.location", "write", [loc_id], {"name": novo_nome})
    abrir_formulario_id(page, "stock.location", loc_id)
    _shot(page, prints, "TC-18", "passo1_localizacao_renomeada")

    alerta = ""
    try:
        page.locator(".o_cp_action_menus button").first.click(timeout=4000)
        page.get_by_role("menuitem", name="Arquivar").or_(page.get_by_role("menuitem", name="Archive")).first.click(timeout=3000)
        fechar_modais(page, ["Arquivar", "Archive", "Confirmar", "Confirm", "Ok"])
        page.wait_for_timeout(1500)
        alerta = capturar_alerta(page)
    except Exception as exc:
        try:
            rpc.call("stock.location", "write", [loc_id], {"active": False})
        except Exception as exc2:
            alerta = str(exc2)
        else:
            if not alerta:
                alerta = f"Arquivamento executado sem menu Ação ({exc})"

    _shot(page, prints, "TC-18", "passo2_apos_arquivar")
    loc_state = rpc.call("stock.location", "read", [loc_id], fields=["active", "name"], context={"active_test": False})[0]
    put_state = rpc.call("stock.putaway.rule", "read", [put_id], fields=["active", "location_out_id"], context={"active_test": False})[0]

    obtido.append(
        f"Loc active={loc_state['active']}, name='{loc_state['name']}' | Putaway active={put_state['active']} | Alerta: {alerta or 'nenhum'}"
    )
    if not put_state["location_out_id"]:
        falhas.append("Regra de putaway perdeu a referência de localização após renomear/arquivar")

    return " | ".join(obtido), falhas


# ---------- TC-19: Multiempresa e segregação de localizações ----------
def tc19(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_multi_locations=True)

    emp1 = rpc.call("res.company", "search", [], order="id asc", limit=1)[0]
    emp2_res = rpc.call("res.company", "search", [["name", "=", "Empresa Teste TC19"]], limit=1)
    emp2 = emp2_res[0] if emp2_res else rpc.create("res.company", {"name": "Empresa Teste TC19"})

    loc_emp1_nome = f"Loc Privada Emp1 {int(time.time())}"
    rpc.create("stock.location", {"name": loc_emp1_nome, "usage": "internal", "company_id": emp1})

    _, login_emp2, senha_emp2 = garantir_usuario_teste(
        rpc, "operador_tc19_emp2", "Teste@123", company_id=emp2
    )
    rpc_emp2 = OdooRPC(login_emp2, senha_emp2)
    visiveis_rpc = rpc_emp2.call("stock.location", "search_count", [["name", "=", loc_emp1_nome]])

    ctx_b = page.context.browser.new_context(viewport={"width": 1440, "height": 900})
    try:
        page_b = ctx_b.new_page()
        login(page_b, login_emp2, senha_emp2)
        abrir_lista(page_b, "stock.location", loc_emp1_nome)
        _shot(page_b, prints, "TC-19", "passo1_visibilidade_empresa2")
        linhas_ui = page_b.locator(".o_data_row").filter(has_text=loc_emp1_nome).count()
    finally:
        ctx_b.close()

    obtido.append(f"Loc Empresa 1: '{loc_emp1_nome}' | Visível para usuário Empresa 2 -> RPC={visiveis_rpc}, UI={linhas_ui}")
    if visiveis_rpc > 0 or linhas_ui > 0:
        falhas.append("Vazamento multiempresa: usuário restrito à Empresa 2 visualizou localização da Empresa 1")

    return " | ".join(obtido), falhas


# ---------- TC-20: Rastreabilidade completa por lote ----------
def tc20(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_production_lot=True)

    origem = local_estoque(rpc)
    fornecedor = rpc.call("stock.location", "search", [["usage", "=", "supplier"]], limit=1)[0]
    cliente = rpc.call("stock.location", "search", [["usage", "=", "customer"]], limit=1)[0]
    garantir_parceiro(rpc, "Fornecedor Teste")
    garantir_parceiro(rpc, "Cliente Teste")

    lote_nome = f"LOTE-001-{int(time.time()) % 10000}"
    produto, _ = criar_produto(rpc, "Produto TC20", 0, origem, tracking="lot")

    # 1) Receber 10 un com LOTE-001
    pk_in1, pk_in1_nome = criar_picking(rpc, "incoming", produto, 10, fornecedor, origem, confirmar=True)
    mv1 = rpc.call("stock.move", "search", [["picking_id", "=", pk_in1]], limit=1)[0]
    ml1 = rpc.call("stock.move.line", "search", [["move_id", "=", mv1]], limit=1)
    if ml1:
        rpc.call("stock.move.line", "write", ml1, {"lot_name": lote_nome, "quantity": 10})
    else:
        rpc.create(
            "stock.move.line",
            {
                "move_id": mv1,
                "picking_id": pk_in1,
                "product_id": produto,
                "location_id": fornecedor,
                "location_dest_id": origem,
                "lot_name": lote_nome,
                "quantity": 10,
            },
        )
    if rpc.tem_campo("stock.move", "picked"):
        rpc.call("stock.move", "write", [mv1], {"picked": True})

    abrir_registro(page, "stock.picking", pk_in1_nome)
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(1500)
    _shot(page, prints, "TC-20", "passo1_recebimento_com_lote")

    # 2) Tentar validar outro recebimento sem informar lote
    pk_in2, pk_in2_nome = criar_picking(rpc, "incoming", produto, 5, fornecedor, origem, confirmar=True)
    definir_quantidade(rpc, pk_in2, 5)
    abrir_registro(page, "stock.picking", pk_in2_nome)
    clicar_botao(page, ["Validar", "Validate"])
    page.wait_for_timeout(2000)
    alerta_sem_lote = capturar_alerta(page)
    _shot(page, prints, "TC-20", "passo2_bloqueio_sem_lote")
    page.keyboard.press("Escape")
    estado_in2 = rpc.call("stock.picking", "read", [pk_in2], fields=["state"])[0]["state"]
    if estado_in2 == "done":
        falhas.append("Sistema validou recebimento de produto rastreado sem informar o lote")

    # 3) Entregar 4 un de LOTE-001
    lote_id = rpc.call(
        "stock.lot", "search", [["name", "=", lote_nome], ["product_id", "=", produto]], limit=1
    )[0]
    pk_out, pk_out_nome = criar_picking(rpc, "outgoing", produto, 4, origem, cliente, confirmar=True)
    mls_out = rpc.call("stock.move.line", "search", [["picking_id", "=", pk_out]])
    if mls_out:
        rpc.call("stock.move.line", "write", mls_out, {"lot_id": lote_id, "quantity": 4})
    if rpc.tem_campo("stock.move", "picked"):
        mv_out = rpc.call("stock.move", "search", [["picking_id", "=", pk_out]])
        rpc.call("stock.move", "write", mv_out, {"picked": True})

    abrir_registro(page, "stock.picking", pk_out_nome)
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(1500)
    _shot(page, prints, "TC-20", "passo3_entrega_lote")

    # 4) Consultar lote e abrir rastreabilidade
    abrir_formulario_id(page, "stock.lot", lote_id)
    try:
        clicar_botao(page, ["Rastreabilidade", "Traceability"], timeout=4000)
        page.wait_for_timeout(1500)
    except Exception:
        pass
    _shot(page, prints, "TC-20", "passo4_rastreabilidade_lote")

    saldo_lote = sum(
        q["quantity"]
        for q in rpc.call(
            "stock.quant",
            "search_read",
            [["product_id", "=", produto], ["lot_id", "=", lote_id], ["location_id", "child_of", origem]],
            fields=["quantity"],
        )
    )
    obtido.append(
        f"Lote {lote_nome}: saldo={saldo_lote} (esperado 6) | Sem lote bloqueado={estado_in2 != 'done'} ({alerta_sem_lote[:80]})"
    )
    if abs(saldo_lote - 6) > 1e-6:
        falhas.append(f"Saldo final de {lote_nome} esperado 6, obtido {saldo_lote}")

    return " | ".join(obtido), falhas


# ---------- TC-21: Movimentação de pacotes ----------
def tc21(page, rpc, prints):
    falhas, obtido = [], []
    habilitar_config_estoque(rpc, group_stock_tracking_lot=True, group_stock_multi_locations=True)

    wh_loc = local_estoque(rpc)
    parent_loc = rpc.call("stock.location", "read", [wh_loc], fields=["location_id"])[0]["location_id"][0]
    suf = int(time.time())
    loc_a = rpc.create("stock.location", {"name": f"Loc A TC21 {suf}", "location_id": parent_loc, "usage": "internal"})
    loc_b = rpc.create("stock.location", {"name": f"Loc B TC21 {suf}", "location_id": parent_loc, "usage": "internal"})

    produto, _ = criar_produto(rpc, "Produto TC21", 0, loc_a)
    pack_id = rpc.create("stock.quant.package", {"name": f"PACK-TC21-{suf}"})
    quant = rpc.create(
        "stock.quant",
        {
            "product_id": produto,
            "location_id": loc_a,
            "package_id": pack_id,
            "inventory_quantity": 10,
        },
        context={"inventory_mode": True},
    )
    rpc.call("stock.quant", "action_apply_inventory", [quant])

    pk, pk_nome = criar_picking(rpc, "internal", produto, 10, loc_a, loc_b, confirmar=True)
    mls = rpc.call("stock.move.line", "search", [["picking_id", "=", pk]])
    if mls:
        rpc.call(
            "stock.move.line",
            "write",
            mls,
            {"package_id": pack_id, "result_package_id": pack_id, "quantity": 10},
        )
    if rpc.tem_campo("stock.move", "picked"):
        mvs = rpc.call("stock.move", "search", [["picking_id", "=", pk]])
        rpc.call("stock.move", "write", mvs, {"picked": True})

    abrir_registro(page, "stock.picking", pk_nome)
    _shot(page, prints, "TC-21", "passo1_antes_validar_pacote")
    clicar_botao(page, ["Validar", "Validate"])
    fechar_modais(page, ["Aplicar", "Apply"])
    page.wait_for_timeout(1500)
    _shot(page, prints, "TC-21", "passo2_pacote_validado")

    abrir_formulario_id(page, "stock.quant.package", pack_id)
    _shot(page, prints, "TC-21", "passo3_conteudo_pacote")

    pack_info = rpc.call("stock.quant.package", "read", [pack_id], fields=["name", "location_id"])[0]
    saldo_a = rpc.estoque(produto, loc_a)
    saldo_b = rpc.estoque(produto, loc_b)
    obtido.append(
        f"Pacote {pack_info['name']} -> local={pack_info['location_id']} | Loc A={saldo_a}, Loc B={saldo_b}"
    )
    if not pack_info["location_id"] or pack_info["location_id"][0] != loc_b:
        falhas.append(f"Pacote não está na Loc B (local atual: {pack_info['location_id']})")
    if abs(saldo_a) > 1e-6 or abs(saldo_b - 10) > 1e-6:
        falhas.append(f"Saldos incorretos após movimentação: Loc A={saldo_a}, Loc B={saldo_b}")

    return " | ".join(obtido), falhas


TODOS_OS_CASOS = [
    ("TC-01", tc01),
    ("TC-02", tc02),
    ("TC-03", tc03),
    ("TC-04", tc04),
    ("TC-05", tc05),
    ("TC-06", tc06),
    ("TC-07", tc07),
    ("TC-08", tc08),
    ("TC-09", tc09),
    ("TC-10", tc10),
    ("TC-11", tc11),
    ("TC-12", tc12),
    ("TC-13", tc13),
    ("TC-14", tc14),
    ("TC-15", tc15),
    ("TC-16", tc16),
    ("TC-17", tc17),
    ("TC-18", tc18),
    ("TC-19", tc19),
    ("TC-20", tc20),
    ("TC-21", tc21),
]
