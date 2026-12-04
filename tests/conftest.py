import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


def contexto_exemplo():
    """Contexto montado só com os modelos .example (não depende dos arquivos locais da empresa)."""
    return ((RAIZ / "contexto_empresa.example.md").read_text(encoding="utf-8") + "\n\n"
            + (RAIZ / "frentes_ia.example.md").read_text(encoding="utf-8"))
