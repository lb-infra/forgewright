"""Génère le CSS des braises (même tirage que la maquette « Braise ») pour l'interface et le site."""
graine = 29


def hasard():
    global graine
    graine = (graine * 9301 + 49297) % 233280
    return graine / 233280


teintes = ["255,178,92", "255,140,60", "255,206,130", "240,110,50"]
regles = []
for i in range(46):
    taille = 2 if hasard() < 0.75 else 3.2
    c = teintes[int(hasard() * len(teintes))]
    duree = 7 + hasard() * 7
    gauche, haut = hasard() * 100, 30 + hasard() * 68
    o, dx = 0.45 + hasard() * 0.4, (hasard() - 0.5) * 70
    retard = -hasard() * duree
    lueur = 0.6 + hasard() * 0.8
    regles.append(
        f".braises i:nth-child({i + 1}){{left:{gauche:.2f}%;top:{haut:.2f}%;width:{taille}px;height:{taille}px;"
        f"background:rgb({c});box-shadow:0 0 {taille * 3:.1f}px {taille}px rgba({c},.55);--o:{o:.2f};--dx:{dx:.0f}px;"
        f"animation:br-braise {duree:.1f}s ease-out {retard:.1f}s infinite,br-lueur {lueur:.2f}s ease-in-out infinite alternate}}")
print("\n".join(regles))
