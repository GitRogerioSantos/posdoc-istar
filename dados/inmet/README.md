# INMET, dados horários por estado

Baixa os arquivos anuais do INMET, junta as estações de um estado em uma base única e marca valores suspeitos. Nenhum valor original é alterado ou excluído.

## Como executar

```bash
cd dados/inmet
pip install -r requirements.txt
python baixar.py --inicio 2007 --fim 2026   # cerca de 1,9 GB em ../brutos/inmet
python montar.py --uf PR                    # base sem sinais
python sinalizar.py                         # base final, inmet_horario.parquet
python exportar.py --inicio 2023 --fim 2025 # resumos e planilha Excel
pytest
```

Para outro estado, use `--uf` em `montar.py` e um `--destino` próprio; nos dois scripts seguintes, passe a mesma pasta em `--pasta`.

## Origem

| Item | Descrição |
| --- | --- |
| Fonte | [INMET, dados históricos anuais](https://portal.inmet.gov.br/dadoshistoricos) |
| Obtenção | 24/12/2026 |
| Período | 1º/1/2007 a 30/11/2026 |
| Horário | UTC |
| Ausência | `-9999` até 2018 e campo vazio desde 2019; na base, sempre vazio |
| Procedência | `procedencia.csv`, gerado no download, com data de acesso, data no servidor, tamanho e SHA-256 |
| Termos de uso | Licença de redistribuição não confirmada. Por isso os dados não estão neste repositório |

O INMET informa que os dados automáticos são brutos, sem validação.

## Base final

Uma linha por estação e hora, da primeira à última hora presente nos arquivos. `linha_no_arquivo` é falso quando a hora não existia no original e foi criada para deixar a falha visível.

| Coluna | Unidade |
| --- | --- |
| `chuva_mm` | mm acumulados na hora |
| `temp_c`, `temp_max_c`, `temp_min_c` | °C |
| `orvalho_c`, `orvalho_max_c`, `orvalho_min_c` | °C |
| `umidade_pct`, `umidade_max_pct`, `umidade_min_pct` | % |
| `pressao_hpa`, `pressao_max_hpa`, `pressao_min_hpa` | hPa, no nível da estação |
| `radiacao_kj_m2` | kJ/m² |
| `vento_ms`, `vento_rajada_ms`, `vento_dir_graus` | m/s e graus |

As coordenadas de algumas estações mudam entre os arquivos anuais. `estacoes.csv` traz as do ano mais recente e `arquivos_lidos.csv`, as de cada ano.

## Sinais

`sinal_temp`, `sinal_chuva` e `sinal_outras` trazem os códigos abaixo, separados por `|`. Um sinal pede conferência; pode ser um evento real. Os limites são um ponto de partida e ficam no início de `sinalizar.py`.

| Sinal | Temperatura | Chuva |
| --- | --- | --- |
| `LIMITE` | Fora de -12 a 45 °C | Negativa ou acima de 100 mm em uma hora |
| `SALTO` | Mudança acima de 10 °C em uma hora | |
| `REPETIDO` | Mesmo valor por 12 horas ou mais | Mesmo valor, de 1 mm ou mais, por 4 horas ou mais |
| `INCOERENTE` | Fora da máxima e da mínima da hora, ou abaixo do ponto de orvalho | |
| `VIZINHAS` | Desvio em relação à mediana das três estações mais próximas acima de 8 °C e de 6 desvios robustos do normal da estação no mês e na hora | |
| `ZERO_SUSPEITO` | | Trinta dias com soma zero enquanto a mediana das três vizinhas somou 60 mm ou mais |

`sinal_outras` traz `LIMITE_<coluna>` para as demais variáveis. As três vizinhas são as mais próximas com dado naquela hora, dentro do mesmo estado, e podem estar longe quando há muitas falhas.
