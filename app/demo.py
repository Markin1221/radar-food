"""
demo.py — Cliente FALSO do iFood, usado quando DEMO_MODE=1.

Serve para testar o site e os alertas sem token. Tem os mesmos métodos do
IfoodClient (ifood.py) e devolve dados no mesmo formato da API real.
A cada chamada de my_items, os preços mudam (às vezes entram em promoção).
"""
import random


class DemoClient:
    def __init__(self):
        self.rodada = 0  # muda os preços a cada checagem

    async def addresses(self):
        return [{"coordinates": {"latitude": -8.0476, "longitude": -34.877}}]  # Recife

    async def my_items(self, merchant_id):
        self.rodada += 1
        sorteio = random.Random(self.rodada)
        cardapio = [("Smash Duplo", 32.9), ("Combo Smash + Fritas", 44.9), ("Milkshake Ovomaltine", 19.9)]
        itens = []
        for n, (nome, preco) in enumerate(cardapio):
            promo = sorteio.random() < 0.35  # 35% de chance de estar em promoção
            itens.append({
                "id": f"{merchant_id[:8]}-{n}",
                "name": nome,
                "unitPrice": round(preco * (0.8 if promo else 1), 2),
                "unitOriginalPrice": preco if promo else None,
                "availability": "AVAILABLE",
            })
        return itens

    async def merchant_live(self, merchant_id, lat, lon):
        return {"name": "Loja Demo", "available": True, "deliveryTime": 35}

    async def vouchers(self, lat, lon):
        def cupom(id_, codigo, desc, vertical, efeito, expira, regras=()):
            return {"id": id_, "code": codigo, "status": "AVAILABLE", "expiresAt": expira,
                    "campaign": {"code": codigo, "promoDescription": desc, "vertical": vertical,
                                 "promoTerms": list(regras), "effects": [efeito]}}
        return [
            cupom("v1", "DEMO15", "R$ 15 off em restaurantes", "RESTAURANT",
                  {"type": "FIXED", "value": 1500}, "2026-12-31T02:59:59Z", ["Pedido mínimo de R$ 40"]),
            cupom("v2", "CLUBE20", "20% off no Clube", "RESTAURANT",
                  {"type": "PERCENT", "value": 20, "maxCredit": 25}, "2026-12-02T18:30:20.5Z", ["Válido 1x"]),
            cupom("v3", "MERC10", "R$ 10 off no mercado", "MARKET",
                  {"type": "FIXED", "value": 1000}, "2026-12-05T02:59:59Z"),
        ]

    async def close(self):
        pass
