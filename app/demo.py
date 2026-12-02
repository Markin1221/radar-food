"""Cliente falso para testar o sistema sem token (DEMO_MODE=1). Preços variam a cada checagem."""
import random


class DemoClient:
    def __init__(self, *a, **k):
        self.tick = 0

    async def addresses(self):
        return [{"coordinates": {"latitude": -8.0476, "longitude": -34.877}}]

    async def my_items(self, merchant_id):
        self.tick += 1
        rnd = random.Random(self.tick)
        base = [("Smash Duplo", 32.9), ("Combo Smash + Fritas", 44.9), ("Milkshake Ovomaltine", 19.9)]
        out = []
        for n, (name, p) in enumerate(base):
            promo = rnd.random() < 0.35
            out.append({"id": f"{merchant_id[:8]}-{n}", "name": name,
                        "unitPrice": round(p * (0.8 if promo else 1), 2),
                        "unitOriginalPrice": p if promo else None, "availability": "AVAILABLE"})
        return out

    async def merchant_live(self, merchant_id, lat, lon):
        return {"name": "Loja Demo", "available": True, "deliveryTime": 35, "deliveryFee": {"value": 599},
                "minimumOrderValue": 20}

    async def vouchers(self, lat, lon):
        return [
            {"id": "v1", "code": "DEMO15", "status": "AVAILABLE", "expiresAt": "2026-12-31T02:59:59Z",
             "campaign": {"code": "X", "promoDescription": "R$ 15 off em restaurantes", "vertical": "RESTAURANT",
                          "promoTerms": ["Pedido mínimo de R$ 40"], "effects": [{"type": "FIXED", "value": 1500}]}},
            {"id": "v2", "code": "CLUBE20", "status": "AVAILABLE", "expiresAt": "2026-12-02T18:30:20.5Z",
             "campaign": {"code": "CLUBE20", "promoDescription": "20% off no Clube", "vertical": "RESTAURANT",
                          "promoTerms": ["Válido 1x"], "effects": [{"type": "PERCENT", "value": 20, "maxCredit": 25}]}},
            {"id": "v3", "code": "MERC10", "status": "AVAILABLE", "expiresAt": "2026-12-05T02:59:59Z",
             "campaign": {"code": "M", "promoDescription": "R$ 10 off no mercado", "vertical": "MARKET",
                          "promoTerms": [], "effects": [{"type": "FIXED", "value": 1000}]}},
        ]

    async def close(self):
        pass
