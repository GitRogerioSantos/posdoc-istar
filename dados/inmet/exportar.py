"""Gera os resumos (mensal e casos suspeitos) e a planilha Excel a partir da base sinalizada.

Uso: python exportar.py --pasta ../processados/inmet_pr --inicio 2023 --fim 2025
"""

import argparse
from pathlib import Path

import pandas as pd

INTERVALO_MESMO_CASO = pd.Timedelta(hours=72)
COLUNAS_PLANILHA = {
    "codigo": "Código",
    "estacao": "Estação",
    "data_hora_utc": "Data e hora (UTC)",
    "data_hora_brasilia": "Data e hora (UTC-3)",
    "temp_c": "Temperatura (°C)",
    "temp_max_c": "Temp. máx. da hora (°C)",
    "temp_min_c": "Temp. mín. da hora (°C)",
    "chuva_mm": "Chuva (mm)",
    "umidade_pct": "Umidade (%)",
    "pressao_hpa": "Pressão (hPa)",
    "radiacao_kj_m2": "Radiação (kJ/m²)",
    "vento_ms": "Vento (m/s)",
    "sinal_temp": "Sinal temperatura",
    "sinal_chuva": "Sinal chuva",
}
REGRAS = [
    ("Temperatura", "LIMITE", "Fora da faixa de -12 a 45 °C."),
    ("Temperatura", "SALTO", "Mudou mais de 10 °C de uma hora para a outra."),
    ("Temperatura", "REPETIDO", "Mesmo valor por 12 horas seguidas ou mais."),
    ("Temperatura", "INCOERENTE", "Acima da máxima, abaixo da mínima da própria hora ou abaixo do ponto de orvalho."),
    (
        "Temperatura",
        "VIZINHAS",
        "Distante mais de 8 °C, e mais de 6 desvios, do que é normal em relação às três estações mais próximas.",
    ),
    ("Chuva", "LIMITE", "Negativa ou acima de 100 mm em uma hora."),
    ("Chuva", "REPETIDO", "Mesmo valor, de 1 mm ou mais, por 4 horas seguidas ou mais."),
    (
        "Chuva",
        "ZERO_SUSPEITO",
        "Trinta dias sem chuva na estação enquanto a mediana das três vizinhas somou 60 mm ou mais.",
    ),
]


def resumo_mensal(base: pd.DataFrame) -> pd.DataFrame:
    b = base.assign(
        mes=base["data_hora_utc"].dt.strftime("%Y-%m"),
        temp_sinal=base["sinal_temp"] != "",
        chuva_sinal=base["sinal_chuva"] != "",
    )
    r = b.groupby(["codigo", "estacao", "mes"], as_index=False).agg(
        horas=("data_hora_utc", "size"),
        horas_temp=("temp_c", "count"),
        horas_chuva=("chuva_mm", "count"),
        temp_media=("temp_c", "mean"),
        temp_min=("temp_c", "min"),
        temp_max=("temp_c", "max"),
        chuva_total=("chuva_mm", lambda s: s.sum(min_count=1)),
        horas_sinal_temp=("temp_sinal", "sum"),
        horas_sinal_chuva=("chuva_sinal", "sum"),
    )
    return r.round({"temp_media": 2, "chuva_total": 1})


def casos_suspeitos(base: pd.DataFrame) -> pd.DataFrame:
    """Junta horas sinalizadas da mesma estação e regra, separadas por até 72 h, em um caso."""
    partes = []
    for variavel, sinal, valor in (("Temperatura", "sinal_temp", "temp_c"), ("Chuva", "sinal_chuva", "chuva_mm")):
        s = base.loc[base[sinal] != "", ["codigo", "estacao", "data_hora_utc", valor, sinal]]
        s = s.assign(regra=s[sinal].str.split("|")).explode("regra")
        s = s.sort_values(["codigo", "regra", "data_hora_utc"])
        grupo = s.groupby(["codigo", "regra"])["data_hora_utc"]
        s["caso"] = (grupo.diff().isna() | (grupo.diff() > INTERVALO_MESMO_CASO)).cumsum()
        c = s.groupby("caso").agg(
            codigo=("codigo", "first"),
            estacao=("estacao", "first"),
            regra=("regra", "first"),
            inicio_utc=("data_hora_utc", "min"),
            fim_utc=("data_hora_utc", "max"),
            horas_sinalizadas=("data_hora_utc", "size"),
            menor_valor=(valor, "min"),
            maior_valor=(valor, "max"),
        )
        c.insert(2, "variavel", variavel)
        partes.append(c)
    casos = pd.concat(partes, ignore_index=True)
    return casos.sort_values(["estacao", "inicio_utc", "variavel", "regra"], ignore_index=True)


def escrever_planilha(caminho: Path, base, estacoes, mensal, casos, inicio: int, fim: int) -> None:
    import xlsxwriter

    wb = xlsxwriter.Workbook(caminho, {"constant_memory": True, "default_date_format": "dd/mm/yyyy hh:mm"})
    wb.formats[0].set_font_name("Arial")
    wb.formats[0].set_font_size(10)
    fonte = {"font_name": "Arial", "font_size": 10}
    normal = wb.add_format(fonte)
    titulo = wb.add_format({**fonte, "bold": True, "font_size": 14})
    negrito = wb.add_format({**fonte, "bold": True})
    quebra = wb.add_format({**fonte, "text_wrap": True, "valign": "top"})
    cab = wb.add_format(
        {**fonte, "bold": True, "bg_color": "#1F3A5F", "font_color": "white", "text_wrap": True, "valign": "vcenter"}
    )
    data = wb.add_format({**fonte, "num_format": "dd/mm/yyyy hh:mm"})
    uma = wb.add_format({**fonte, "num_format": "0.0"})
    pct = wb.add_format({**fonte, "num_format": "0.0%"})
    coord = wb.add_format({**fonte, "num_format": "0.0000"})
    editar = wb.add_format({**fonte, "bg_color": "#FFF9D6", "border": 1, "border_color": "#D9D2A6"})

    def tabela(nome, df, formatos, larguras):
        ws = wb.add_worksheet(nome)
        for j, largura in enumerate(larguras):
            ws.set_column(j, j, largura, normal)
        ws.set_row(0, 32)
        ws.write_row(0, 0, list(df.columns), cab)
        ws.freeze_panes(1, 2)
        ws.autofilter(0, 0, len(df), len(df.columns) - 1)
        for i, linha in enumerate(df.itertuples(index=False, name=None), 1):
            for j, v in enumerate(linha):
                f = formatos[j]
                if pd.isna(v) or v == "":
                    if f is editar:
                        ws.write_blank(i, j, None, editar)
                elif f is data:
                    ws.write_datetime(i, j, v, data)
                else:
                    ws.write(i, j, v, f)
        return ws

    leia = wb.add_worksheet("Leia-me")
    leia.set_column(0, 0, 24, normal)
    leia.set_column(1, 1, 18, normal)
    leia.set_column(2, 2, 100, normal)
    leia.write(0, 0, f"Dados horários do INMET, Paraná, {inicio} a {fim}", titulo)
    linhas = [
        ("Fonte", "INMET, arquivos anuais de dados históricos: https://portal.inmet.gov.br/dadoshistoricos"),
        ("Horário", "O original é UTC. A coluna UTC-3 é o horário de Brasília."),
        ("Célula vazia", "Falha: não houve medição. Nunca significa zero."),
        ("Sinal", "Aponta um valor a conferir. Nada foi alterado nem excluído; um sinal pode ser um evento real."),
        ("Sua decisão", "Na aba Casos suspeitos, preencha as colunas amarelas (Decisão e Observação)."),
        (
            "Aba Casos suspeitos",
            "Cobre de 2007 a 2026. Horas sinalizadas com até 72 h de intervalo formam um único caso.",
        ),
        ("Aba Resumo mensal", "Médias e totais usam só as horas com medição e incluem os valores sinalizados."),
    ]
    for i, (a, b) in enumerate(linhas, 2):
        leia.write(i, 0, a, negrito)
        leia.write(i, 1, b, normal)
    i = len(linhas) + 3
    leia.write_row(i, 0, ["Variável", "Sinal", "Quando aparece"], cab)
    for k, regra in enumerate(REGRAS, i + 1):
        leia.write_row(k, 0, regra, quebra)
    i += len(REGRAS) + 2
    leia.write(i, 0, "Exemplo de decisão", negrito)
    leia.write(i, 1, "Excluir", normal)
    leia.write(i, 2, "Pluviômetro parado; choveu nas três vizinhas.", normal)

    c = casos.assign(decisao="", observacao="")
    c.columns = [
        "Código", "Estação", "Variável", "Sinal", "Início (UTC)", "Fim (UTC)",
        "Horas sinalizadas", "Menor valor", "Maior valor", "Decisão", "Observação",
    ]  # fmt: skip
    ws = tabela(
        "Casos suspeitos", c,
        [normal, normal, normal, normal, data, data, normal, uma, uma, editar, editar],
        [9, 24, 13, 17, 17, 17, 13, 10, 10, 14, 44],
    )  # fmt: skip
    ws.data_validation(1, 9, len(c), 9, {"validate": "list", "source": ["Manter", "Excluir", "Conferir"]})

    recorte = base[base["data_hora_utc"].dt.year.between(inicio, fim)]
    e = recorte.groupby("codigo").agg(
        horas=("data_hora_utc", "size"),
        t=("temp_c", "count"),
        p=("chuva_mm", "count"),
        st=("sinal_temp", lambda s: (s != "").sum()),
        sp=("sinal_chuva", lambda s: (s != "").sum()),
    )
    e = estacoes.merge(e, on="codigo")
    e["t"], e["p"] = e["t"] / e["horas"], e["p"] / e["horas"]
    e = e[["codigo", "estacao", "latitude", "longitude", "altitude_m", "primeiro_ano", "horas", "t", "p", "st", "sp"]]
    e.columns = [
        "Código", "Estação", "Latitude", "Longitude", "Altitude (m)", "Primeiro ano na base", "Horas no período",
        "Horas com temperatura", "Horas com chuva", "Horas com sinal de temperatura", "Horas com sinal de chuva",
    ]  # fmt: skip
    tabela(
        "Estações", e,
        [normal, normal, coord, coord, uma, normal, normal, pct, pct, normal, normal],
        [9, 24, 11, 11, 11, 13, 12, 13, 12, 16, 14],
    )  # fmt: skip

    m = mensal[mensal["mes"].str[:4].astype(int).between(inicio, fim)].copy()
    m.columns = [
        "Código", "Estação", "Mês", "Horas do mês", "Horas com temperatura", "Horas com chuva", "Temp. média (°C)",
        "Temp. mínima (°C)", "Temp. máxima (°C)", "Chuva total (mm)", "Horas com sinal de temperatura",
        "Horas com sinal de chuva",
    ]  # fmt: skip
    tabela(
        "Resumo mensal", m,
        [normal] * 6 + [uma] * 4 + [normal] * 2,
        [9, 24, 10, 10, 13, 12, 12, 12, 12, 12, 16, 14],
    )  # fmt: skip

    d = recorte.assign(data_hora_brasilia=recorte["data_hora_utc"] - pd.Timedelta(hours=3))
    d = d[list(COLUNAS_PLANILHA)].rename(columns=COLUNAS_PLANILHA)
    if len(d) > 1_048_575:
        raise ValueError(f"{len(d)} linhas não cabem em uma aba do Excel; reduza o período")
    d = d.astype(object).where(d.notna(), None)
    tabela(
        f"Dados {inicio}-{fim}", d,
        [normal, normal, data, data] + [uma] * 4 + [normal] + [uma] * 3 + [normal] * 2,
        [9, 22, 17, 17, 12, 12, 12, 10, 10, 10, 11, 10, 17, 17],
    )  # fmt: skip
    wb.close()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pasta", type=Path, default=Path("../processados/inmet_pr"))
    p.add_argument("--inicio", type=int, default=2023)
    p.add_argument("--fim", type=int, default=2025)
    a = p.parse_args()

    base = pd.read_parquet(a.pasta / "inmet_horario.parquet")
    estacoes = pd.read_csv(a.pasta / "estacoes.csv")
    mensal, casos = resumo_mensal(base), casos_suspeitos(base)
    mensal.to_csv(a.pasta / "resumo_mensal.csv", index=False)
    casos.to_csv(a.pasta / "casos_suspeitos.csv", index=False)
    destino = a.pasta / f"inmet_{a.inicio}_{a.fim}.xlsx"
    escrever_planilha(destino, base, estacoes, mensal, casos, a.inicio, a.fim)
    print(f"{len(mensal)} meses de estação, {len(casos)} casos, {destino.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
