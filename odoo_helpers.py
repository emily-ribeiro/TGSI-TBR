"""Utilitários compartilhados de RPC (JSON-RPC) e Playwright para Odoo 19."""
import json
import os
import time
import urllib.request

URL = os.environ.get("ODOO_URL", "http://localhost:8069")
DB = os.environ.get("ODOO_DB", "emiodoo")
USER = os.environ["ODOO_USER"]
PASS = os.environ["ODOO_PASS"]

ACOES = {
    "sale.order": "sale.action_quotations_with_onboarding",
    "stock.picking": "stock.action_picking_tree_all",
    "stock.quant": "stock.action_view_inventory_tree",
    "stock.lot": "stock.action_production_lot_form",
    "stock.quant.package": "stock.action_package_view",
    "stock.location": "stock.action_location_form",
    "stock.warehouse.orderpoint": "stock.action_orderpoint",
    "stock.route": "stock.action_routes_form",
    "ir.cron": "base.ir_cron_act",
}


class Bloqueado(Exception):
    """Pré-condição de ambiente não atendida (ex.: app não instalado)."""


class OdooRPC:
    def __init__(self, login_user=USER, login_pass=PASS):
        self._req_id = 0
        self.user = login_user
        self.password = login_pass
        self.uid = self._jsonrpc("common", "authenticate", DB, self.user, self.password, {})
        if not self.uid:
            raise RuntimeError(
                f"Falha na autenticação RPC para usuário '{self.user}' no banco '{DB}'."
            )
        self._campos = {}

    def _jsonrpc(self, service, method, *args):
        self._req_id += 1
        payload = json.dumps({
            "jsonrpc": "2.0",
            "method": "call",
            "params": {"service": service, "method": method, "args": list(args)},
            "id": self._req_id,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{URL}/jsonrpc",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if "error" in data:
            err = data["error"]
            msg = err.get("data", {}).get("message") or err.get("message") or str(err)
            raise RuntimeError(f"Erro RPC Odoo: {msg}")
        return data.get("result")

    def call(self, model, method, *args, **kw):
        return self._jsonrpc(
            "object", "execute_kw", DB, self.uid, self.password, model, method, list(args), kw
        )

    def create(self, model, vals, **kw):
        """Cria UM registro e devolve o id."""
        r = self.call(model, "create", vals, **kw)
        return r[0] if isinstance(r, list) else r

    def tem_campo(self, model, campo):
        """True se o campo existe nesta versão/instalação do Odoo."""
        if model not in self._campos:
            try:
                self._campos[model] = set(self.call(model, "fields_get", attributes=["type"]).keys())
            except Exception:
                self._campos[model] = set()
        return campo in self._campos[model]

    def xmlid_res_id(self, module, name):
        res = self.call(
            "ir.model.data",
            "search_read",
            [["module", "=", module], ["name", "=", name]],
            fields=["res_id"],
            limit=1,
        )
        return res[0]["res_id"] if res else None

    def estoque(self, produto_id, local_id):
        quants = self.call(
            "stock.quant",
            "search_read",
            [["product_id", "=", produto_id], ["location_id", "child_of", local_id]],
            fields=["quantity"],
        )
        return sum(q["quantity"] for q in quants)

    def reservado(self, produto_id, local_id):
        """Quantidade reservada do produto na localização."""
        dom = [["product_id", "=", produto_id], ["location_id", "child_of", local_id]]
        if self.tem_campo("stock.quant", "reserved_quantity"):
            q = self.call("stock.quant", "search_read", dom, fields=["reserved_quantity"])
            return sum(x["reserved_quantity"] for x in q)
        ml = self.call(
            "stock.move.line",
            "search_read",
            dom + [["state", "in", ["assigned", "partially_available"]]],
            fields=["quantity"],
        )
        return sum(x["quantity"] for x in ml)


def exigir_apps(rpc, apps):
    instalados = {
        m["name"]
        for m in rpc.call(
            "ir.module.module",
            "search_read",
            [["name", "in", apps], ["state", "=", "installed"]],
            fields=["name"],
        )
    }
    faltando = sorted(set(apps) - instalados)
    if faltando:
        raise Bloqueado(f"Apps não instalados: {', '.join(faltando)}")


def app_instalado(rpc, nome):
    return bool(
        rpc.call(
            "ir.module.module",
            "search_count",
            [["name", "=", nome], ["state", "=", "installed"]],
        )
    )


def habilitar_config_estoque(rpc, **flags):
    """Habilita flags booleanas em res.config.settings (ex.: lotes, pacotes, localizações)."""
    vals = {k: v for k, v in flags.items() if rpc.tem_campo("res.config.settings", k)}
    if not vals:
        return False
    cfg_id = rpc.create("res.config.settings", vals)
    rpc.call("res.config.settings", "execute", [cfg_id])
    return True


# ---------- Utilitários de tela (Playwright) ----------
def login(page, user=USER, password=PASS):
    page.goto(f"{URL}/web/login?db={DB}")
    page.fill("input[name=login]", user)
    page.fill("input[name=password]", password)
    page.click("button[type=submit]")
    page.wait_for_selector(".o_main_navbar", timeout=20000)


def clicar_botao(page, nomes, timeout=5000):
    """Clica no primeiro botão encontrado (português ou inglês)."""
    for n in nomes:
        try:
            page.get_by_role("button", name=n, exact=True).first.click(timeout=timeout)
            return n
        except Exception:
            continue
    raise RuntimeError(f"Botão não encontrado: {nomes}")


def fechar_modais(page, textos):
    """Clica, em ordem, nos botões de diálogos opcionais que aparecerem."""
    page.wait_for_timeout(800)
    for texto in textos:
        try:
            page.locator(".modal").get_by_role("button", name=texto).first.click(timeout=1800)
            page.wait_for_timeout(700)
        except Exception:
            pass


def capturar_alerta(page):
    """Extrai texto de modal de erro/aviso ou notificação toast do Odoo."""
    modal = page.locator(".modal")
    if modal.count():
        return " ".join(modal.first.inner_text().split())
    notif = page.locator(".o_notification")
    if notif.count():
        return " ".join(notif.first.inner_text().split())
    return ""


def limpar_filtros_e_buscar(page, busca):
    for _ in range(5):
        rm = page.locator(".o_searchview .o_facet_remove")
        if rm.count() == 0:
            break
        rm.first.click()
        page.wait_for_timeout(350)
    campo = page.locator(".o_searchview_input")
    campo.wait_for(state="visible", timeout=10000)
    campo.fill(busca)
    campo.press("Enter")
    page.wait_for_timeout(1000)


def abrir_lista(page, modelo, busca=None):
    """Abre a lista do modelo, limpa filtros padrão e busca pelo texto (se informado)."""
    acao = ACOES[modelo]
    page.goto(f"{URL}/odoo/action-{acao}")
    page.wait_for_selector(".o_list_view, .o_kanban_view", timeout=15000)
    if busca:
        limpar_filtros_e_buscar(page, busca)


def abrir_registro(page, modelo, nome):
    """Abre a lista, busca pelo nome e abre o formulário do registro."""
    abrir_lista(page, modelo, nome)
    linha = page.locator(".o_data_row").filter(has_text=nome).first
    linha.wait_for(state="visible", timeout=10000)
    linha.click()
    page.wait_for_selector(".o_form_view", timeout=10000)


def abrir_formulario_id(page, modelo, res_id, debug=False):
    """Abre diretamente o formulário de um registro por modelo e id."""
    prefixo = f"{URL}/web?debug=1" if debug else f"{URL}/web"
    page.goto(f"{prefixo}#id={res_id}&model={modelo}&view_type=form")
    page.wait_for_selector(".o_form_view", timeout=15000)
    page.wait_for_timeout(800)


# ---------- Dados de teste ----------
def local_estoque(rpc):
    wh = rpc.call("stock.warehouse", "search_read", [], fields=["lot_stock_id"], limit=1)[0]
    return wh["lot_stock_id"][0]


def garantir_parceiro(rpc, nome):
    p = rpc.call("res.partner", "search", [["name", "=", nome]], limit=1)
    return p[0] if p else rpc.create("res.partner", {"name": nome})


def criar_produto(rpc, nome, qtd, local_id, tracking="none", extra=None):
    """Cria produto armazenável com saldo `qtd` na localização. Devolve (product_id, nome)."""
    nome_completo = f"{nome} {int(time.time() * 1000) % 10000000}"
    vals = {"name": nome_completo, "type": "consu"}
    if rpc.tem_campo("product.template", "is_storable"):
        vals["is_storable"] = True
    if tracking != "none" and rpc.tem_campo("product.template", "tracking"):
        vals["tracking"] = tracking
    if extra:
        vals.update(extra)
    template = rpc.create("product.template", vals)
    produto = rpc.call(
        "product.template", "read", [template], fields=["product_variant_id"]
    )[0]["product_variant_id"][0]
    if qtd and tracking == "none":
        quant = rpc.create(
            "stock.quant",
            {"product_id": produto, "location_id": local_id, "inventory_quantity": qtd},
            context={"inventory_mode": True},
        )
        rpc.call("stock.quant", "action_apply_inventory", [quant])
    return produto, nome_completo


def ajustar_estoque_lote(rpc, produto_id, local_id, lote_nome, qtd):
    lote_id = rpc.create("stock.lot", {"name": lote_nome, "product_id": produto_id})
    quant = rpc.create(
        "stock.quant",
        {
            "product_id": produto_id,
            "location_id": local_id,
            "lot_id": lote_id,
            "inventory_quantity": qtd,
        },
        context={"inventory_mode": True},
    )
    rpc.call("stock.quant", "action_apply_inventory", [quant])
    return lote_id, quant


def criar_picking(rpc, code, produto_id, qtd, origem_id, destino_id, warehouse_id=None, confirmar=True):
    """Cria uma transferência ('incoming', 'outgoing', 'internal') e opcionalmente confirma/reserva."""
    dom_tipo = [["code", "=", code]]
    if warehouse_id:
        dom_tipo.append(["warehouse_id", "=", warehouse_id])
    tipo = rpc.call("stock.picking.type", "search_read", dom_tipo, fields=["id"], limit=1)
    if not tipo:
        tipo = rpc.call("stock.picking.type", "search_read", [["code", "=", code]], fields=["id"], limit=1)
    move = {
        "product_id": produto_id,
        "product_uom_qty": qtd,
        "location_id": origem_id,
        "location_dest_id": destino_id,
    }
    if rpc.tem_campo("stock.move", "name"):
        move["name"] = "Teste automatizado"
    pk = rpc.create(
        "stock.picking",
        {
            "picking_type_id": tipo[0]["id"],
            "location_id": origem_id,
            "location_dest_id": destino_id,
            "move_ids": [[0, 0, move]],
        },
    )
    if confirmar:
        rpc.call("stock.picking", "action_confirm", [pk])
        rpc.call("stock.picking", "action_assign", [pk])
    nome = rpc.call("stock.picking", "read", [pk], fields=["name"])[0]["name"]
    return pk, nome


def criar_entrega(rpc, produto_id, qtd, origem_id):
    cliente = rpc.call("stock.location", "search", [["usage", "=", "customer"]], limit=1)[0]
    return criar_picking(rpc, "outgoing", produto_id, qtd, origem_id, cliente, confirmar=True)


def definir_quantidade(rpc, picking_id, qtd):
    """Define a quantidade feita nos movimentos da transferência."""
    mv = rpc.call("stock.move", "search_read", [["picking_id", "=", picking_id]], fields=["id"])
    vals = {"quantity": qtd}
    if rpc.tem_campo("stock.move", "picked"):
        vals["picked"] = True
    rpc.call("stock.move", "write", [m["id"] for m in mv], vals)


def garantir_usuario_teste(rpc, login_nome="operador_teste2", senha="Teste@123", company_id=None):
    """Cria ou atualiza um usuário interno com acesso completo a Inventário."""
    u = rpc.call("res.users", "search", [["login", "=", login_nome]], limit=1)
    grupo_stock = rpc.xmlid_res_id("stock", "group_stock_manager")
    grupo_internal = rpc.xmlid_res_id("base", "group_user")
    grupos = [g for g in (grupo_internal, grupo_stock) if g]
    campo_grupo = "group_ids" if rpc.tem_campo("res.users", "group_ids") else "groups_id"

    if u:
        uid = u[0]
        vals = {"password": senha}
        if company_id:
            vals["company_id"] = company_id
            if rpc.tem_campo("res.users", "company_ids"):
                vals["company_ids"] = [[6, 0, [company_id]]]
        rpc.call("res.users", "write", [uid], vals)
        return uid, login_nome, senha

    vals = {
        "name": f"Operador Teste ({login_nome})",
        "login": login_nome,
        "password": senha,
        campo_grupo: [[6, 0, grupos]],
    }
    if company_id:
        vals["company_id"] = company_id
        if rpc.tem_campo("res.users", "company_ids"):
            vals["company_ids"] = [[6, 0, [company_id]]]
    uid = rpc.create("res.users", vals)
    return uid, login_nome, senha
