import os, xmlrpc.client

URL = "http://localhost:8069"
DB = "emiodoo"
USER, PASS = os.environ["ODOO_USER"], os.environ["ODOO_PASS"]

uid = xmlrpc.client.ServerProxy(f"{URL}/xmlrpc/2/common").authenticate(DB, USER, PASS, {})
m = xmlrpc.client.ServerProxy(f"{URL}/xmlrpc/2/object")

def call(model, method, *a, **kw):
    return m.execute_kw(DB, uid, PASS, model, method, list(a), kw)

CAMPOS = {
    "product.template": ["type", "is_storable", "invoice_policy", "list_price"],
    "stock.picking": ["state", "backorder_id", "move_ids", "move_line_ids"],
    "stock.move": ["quantity", "product_uom_qty", "state", "picking_id"],
    "stock.move.line": ["quantity", "state", "picking_id", "move_id"],
    "sale.order": ["state", "picking_ids", "invoice_ids"],
    "sale.order.line": ["qty_delivered", "qty_to_invoice", "qty_invoiced"],
    "sale.advance.payment.inv": ["advance_payment_method"],
    "account.move.line": ["sale_line_ids", "display_type", "quantity"],
}

print("=== Idioma do usuário ===")
print(call("res.users", "read", [uid], fields=["lang"])[0]["lang"])

print("\n=== Apps instalados ===")
mods = call("ir.module.module", "search_read",
            [["name", "in", ["sale", "sale_management", "stock", "account", "contacts"]],
             ["state", "=", "installed"]], fields=["name"])
print(sorted(x["name"] for x in mods))

print("\n=== Campos ===")
for modelo, campos in CAMPOS.items():
    try:
        existentes = call(modelo, "fields_get", attributes=["type"])
        print(modelo)
        for c in campos:
            print("   ", c, "OK" if c in existentes else "NÃO EXISTE")
    except Exception as e:
        print(modelo, "ERRO:", str(e)[-150:])

print("\n=== Ações usadas para abrir listas ===")
for modulo, nome in [("sale", "action_quotations_with_onboarding"),
                     ("sale", "action_orders"),
                     ("stock", "action_picking_tree_all")]:
    r = call("ir.model.data", "search_read",
             [["module", "=", modulo], ["name", "=", nome]], fields=["res_id"])
    print(f"{modulo}.{nome}:", "OK" if r else "NÃO EXISTE")