"""Links Part 4 to Parts 1 and 3: draft video titles, descriptions and tags from what customers said.

Rules only, no invented claims. Anything the brand must fill in (price, cities, sizes) is left as a
[bracketed placeholder]; ``placeholders_left`` lets the page warn before scheduling.
"""
from __future__ import annotations

import re

LIKE_WORDS = {
    "design_style": "the design", "material_quality": "the material", "quality": "the quality",
    "durability": "how long it lasts", "comfort": "comfort", "fit_size": "the fit", "color": "the colours",
    "packaging": "the packaging", "price_value": "the value", "value": "the value",
    "delivery": "fast delivery", "service": "the service",
}
NEED_LINES = [   # topic, minimum share (%), line to add
    ("price_inquiry", 8.0, "Price: [add your price]"),
    ("discount", 6.0, "Offer: [add the offer and its end date]"),
    ("delivery", 4.0, "Delivery: [add cities and days]"),
    ("availability", 6.0, "Available in: [add cities / stock]"),
    ("sizing", 4.0, "Sizes: [add sizes or a size-chart link]"),
    ("purchase_interest", 4.0, "Order: [add your WhatsApp / DM / shop link]"),
]
PLACEHOLDER = re.compile(r"\[[^\]]{2,80}\]")


def placeholders_left(text: str) -> list[str]:
    return PLACEHOLDER.findall(text or "")


def liked_aspects(part1, minimum: int = 3, limit: int = 3) -> list[str]:
    """Aspects customers praise most in a Part 1 analysis (needs at least ``minimum`` positive mentions)."""
    if part1 is None or getattr(part1, "aspect_rows", None) is None or len(part1.aspect_rows) == 0:
        return []
    from src.aspect_analysis import top_likes
    likes = top_likes(part1.aspect_rows)
    out = []
    for _, r in likes.iterrows():
        if int(r["positive_mentions"]) >= minimum and r["aspect"] in LIKE_WORDS:
            out.append(r["aspect"])
        if len(out) == limit:
            break
    return out


def needs_shares(part3) -> dict[str, float]:
    if part3 is None or getattr(part3, "needs", None) is None:
        return {}
    return {r["topic"]: float(r["share_pct"]) for _, r in part3.needs.iterrows()}


def suggest_metadata(project: dict, part1=None, part3=None) -> dict:
    """Return {"titles": [...], "description": str, "tags": str, "sources": [...]} for a project."""
    product = (project.get("product_name") or project.get("name") or "").strip()
    brand = (project.get("brand") or "").strip()
    niche = project.get("niche") or "Both"
    liked, needs = liked_aspects(part1), needs_shares(part3)
    base = f"{product} | {brand}" if product and brand else (product or brand or "New product")
    titles = [base]
    if liked:
        titles.append(f"{product or 'New arrival'}: {LIKE_WORDS[liked[0]]} you will notice"[:100])
    titles.append(f"{brand + ' ' if brand else ''}{product or 'new arrival'} - close-up from every angle"[:100])
    lines = [project.get("description", "").strip() or f"[Describe the {product or 'product'} in one or two sentences]"]
    if liked:
        lines.append("What customers like: " + ", ".join(LIKE_WORDS[a] for a in liked) + ".")
    for topic, minimum, text in NEED_LINES:
        if needs.get(topic, 0) >= minimum:
            lines.append(text)
    if not any(needs.get(t, 0) >= m for t, m, _ in NEED_LINES):
        lines.append("Order: [add your WhatsApp / DM / shop link]")
    word = {"Jewelry": ["jewelry", "jewellery"], "Clothing": ["fashion", "clothing"], "Both": ["fashion", "jewelry"]}[niche if niche in ("Jewelry", "Clothing") else "Both"]
    tags = [t for t in [brand, product, *word, "new collection", "product video"] if t]
    sources = []
    if liked:
        sources.append("Part 1: aspects customers praise")
    if needs:
        sources.append("Part 3: what the audience keeps asking")
    return {"titles": titles, "description": "\n\n".join(lines), "tags": ", ".join(dict.fromkeys(tags)), "sources": sources}
