"""Marca valores suspeitos da base horária. Nenhum valor é alterado nem excluído.

Os códigos ficam em sinal_temp, sinal_chuva e sinal_outras, separados por "|".
A descrição de cada regra está no README desta pasta.
Uso: python sinalizar.py --pasta ../processados/inmet_pr
"""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

LIMITES = {
    "temp_c": (-12, 45),
    "temp_max_c": (-12, 45),
    "temp_min_c": (-12, 45),
    "chuva_mm": (0, 100),
    "orvalho_c": (-30, 32),
    "umidade_pct": (5, 100),
    "pressao_hpa": (850, 1050),
    "radiacao_kj_m2": (-50, 5000),
    "vento_ms": (0, 40),
    "vento_rajada_ms": (0, 60),
}
SALTO_C = 10.0
HORAS_TEMP_REPETIDA = 12
HORAS_CHUVA_REPETIDA = 4
CHUVA_REPETIDA_MINIMO_MM = 1.0
FOLGA_C = 0.05
VIZINHAS = 3
VIZINHA_MINIMO_C = 8.0
VIZINHA_DESVIOS = 6.0
JANELA_CHUVA_H = 30 * 24
CHUVA_VIZINHAS_MM = 60.0
COBERTURA_JANELA = 0.8


def distancias_km(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    la, lo = np.radians(lat), np.radians(lon)
    a = np.sin((la[:, None] - la) / 2) ** 2 + np.cos(la[:, None]) * np.cos(la) * np.sin((lo[:, None] - lo) / 2) ** 2
    return 2 * 6371 * np.arcsin(np.sqrt(a))


def tamanho_da_sequencia(s: pd.Series, grupo: pd.Series) -> pd.Series:
    """Quantas horas seguidas têm o mesmo valor. Uma falha interrompe a sequência."""
    nova = s.ne(s.shift()) | grupo.ne(grupo.shift()) | s.isna()
    return s.groupby(nova.cumsum()).transform("size").where(s.notna(), 0)


def mediana_das_vizinhas(tabela: pd.DataFrame, dist: pd.DataFrame) -> pd.DataFrame:
    """Mediana das três estações mais próximas que têm dado naquela hora."""
    saida = {}
    for codigo in tabela.columns:
        ordem = dist[codigo].drop(codigo).sort_values().index
        valores = tabela[ordem].to_numpy()
        posicao = np.cumsum(~np.isnan(valores), axis=1)
        proximas = np.where(posicao <= VIZINHAS, valores, np.nan)
        completas = posicao[:, -1] >= VIZINHAS
        mediana = np.full(len(tabela), np.nan)
        mediana[completas] = np.nanmedian(proximas[completas], axis=1)
        saida[codigo] = mediana
    return pd.DataFrame(saida, index=tabela.index)


def longe_das_vizinhas(temp: pd.DataFrame, dist: pd.DataFrame) -> pd.DataFrame:
    """Compara o desvio em relação às vizinhas com o desvio normal da estação no mês e na hora."""
    desvio = temp - mediana_das_vizinhas(temp, dist)
    chave = [desvio.index.month, desvio.index.hour]
    centrado = desvio - desvio.groupby(chave).transform("median")
    escala = 1.4826 * centrado.abs().groupby(chave).transform("median")
    return (centrado.abs() > VIZINHA_MINIMO_C) & (centrado.abs() > VIZINHA_DESVIOS * escala)


def chuva_parada_em_zero(chuva: pd.DataFrame, dist: pd.DataFrame) -> pd.DataFrame:
    """Marca janelas de 30 dias sem chuva na estação enquanto choveu nas vizinhas."""
    minimo = int(COBERTURA_JANELA * JANELA_CHUVA_H)
    soma = chuva.rolling(JANELA_CHUVA_H, min_periods=minimo).sum()
    suspeita = soma.lt(0.05) & (mediana_das_vizinhas(soma, dist) >= CHUVA_VIZINHAS_MM)
    # A janela termina na hora marcada; o sinal vale para todas as horas dela.
    dentro = suspeita[::-1].astype(float).rolling(JANELA_CHUVA_H, min_periods=1).max()[::-1]
    return dentro.eq(1) & chuva.notna()


def sinalizar(base: pd.DataFrame, estacoes: pd.DataFrame) -> pd.DataFrame:
    base = base.sort_values(["codigo", "data_hora_utc"], ignore_index=True)
    dist = pd.DataFrame(
        distancias_km(estacoes["latitude"].to_numpy(), estacoes["longitude"].to_numpy()),
        index=estacoes["codigo"],
        columns=estacoes["codigo"],
    )
    por_hora = base.pivot(index="data_hora_utc", columns="codigo")
    indice = pd.MultiIndex.from_frame(base[["codigo", "data_hora_utc"]])

    def alinhar(tabela: pd.DataFrame) -> np.ndarray:
        return tabela.unstack().reindex(indice).eq(True).to_numpy()

    def fora(coluna: str) -> pd.Series:
        minimo, maximo = LIMITES[coluna]
        return base[coluna].lt(minimo) | base[coluna].gt(maximo)

    cod, temp, chuva = base["codigo"], base["temp_c"], base["chuva_mm"]
    regras = {
        "sinal_temp": {
            "LIMITE": fora("temp_c"),
            "SALTO": temp.groupby(cod).diff().abs() > SALTO_C,
            "REPETIDO": tamanho_da_sequencia(temp, cod) >= HORAS_TEMP_REPETIDA,
            "INCOERENTE": (temp > base["temp_max_c"] + FOLGA_C)
            | (temp < base["temp_min_c"] - FOLGA_C)
            | (temp < base["orvalho_c"] - FOLGA_C),
            "VIZINHAS": alinhar(longe_das_vizinhas(por_hora["temp_c"], dist)),
        },
        "sinal_chuva": {
            "LIMITE": fora("chuva_mm"),
            "REPETIDO": (chuva >= CHUVA_REPETIDA_MINIMO_MM)
            & (tamanho_da_sequencia(chuva, cod) >= HORAS_CHUVA_REPETIDA),
            "ZERO_SUSPEITO": alinhar(chuva_parada_em_zero(por_hora["chuva_mm"], dist)),
        },
        "sinal_outras": {f"LIMITE_{c}": fora(c) for c in LIMITES if c not in ("temp_c", "chuva_mm")},
    }
    for destino, conjunto in regras.items():
        texto = pd.Series("", index=base.index, dtype=object)
        for codigo_regra, mascara in conjunto.items():
            m = np.asarray(mascara, dtype=bool)
            texto[m] = texto[m] + "|" + codigo_regra
        base[destino] = texto.str.lstrip("|")
    return base


def ultimas_estacoes(arquivos: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por estação, com os metadados do arquivo mais recente."""
    grupos = arquivos.sort_values("ano").groupby("codigo")
    e = grupos.last()[["estacao", "uf", "latitude", "longitude", "altitude_m", "fundacao"]]
    e["primeiro_ano"], e["ultimo_ano"] = grupos["ano"].min(), grupos["ano"].max()
    return e.reset_index()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pasta", type=Path, default=Path("../processados/inmet_pr"))
    a = p.parse_args()

    estacoes = ultimas_estacoes(pd.read_csv(a.pasta / "arquivos_lidos.csv"))
    base = sinalizar(pd.read_parquet(a.pasta / "base_sem_sinais.parquet"), estacoes)
    base.insert(1, "estacao", base["codigo"].map(estacoes.set_index("codigo")["estacao"]))
    base.to_parquet(a.pasta / "inmet_horario.parquet", index=False)
    estacoes.to_csv(a.pasta / "estacoes.csv", index=False)

    for coluna in ("sinal_temp", "sinal_chuva", "sinal_outras"):
        contagem = base[coluna][base[coluna] != ""].str.split("|").explode().value_counts()
        print(f"\n{coluna}\n{contagem.to_string()}")


if __name__ == "__main__":
    main()
