"""Sugere artigos de espécies novas de diatomáceas descritas no Brasil para a
planilha assets/especies.csv (página "Espécies", mapa).

Busca na OpenAlex artigos de diatomáceas com autores de instituições brasileiras
cujo título indica espécie/gênero novo, tenta deduzir o local pelo título e
ACRESCENTA ao fim da planilha só os artigos que ainda não estão lá, com
revisado = "não". Nada que já está na planilha é alterado.

Toda linha com latitude e longitude aparece no mapa do site. A Rede revisa
cada linha (espécie, localidade-tipo, coordenadas) e marca revisado = "sim"
para controlar o que já foi conferido.

Uso:  python scripts/especies.py          (acrescenta sugestões novas)
      python scripts/especies.py --test   (só confere as regras)
"""
import csv
import json
import re
import sys
import time
import unicodedata
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "assets" / "especies.csv"
COLUNAS = ["especie", "localidade", "uf", "latitude", "longitude", "ano", "titulo", "link", "revisado",
           "autores", "instituicoes"]  # nomes separados por " | " (resumo "Taxon em números")

# Paginação por número de página: o "cursor" da OpenAlex exige chave de acesso.
API = (
    "https://api.openalex.org/works"
    "?filter=topics.id:T12012,authorships.institutions.country_code:BR,type:article"
    "&per_page=200&select=id,title,publication_date,doi,primary_location,authorships&page={}"
)

NOVA = re.compile(r"sp\.?\s*nov|spp\.\s*nov|gen\.\s*nov|new (?:\w+ ){0,3}(?:species|genus|taxa|diatom)"
                  r"|nova esp[eé]cie|novas esp[eé]cies|description of (?:\w+ ){0,3}new", re.I)
DIATOM = re.compile(r"diatom(?!ite)|bacillario|coscinodisco|mediophyc|fragilariophyc", re.I)
REVISTAS = {"Phytotaxa", "Fottea", "Diatom Research", "Nova Hedwigia"}
# descrito fora do território brasileiro, ou não é espécie nova de diatomácea
FORA = re.compile(r"antarc|china|jiangxi|english channel|france|mexic|meghalaya|india|tahiti|pacific"
                  r"|new records?|new .{0,20}index|desmid|euastrum", re.I)

# Local deduzido do título: o primeiro que casar vale (específicos antes dos genéricos).
# Coordenadas APROXIMADAS (centro da região citada) — a revisão troca pela localidade-tipo.
LOCAIS = [
    (r"paran[aá] river|rio paran[aá]", "Planície de inundação do alto rio Paraná", "PR/MS", -22.75, -53.30),
    (r"igua[cç]u national park", "Parque Nacional do Iguaçu", "PR", -25.60, -54.20),
    (r"igua[cç]u", "Rio Iguaçu", "PR", -25.55, -53.50),
    (r"campos gerais", "Campos Gerais", "PR", -25.10, -50.00),
    (r"western paran[aá]", "Oeste do Paraná", "PR", -24.90, -53.50),
    (r"paran[aá]", "Paraná", "PR", -24.90, -51.50),
    (r"santa catarina|catharinens", "Santa Catarina", "SC", -27.30, -50.20),
    (r"pampa", "Pampa", "RS", -30.50, -54.50),
    (r"salt marsh", "Marismas do sul do Brasil", "RS", -32.00, -52.10),
    (r"coastal lakes", "Lagoas costeiras do sul do Brasil", "RS", -30.00, -50.40),
    (r"rio grande do sul|minuan", "Rio Grande do Sul", "RS", -30.00, -53.00),
    (r"guarulh", "Guarulhos", "SP", -23.45, -46.53),
    (r"salesopol", "Salesópolis", "SP", -23.53, -45.85),
    (r"s[aã]o paulo", "São Paulo", "SP", -22.50, -48.50),
    (r"capixab|esp[ií]rito santo", "Espírito Santo", "ES", -19.60, -40.60),
    (r"federal district|distrito federal|descoberto", "Distrito Federal", "DF", -15.78, -47.93),
    (r"chapada diamantina|diamantin", "Chapada Diamantina", "BA", -12.50, -41.40),
    (r"pantanal", "Pantanal", "MT/MS", -18.00, -56.50),
    (r"tapaj[oó]s|santar[eé]m|arapiuns", "Rios Tapajós e Arapiuns (Santarém)", "PA", -2.44, -54.71),
    (r"xingu", "Rio Xingu", "PA", -3.20, -52.20),
    (r"rio negro", "Rio Negro", "AM", -1.00, -63.00),
    (r"amazon", "Amazônia", "AM/PA", -3.50, -60.00),
    (r"southeast|south-east", "Sudeste do Brasil", "", -21.00, -45.00),
    (r"south brazil|southern brazil", "Sul do Brasil", "", -27.50, -51.50),
    (r"midwest|central-west", "Centro-Oeste do Brasil", "", -15.50, -52.00),
    (r"northeast", "Nordeste do Brasil", "", -9.00, -40.00),
]

# "Eunotia amazonica sp. nov." e também "acidophilasp. nov." / "ofPravifusus" (espaços perdidos no título)
ESPECIE = re.compile(r"([A-Z][a-z]+)\s+([a-z][a-z-]+?)\s*(?:sp\.?\s*nov|gen\.\s*et\s*sp\.?\s*nov)")
# títulos antigos todos em maiúsculas: "EUNOTIA DENSISTRIATASP. NOV."
ESPECIE_MAIUSC = re.compile(r"\b([A-Z]+)\s+([A-Z][A-Z-]+?)\s*(?:SP\.?\s*NOV|GEN\.\s*ET\s*SP\.?\s*NOV)")


def fonte(w):
    return ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or ""


def e_especie_nova(w):
    t = w.get("title") or ""
    if not NOVA.search(t) or FORA.search(t):
        return False
    return bool(DIATOM.search(t) or DIATOM.search(fonte(w)) or fonte(w) in REVISTAS)


def local(titulo):
    for padrao, nome, uf, lat, lon in LOCAIS:
        if re.search(padrao, titulo, re.I):
            return nome, uf, lat, lon
    return "", "", "", ""


def especie(titulo):
    titulo = re.sub(r"<[^>]+>", "", titulo)
    m = ESPECIE.search(titulo) or ESPECIE_MAIUSC.search(titulo)
    return f"{m.group(1).capitalize()} {m.group(2).lower()}" if m else ""


def chave(titulo):  # mesma obra indexada mais de uma vez
    t = unicodedata.normalize("NFD", titulo.lower())
    return re.sub(r"[^a-z0-9]", "", t)


# Mesma pessoa/instituição com grafias diferentes na OpenAlex -> nome único.
# Acrescente aqui quando o resumo "Taxon em números" mostrar repetição.
APELIDOS = {
    "Lezilda C. Torga": "Lezilda Carvalho Torgan",
    "Centre de recherche public Gabriel-Lippmann": "Luxembourg Institute of Science and Technology",
}


def nome_unico(n, pessoa):
    n = re.sub("[‐‑]", "-", " ".join(n.split()))  # hífens tipográficos -> "-"
    if pessoa and n.isupper():  # "BEATRIZ C. COSTA" -> "Beatriz C. Costa" (siglas como UFPR ficam)
        n = n.title()
    return APELIDOS.get(n, n)


def juntar(nomes, pessoa=True):
    """Nomes padronizados, sem repetição, separados por " | "."""
    out = []
    for n in nomes:
        n = nome_unico(n, pessoa)
        if n and n not in out:
            out.append(n)
    return " | ".join(out)


def pessoas(w):
    """Autores e instituições da obra, sem repetição, separados por " | "."""
    auts = w.get("authorships") or []
    return (juntar((a.get("author") or {}).get("display_name") or "" for a in auts),
            juntar((i.get("display_name") or "" for a in auts for i in a.get("institutions") or []), False))


def linha(w):
    titulo = re.sub(r"<[^>]+>", "", w["title"]).strip()
    nome, uf, lat, lon = local(titulo)
    return {"especie": especie(titulo), "localidade": nome, "uf": uf, "latitude": lat, "longitude": lon,
            "ano": w["publication_date"][:4], "titulo": titulo, "link": w.get("doi") or w["id"], "revisado": "não",
            "autores": pessoas(w)[0], "instituicoes": pessoas(w)[1]}


def buscar():
    obras = []
    for pagina in range(1, 30):
        req = urllib.request.Request(API.format(pagina), headers={"User-Agent": "diatombr-site"})
        for tentativa in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    resultados = json.load(r)["results"]
                break
            except Exception as e:  # rede ou limite de uso: espera e tenta de novo
                print(f"página {pagina}, tentativa {tentativa + 1}: {e}", file=sys.stderr)
                time.sleep(40)
        else:
            raise SystemExit("OpenAlex indisponível; planilha não alterada")
        if not resultados:
            return obras
        obras += resultados
    return obras


def ler():
    if not OUT.exists():
        return []
    with OUT.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def gravar(linhas):
    # utf-8 com BOM e ";" para abrir direto no Excel em português
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUNAS, delimiter=";")
        w.writeheader()
        w.writerows(linhas)


def self_test():
    w = lambda t, src="Phytotaxa": {"title": t, "primary_location": {"source": {"display_name": src}}}
    assert e_especie_nova(w("Eunotia amazonicasp. nov. (Bacillariophyta) from the Rio Negro basin"))
    assert e_especie_nova(w("Three new Simonsenia species (Bacillariophyta) from Brazil"))
    assert not e_especie_nova(w("Seminavis norae comb. nov. is the correct name"))
    assert not e_especie_nova(w("Aulacoseira glubokoyensis sp. nov., a new diatom from the Maritime Antarctic"))
    assert not e_especie_nova(w("A new Euastrum species (Desmidiaceae)", "Hoehnea"))
    assert local("Staurosirella paranaensis sp. nov. from the Paraná River floodplain")[0].startswith("Planície")
    assert local("Nupela semifasciata from Western Paraná State")[2] == -24.90
    assert local("Three new Simonsenia species from Brazil") == ("", "", "", "")
    assert especie("Eunotia amazonicasp. nov. (Bacillariophyta)") == "Eunotia amazonica"
    assert especie("Chamaepinnularia mirim sp. nov., a new rare diatom") == "Chamaepinnularia mirim"
    assert especie("Three new Simonsenia species") == ""
    assert especie("EUNOTIA DENSISTRIATASP. NOV.: A SUBAERIAL DIATOM") == "Eunotia densistriata"
    assert especie("a description ofPravifusus brasiliensissp. nov.") == "Pravifusus brasiliensis"
    assert not e_especie_nova(w("New records of amphoroid diatoms (Bacillariophyceae) from Brazil"))
    assert not e_especie_nova(w("A new Trophic Diatom Index for Tropical Reservoirs", "Hydrobiologia"))
    assert not e_especie_nova(w("Notes on the genus Euastrum (Desmidiaceae) in Brazil, with a new species"))
    obra = {"authorships": [{"author": {"display_name": "Ana"}, "institutions": [{"display_name": "UFPR"}]},
                            {"author": {"display_name": "Bia"}, "institutions": [{"display_name": "UFPR"}, {"display_name": "USP"}]}]}
    assert pessoas(obra) == ("Ana | Bia", "UFPR | USP")
    assert pessoas({}) == ("", "")
    assert juntar(["BEATRIZ C. COSTA", "Lezilda C. Torga", "Lezilda Carvalho Torgan", "Marie‐Pierre Ledru"]) == "Beatriz C. Costa | Lezilda Carvalho Torgan | Marie-Pierre Ledru"
    assert chave("Staurosirella  paranaensis") == chave("Staurosirella paranaensis")
    print("ok")


if __name__ == "__main__":
    if "--test" in sys.argv:
        self_test()
        sys.exit()
    atuais = ler()
    vistos = {r["link"] for r in atuais} | {chave(r["titulo"]) for r in atuais}
    novas, obras = [], buscar()
    # completa autores/instituições das linhas que ainda não têm (não mexe no resto)
    por_link = {o.get("doi") or o["id"]: o for o in obras}
    for r in atuais:
        if not r.get("autores") and r["link"] in por_link:
            r["autores"], r["instituicoes"] = pessoas(por_link[r["link"]])
        r["autores"], r["instituicoes"] = juntar(r["autores"].split("|")), juntar(r["instituicoes"].split("|"), False)
    for obra in sorted(obras, key=lambda o: o["publication_date"]):
        if not (obra.get("title") and e_especie_nova(obra)):
            continue
        l = linha(obra)
        if l["link"] in vistos or chave(l["titulo"]) in vistos:
            continue
        vistos |= {l["link"], chave(l["titulo"])}
        novas.append(l)
    gravar(atuais + novas)
    print(f"{len(novas)} sugestões novas acrescentadas em {OUT} (total {len(atuais) + len(novas)})")
