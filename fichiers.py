"""
Réponse de l'IA transformée en fichier PDF : titres, listes, gras, tableaux et code.
"""

import io
import re
from xml.sax.saxutils import escape

MAXIMUM = 200_000  # caractères


def _latin(texte: str) -> str:
    """Les polices de base d'un PDF couvrent le français et les langues proches ; le reste devient « ? »."""
    for a, c in (("\u202f", " "), ("\u00a0", " "), ("\u2011", "-"), ("\u2212", "-"), ("→", "->"), ("≤", "<="), ("≥", ">="), ("✅", "[ok]"), ("❌", "[non]"), ("⚠️", "Attention :"), ("\ufe0f", ""), ("\t", "    ")):
        texte = texte.replace(a, c)
    texte = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]\s?", "", texte)
    return texte.encode("cp1252", "replace").decode("cp1252")


def _ligne(texte: str) -> str:
    """Gras, code en ligne et liens, au format de reportlab."""
    morceaux = re.split(r"(`[^`]+`)", texte)
    for i, x in enumerate(morceaux):
        if i % 2:
            morceaux[i] = f'<font face="Courier">{escape(x[1:-1])}</font>'
        else:
            x = escape(x, {'"': "&quot;"})
            x = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r'<link href="\2" color="#b3122a">\1</link>', x)
            morceaux[i] = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", x)
    return "".join(morceaux)


def pdf(titre: str, texte: str, auteur: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle

    base = ParagraphStyle("base", fontName="Helvetica", fontSize=11, leading=16, spaceAfter=7)
    styles = {"titre": ParagraphStyle("titre", base, fontName="Helvetica-Bold", fontSize=18, leading=23, spaceAfter=12),
              "h": ParagraphStyle("h", base, fontName="Helvetica-Bold", fontSize=13.5, leading=18, spaceBefore=8, keepWithNext=1),
              "liste": ParagraphStyle("liste", base, leftIndent=18, bulletIndent=4, spaceAfter=4),
              "cite": ParagraphStyle("cite", base, leftIndent=12, textColor=colors.HexColor("#555555")),
              "code": ParagraphStyle("code", fontName="Courier", fontSize=8.5, leading=11.5, backColor=colors.HexColor("#f3f3f1"), borderPadding=6, spaceBefore=6, spaceAfter=12)}
    suite = [Paragraph(_ligne(_latin(titre)), styles["titre"])] if titre else []
    lignes = _latin(texte[:MAXIMUM]).split("\n")
    i, para = 0, []

    def vider() -> None:
        if para:
            suite.append(Paragraph("<br/>".join(_ligne(x) for x in para), base))
            para.clear()

    while i < len(lignes):
        l = lignes[i]
        i += 1
        if re.match(r"\s*```", l):
            vider()
            code = []
            while i < len(lignes) and not re.match(r"\s*```\s*$", lignes[i]):
                code += [lignes[i][k:k + 92] for k in range(0, max(1, len(lignes[i])), 92)]  # une ligne trop longue est coupée, rien n'est perdu
                i += 1
            i += 1
            for k in range(0, len(code), 50):
                suite.append(Preformatted("\n".join(code[k:k + 50]), styles["code"]))
        elif not l.strip():
            vider()
        elif m := re.match(r"#{1,6}\s+(.*)", l):
            vider()
            suite.append(Paragraph(_ligne(m[1].replace("**", "")), styles["h"]))
        elif re.match(r"\s*([-*_])(\s*\1){2,}\s*$", l):
            vider()
            suite.append(Spacer(1, 8))
        elif "|" in l and i < len(lignes) and re.match(r"\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)+\|?\s*$", lignes[i]):
            vider()
            rangs = [l]
            i += 1
            while i < len(lignes) and "|" in lignes[i]:
                rangs.append(lignes[i])
                i += 1
            cellules = [[x.strip() for x in r.strip().strip("|").split("|")] for r in rangs]
            large = len(cellules[0])
            petit = ParagraphStyle("petit", base, fontSize=9.5, leading=12.5, spaceAfter=0)
            table = Table([[Paragraph(_ligne(x), petit) for x in (r + [""] * large)[:large]] for r in cellules], colWidths=[483 / large] * large, repeatRows=1)
            table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cccccc")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f0f0ee")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            suite += [table, Spacer(1, 10)]
        elif m := re.match(r"\s*([-*•]|\d+[.)])\s+(.*)", l):
            vider()
            suite.append(Paragraph(_ligne(m[2]), styles["liste"], bulletText=m[1] if m[1][0].isdigit() else "•"))
        elif m := re.match(r">\s?(.*)", l):
            vider()
            suite.append(Paragraph(_ligne(m[1]), styles["cite"]))
        else:
            para.append(l)
    vider()

    def pied(toile, doc) -> None:
        toile.setFont("Helvetica", 8)
        toile.setFillGray(0.5)
        toile.drawString(56, 30, _latin(f"{auteur} peut se tromper. Vérifie les informations importantes."))
        toile.drawRightString(A4[0] - 56, 30, str(doc.page))

    sortie = io.BytesIO()
    SimpleDocTemplate(sortie, pagesize=A4, leftMargin=56, rightMargin=56, topMargin=56, bottomMargin=56,
                      title=_latin(titre) or "Réponse", author=_latin(auteur)).build(suite or [Paragraph(" ", base)], onFirstPage=pied, onLaterPages=pied)
    return sortie.getvalue()
