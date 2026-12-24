"""Monta a base horária do INMET a partir dos ZIPs anuais, sem alterar nem excluir valores.

Cada linha é uma estação em uma hora UTC. Falhas ficam vazias e nunca viram zero.
Uso: python montar.py --uf PR --origem ../brutos/inmet --destino ../processados/inmet_pr
"""

import argparse
import io
import re
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd

# Cabeçalho do INMET, sem acentos e em maiúsculas -> nome na base.
VARIAVEIS = {
    "PRECIPITACAO TOTAL": "chuva_mm",
    "PRESSAO ATMOSFERICA AO NIVEL": "pressao_hpa",
    "PRESSAO ATMOSFERICA MAX": "pressao_max_hpa",
    "PRESSAO ATMOSFERICA MIN": "pressao_min_hpa",
    "RADIACAO GLOBAL": "radiacao_kj_m2",
    "TEMPERATURA DO AR": "temp_c",
    "TEMPERATURA DO PONTO DE ORVALHO": "orvalho_c",
    "TEMPERATURA MAXIMA": "temp_max_c",
    "TEMPERATURA MINIMA": "temp_min_c",
    "TEMPERATURA ORVALHO MAX": "orvalho_max_c",
    "TEMPERATURA ORVALHO MIN": "orvalho_min_c",
    "UMIDADE REL. MAX": "umidade_max_pct",
    "UMIDADE REL. MIN": "umidade_min_pct",
    "UMIDADE RELATIVA DO AR": "umidade_pct",
    "VENTO, DIRECAO": "vento_dir_graus",
    "VENTO, RAJADA": "vento_rajada_ms",
    "VENTO, VELOCIDADE": "vento_ms",
}
AUSENTE = -9999
INICIO_CABECALHO = ("REG", "UF", "ESTA", "CODIGO", "LATITUDE", "LONGITUDE", "ALTITUDE", "DATA DE FUNDA")


def sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).upper().strip()


def numero(texto: str) -> float | None:
    texto = texto.strip().replace(",", ".")
    return float(texto) if texto and texto != "F" else None


def renomear(coluna: str) -> str:
    limpa = sem_acento(coluna)
    if limpa.startswith("DATA"):
        return "data"
    if limpa.startswith("HORA"):
        return "hora"
    achados = [nome for prefixo, nome in VARIAVEIS.items() if limpa.startswith(prefixo)]
    if len(achados) != 1:
        raise ValueError(f"coluna não reconhecida: {coluna!r}")
    return achados[0]


def ler_arquivo(conteudo: bytes, nome: str) -> tuple[pd.DataFrame, dict]:
    texto = conteudo.decode("latin-1")
    linhas = texto.splitlines()
    # As oito linhas do cabeçalho têm ordem fixa, mas a grafia dos rótulos muda (2019 traz "ESTAC?O").
    pares = [linha.split(";")[:2] for linha in linhas[:8]]
    if not all(rotulo.startswith(inicio) for (rotulo, _), inicio in zip(pares, INICIO_CABECALHO)):
        raise ValueError(f"{nome}: cabeçalho inesperado: {pares}")
    _, uf, estacao, codigo, latitude, longitude, altitude, fundacao = (v.strip() for _, v in pares)

    df = pd.read_csv(io.StringIO("\n".join(linhas[8:])), sep=";", dtype=str)
    df = df.loc[:, ~df.columns.str.startswith("Unnamed")]
    df.columns = [renomear(c) for c in df.columns]
    if len(df.columns) != len(VARIAVEIS) + 2:
        raise ValueError(f"{nome}: {len(df.columns)} colunas")

    hora = df.pop("hora").str.extract(r"^(\d{2}):?(\d{2})")
    data = df.pop("data").str.replace("/", "-")
    df.insert(0, "data_hora_utc", pd.to_datetime(data + " " + hora[0] + ":" + hora[1], format="%Y-%m-%d %H:%M"))
    for coluna in VARIAVEIS.values():
        # Qualquer texto que não seja número interrompe a leitura, em vez de virar falha em silêncio.
        valores = pd.to_numeric(df[coluna].str.strip().str.replace(",", ".", regex=False))
        df[coluna] = valores.mask(valores == AUSENTE)
    df.insert(0, "codigo", codigo)
    formato = "%d/%m/%y" if "/" in fundacao else "%Y-%m-%d"
    meta = {
        "codigo": codigo,
        "estacao": estacao,
        "uf": uf,
        "latitude": numero(latitude),
        "longitude": numero(longitude),
        "altitude_m": numero(altitude),
        "fundacao": datetime.strptime(fundacao, formato).date() if fundacao else None,
        "arquivo": nome,
        "linhas": len(df),
        "inicio": df["data_hora_utc"].min(),
        "fim": df["data_hora_utc"].max(),
    }
    return df, meta


def ler_zips(origem: Path, uf: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    dados, metas = [], []
    for caminho in sorted(origem.glob("[0-9]" * 4 + ".zip")):
        with zipfile.ZipFile(caminho) as z:
            for nome in sorted(z.namelist()):
                if re.search(rf"INMET_[A-Z]+_{uf}_.*\.csv$", nome, re.IGNORECASE):
                    df, meta = ler_arquivo(z.read(nome), nome)
                    dados.append(df)
                    metas.append({"ano": int(caminho.stem), **meta})
        print(caminho.name, sum(m["ano"] == int(caminho.stem) for m in metas), "estações", flush=True)
    return pd.concat(dados, ignore_index=True), pd.DataFrame(metas)


def completar_horas(df: pd.DataFrame) -> pd.DataFrame:
    """Cria as horas que não têm linha no arquivo, para que toda falha fique visível."""
    if df.duplicated(["codigo", "data_hora_utc"]).any():
        raise ValueError("há horas repetidas na mesma estação")
    partes = []
    for codigo, g in df.groupby("codigo", sort=True):
        g = g.set_index("data_hora_utc").drop(columns="codigo").sort_index()
        g["linha_no_arquivo"] = True
        g = g.reindex(pd.date_range(g.index.min(), g.index.max(), freq="h", name="data_hora_utc"))
        g["linha_no_arquivo"] = g["linha_no_arquivo"].eq(True)
        g.insert(0, "codigo", codigo)
        partes.append(g.reset_index())
    base = pd.concat(partes, ignore_index=True)
    return base[["codigo", *base.columns.drop("codigo")]]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--uf", default="PR")
    p.add_argument("--origem", type=Path, default=Path("../brutos/inmet"))
    p.add_argument("--destino", type=Path, default=Path("../processados/inmet_pr"))
    a = p.parse_args()
    a.destino.mkdir(parents=True, exist_ok=True)

    dados, metas = ler_zips(a.origem, a.uf)
    base = completar_horas(dados)
    base.to_parquet(a.destino / "base_sem_sinais.parquet", index=False)
    metas.to_csv(a.destino / "arquivos_lidos.csv", index=False)
    print(f"{len(base):,} linhas, {base['codigo'].nunique()} estações")


if __name__ == "__main__":
    main()
