import numpy as np
import pandas as pd
import pytest

from montar import completar_horas, ler_arquivo
from sinalizar import sinalizar

NOMES = [
    "PRECIPITAÇÃO TOTAL, HORÁRIO (mm)", "PRESSAO ATMOSFERICA AO NIVEL DA ESTACAO, HORARIA (mB)",
    "PRESSÃO ATMOSFERICA MAX.NA HORA ANT. (AUT) (mB)", "PRESSÃO ATMOSFERICA MIN. NA HORA ANT. (AUT) (mB)",
    "RADIACAO GLOBAL (KJ/m²)", "TEMPERATURA DO AR - BULBO SECO, HORARIA (°C)", "TEMPERATURA DO PONTO DE ORVALHO (°C)",
    "TEMPERATURA MÁXIMA NA HORA ANT. (AUT) (°C)", "TEMPERATURA MÍNIMA NA HORA ANT. (AUT) (°C)",
    "TEMPERATURA ORVALHO MAX. NA HORA ANT. (AUT) (°C)", "TEMPERATURA ORVALHO MIN. NA HORA ANT. (AUT) (°C)",
    "UMIDADE REL. MAX. NA HORA ANT. (AUT) (%)", "UMIDADE REL. MIN. NA HORA ANT. (AUT) (%)",
    "UMIDADE RELATIVA DO AR, HORARIA (%)", "VENTO, DIREÇÃO HORARIA (gr) (° (gr))", "VENTO, RAJADA MAXIMA (m/s)",
    "VENTO, VELOCIDADE HORARIA (m/s)",
]  # fmt: skip


def arquivo(rotulo, data_col, linhas, fundacao):
    cab = ["REGIAO:;S", "UF:;PR", f"{rotulo}:;TESTE", "CODIGO (WMO):;A000", "LATITUDE:;-25,5", "LONGITUDE:;-53",
           "ALTITUDE:;400", f"DATA DE FUNDACAO:;{fundacao}"]  # fmt: skip
    return "\n".join([*cab, ";".join([data_col, "HORA", *NOMES]) + ";", *linhas]).encode("latin-1")


@pytest.mark.parametrize(
    ("rotulo", "data", "hora", "ausente", "fundacao"),
    [("ESTAÇÃO", "2018-01-02", "07:00", "-9999", "2003-01-28"), ("ESTAC?O", "2019/01/02", "0700 UTC", "", "28/01/03")],
)
def test_le_os_dois_formatos(rotulo, data, hora, ausente, fundacao):
    valores = ["0", ausente, *["900"] * 2, ausente, ",8", *["1"] * 11]
    df, meta = ler_arquivo(arquivo(rotulo, "DATA", [";".join([data, hora, *valores]) + ";"], fundacao), "x.csv")
    linha = df.iloc[0]
    assert linha["data_hora_utc"] == pd.Timestamp(f"{data.replace('/', '-')} 07:00")
    assert linha["chuva_mm"] == 0
    assert np.isnan(linha["pressao_hpa"]) and np.isnan(linha["radiacao_kj_m2"])
    assert linha["temp_c"] == 0.8
    assert str(meta["fundacao"]) == "2003-01-28"


def test_texto_invalido_interrompe():
    linha = ";".join(["2018-01-02", "07:00", "abc", *["1"] * 16]) + ";"
    with pytest.raises(ValueError):
        ler_arquivo(arquivo("ESTACAO", "DATA", [linha], "2003-01-28"), "x.csv")


def test_hora_sem_linha_vira_falha():
    df = pd.DataFrame(
        {
            "codigo": "A",
            "data_hora_utc": pd.to_datetime(["2020-01-01 00:00", "2020-01-01 02:00"]),
            "chuva_mm": [0.0, 1.0],
        }
    )
    r = completar_horas(df)
    assert r["linha_no_arquivo"].tolist() == [True, False, True]
    assert np.isnan(r["chuva_mm"][1])


@pytest.fixture
def cenario():
    """Quatro estações por 60 dias, com um defeito conhecido em cada regra da estação A."""
    horas = pd.date_range("2020-01-01", periods=60 * 24, freq="h")
    estacoes = pd.DataFrame({"codigo": list("ABCD"), "latitude": [-25, -25.1, -25.2, -25.3], "longitude": [-53.0] * 4})
    ciclo = 20 + 5 * np.sin(np.arange(len(horas)) * 2 * np.pi / 24)
    ruido = np.random.default_rng(0)
    partes = []
    for codigo in "ABCD":
        t = (ciclo + ruido.normal(0, 0.3, len(horas))).round(2)
        chuva = np.where(np.arange(len(horas)) % 24 == 0, 5.0, 0.0)
        if codigo == "A":
            t[100:112] = 20.0  # repetido
            t[500] += 15  # salto e longe das vizinhas
            chuva[:] = 0
            chuva[1400:1404] = 2.0  # repetido
        partes.append(pd.DataFrame({"codigo": codigo, "data_hora_utc": horas, "temp_c": t, "chuva_mm": chuva}))
    base = pd.concat(partes, ignore_index=True)
    base["temp_max_c"], base["temp_min_c"] = base["temp_c"] + 1, base["temp_c"] - 1
    base["orvalho_c"], base["umidade_pct"], base["pressao_hpa"] = 5.0, 60.0, 950.0
    base["radiacao_kj_m2"], base["vento_ms"], base["vento_rajada_ms"] = 100.0, 1.0, 2.0
    base.loc[200, "temp_max_c"] = base.loc[200, "temp_c"] - 3  # incoerente
    return base, estacoes


def test_cada_regra_marca_o_defeito_e_nao_muda_valores(cenario):
    base, estacoes = cenario
    r = sinalizar(base.copy(), estacoes)
    pd.testing.assert_frame_equal(r[base.columns], base)
    a = r[r["codigo"] == "A"].reset_index(drop=True)
    assert a.loc[100:111, "sinal_temp"].str.contains("REPETIDO").all()
    assert {"SALTO", "VIZINHAS"} <= set(a.loc[500, "sinal_temp"].split("|"))
    assert "INCOERENTE" in a.loc[200, "sinal_temp"]
    assert a.loc[0:1300, "sinal_chuva"].eq("ZERO_SUSPEITO").all()
    assert a.loc[1400:1403, "sinal_chuva"].str.contains("REPETIDO").all()
    assert r[r["codigo"] != "A"][["sinal_temp", "sinal_chuva"]].eq("").all().all()
