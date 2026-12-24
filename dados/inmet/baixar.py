"""Baixa os arquivos anuais do INMET e registra a procedência de cada um.

Uso: python baixar.py --inicio 2007 --fim 2026 --destino ../brutos/inmet
"""

import argparse
import csv
import hashlib
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

URL = "https://portal.inmet.gov.br/uploads/dadoshistoricos/{ano}.zip"
CATALOGO = "https://apitempo.inmet.gov.br/estacoes/T"
TENTATIVAS = 12


def sha256(caminho: Path) -> str:
    resumo = hashlib.sha256()
    with caminho.open("rb") as f:
        while bloco := f.read(1 << 20):
            resumo.update(bloco)
    return resumo.hexdigest()


def baixar(url: str, destino: Path) -> dict:
    """Baixa para um arquivo temporário e só o renomeia quando está completo e íntegro.

    O servidor às vezes corta a conexão; a tentativa seguinte retoma de onde parou.
    """
    parcial = destino.with_suffix(destino.suffix + ".parcial")
    versao = None
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            feito = parcial.stat().st_size if parcial.exists() else 0
            cabecalho = {"Range": f"bytes={feito}-", "If-Range": versao} if feito and versao else {}
            with requests.get(url, headers=cabecalho, stream=True, timeout=(30, 120)) as r:
                r.raise_for_status()
                retomado = r.status_code == 206
                if not retomado:
                    feito = 0
                versao = r.headers.get("ETag") or r.headers.get("Last-Modified")
                modificado = r.headers.get("Last-Modified", "")
                esperado = r.headers.get("Content-Length")
                with parcial.open("ab" if retomado else "wb") as f:
                    for bloco in r.iter_content(1 << 20):
                        f.write(bloco)
            if esperado and parcial.stat().st_size != feito + int(esperado):
                raise requests.ConnectionError("download incompleto")
            if destino.suffix == ".zip":
                with zipfile.ZipFile(parcial) as z:
                    if ruim := z.testzip():
                        raise zipfile.BadZipFile(f"membro corrompido: {ruim}")
            parcial.replace(destino)
            return {
                "arquivo": destino.name,
                "url": url,
                "obtido_em_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "modificado_no_servidor": modificado,
                "bytes": destino.stat().st_size,
                "sha256": sha256(destino),
            }
        except (requests.RequestException, zipfile.BadZipFile) as erro:
            if isinstance(erro, zipfile.BadZipFile):
                parcial.unlink(missing_ok=True)
            if tentativa == TENTATIVAS:
                raise
            print(f"{destino.name}: tentativa {tentativa} falhou ({erro})", flush=True)
            time.sleep(min(5 * tentativa, 30))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inicio", type=int, default=2007)
    p.add_argument("--fim", type=int, default=2026)
    p.add_argument("--destino", type=Path, default=Path("../brutos/inmet"))
    p.add_argument("--paralelos", type=int, default=3)
    a = p.parse_args()
    a.destino.mkdir(parents=True, exist_ok=True)

    procedencia = a.destino / "procedencia.csv"
    registros = {}
    if procedencia.exists():
        with procedencia.open(encoding="utf-8") as f:
            registros = {r["arquivo"]: r for r in csv.DictReader(f)}

    pedidos = [(CATALOGO, a.destino / "catalogo_estacoes.json")]
    pedidos += [(URL.format(ano=ano), a.destino / f"{ano}.zip") for ano in range(a.inicio, a.fim + 1)]
    faltam = [(u, d) for u, d in pedidos if not (d.exists() and d.name in registros)]

    with ThreadPoolExecutor(a.paralelos) as fila:
        for registro in fila.map(lambda x: baixar(*x), faltam):
            registros[registro["arquivo"]] = registro
            with procedencia.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(registro))
                w.writeheader()
                w.writerows(registros[k] for k in sorted(registros))
            print(registro["arquivo"], registro["bytes"], flush=True)


if __name__ == "__main__":
    main()
