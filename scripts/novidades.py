"""Atualiza data/novidades.json com os 100 artigos científicos mais recentes
sobre diatomáceas com autores de instituições brasileiras (fonte: OpenAlex).

Roda no deploy (.github/workflows/hugo.yml). Se a API falhar, sai com erro
SEM tocar no arquivo: o site continua com a última lista boa.

Uso:  python scripts/novidades.py          (atualiza o arquivo)
      python scripts/novidades.py --test   (só confere o filtro)
"""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "novidades.json"
TOTAL = 100  # 10 páginas de 10

# Tema "Diatoms and Algae Research" + autor com instituição no Brasil + artigo.
# Filtro por tema (e não busca de texto) porque a busca anônima da OpenAlex
# fica limitada quando o servidor está sob carga.
API = (
    "https://api.openalex.org/works"
    "?filter=topics.id:T12012,authorships.institutions.country_code:BR,type:article"
    "&sort=publication_date:desc&per_page=200"
    "&select=title,publication_date,doi,id,primary_location,authorships"
)

# O tema também traz algas em geral e até fungos; fica só o que é de diatomáceas.
# "diatomite"/"diatomaceous earth" é o mineral usado como material, não pesquisa com diatomáceas.
DIATOM = re.compile(r"diatom(?!ite|aceous earth)|bacillario", re.I)


def is_diatom_paper(work):
    source = ((work.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
    if source.startswith("Zenodo"):  # repositório de dados, não revista
        return False
    return bool(DIATOM.search(work.get("title") or "") or DIATOM.search(source))


def simplify(work):
    source = ((work.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
    names = [a["author"]["display_name"] for a in work.get("authorships", []) if a.get("author")]
    authors = ", ".join(names[:3]) + (" et al." if len(names) > 3 else "")
    return {
        "title": re.sub(r"<[^>]+>", "", work["title"]).strip(),  # alguns títulos vêm com <i>
        "date": work["publication_date"],
        "journal": source,
        "authors": authors,
        "url": work.get("doi") or work["id"],
    }


def fetch():
    req = urllib.request.Request(API, headers={"User-Agent": "diatombr-site"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)["results"]
        except Exception as e:  # rede ou limite de uso (429): espera e tenta de novo
            print(f"tentativa {attempt + 1} falhou: {e}", file=sys.stderr)
            time.sleep(40)
    raise SystemExit("OpenAlex indisponível; data/novidades.json mantido como estava")


def self_test():
    src = lambda name: {"source": {"display_name": name}}
    assert is_diatom_paper({"title": "New Neidium (Bacillariophyta) species", "primary_location": src("Phytotaxa")})
    assert is_diatom_paper({"title": "A new Encyonema species", "primary_location": src("Diatom Research")})
    assert is_diatom_paper({"title": "Common and rare stream diatoms", "primary_location": None})
    assert not is_diatom_paper({"title": "Cyborg fungal cells for metal oxide", "primary_location": src("Results in Surfaces")})
    assert not is_diatom_paper({"title": "Nanoparticles Derived from Raw Diatomite in Fungal Biosystems", "primary_location": src("Biomaterials")})
    assert is_diatom_paper({"title": "Diatomaceous assemblages in lakes", "primary_location": None})
    assert not is_diatom_paper({"title": "Metadata: diatom species", "primary_location": src("Zenodo (CERN European Organization for Nuclear Research)")})
    w = {"title": "<i>Gomphonema</i> sp.", "publication_date": "2026-01-01", "doi": None, "id": "https://openalex.org/W1",
         "primary_location": None, "authorships": [{"author": {"display_name": n}} for n in "ABCD"]}
    assert simplify(w) == {"title": "Gomphonema sp.", "date": "2026-01-01", "journal": "",
                           "authors": "A, B, C et al.", "url": "https://openalex.org/W1"}
    print("ok")


if __name__ == "__main__":
    if "--test" in sys.argv:
        self_test()
        sys.exit()
    papers, seen = [], set()
    for w in fetch():
        if not is_diatom_paper(w):
            continue
        paper = simplify(w)
        key = re.sub(r"\W+", "", paper["title"].lower())  # mesma obra indexada duas vezes
        if key not in seen:
            seen.add(key)
            papers.append(paper)
    papers = papers[:TOTAL]
    if not papers:
        raise SystemExit("nenhum artigo encontrado; data/novidades.json mantido como estava")
    OUT.write_text(json.dumps(papers, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(papers)} artigos salvos em {OUT}")
