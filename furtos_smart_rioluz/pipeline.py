"""
Pipeline: Furtos Smart Rioluz → BigQuery
Lê todos os XLSXs da pasta original/, normaliza colunas e faz upload para BQ.
"""

import os
import re
import pandas as pd
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BQ_PROJECT = os.getenv("BQ_PROJECT", "rj-ssm-dev")
BQ_DATASET = os.getenv("BQ_DATASET", "furtos_rioluz")
BQ_TABLE   = os.getenv("BQ_TABLE", "atendimentos")
BQ_WRITE_DISPOSITION = os.getenv("BQ_WRITE_DISPOSITION", "WRITE_APPEND")  # WRITE_APPEND | WRITE_TRUNCATE

ORIGINAL_DIR = Path(__file__).parent / "original"

# ---------------------------------------------------------------------------
# Mapeamento de colunas → nome canônico
# ---------------------------------------------------------------------------
COLUMN_MAP = {
    # datas / horas
    "data atendimento":               "data_inicial_atendimento",
    "data inicial atendimento":       "data_inicial_atendimento",
    "data conclusão atendimento":     "data_conclusao_atendimento",
    "hora início":                    "hora_inicio",
    "hora fim":                       "hora_fim",
    "hora foto inicial":              "hora_foto_inicial",
    "hora foto final":                "hora_foto_final",
    "duração":                        "duracao",
    "duração (minutos)":              "duracao_minutos",
    "quantidade de atendimentos":     "quantidade_atendimento",
    # localização
    "localização":                    "localizacao",
    "número":                         "numero",
    "bairro":                         "bairro",
    "região":                         "regiao",
    "município":                      "municipio",
    "parque de serviço":              "parque_de_servico",
    "latitude":                       "latitude",
    "longitude":                      "longitude",
    # equipe
    "equipe":                         "equipe",
    "membros":                        "membros",
    "colaborador criação":            "colaborador_criacao",
    "supervisor":                     "supervisor",
    # atendimento
    "atendimento":                    "atendimento",
    "status atendimento":             "status_atendimento",
    "motivo":                         "motivo",
    "solução":                        "solucao",
    "protocolo":                      "protocolo",
    # ocorrência
    "origem da ocorrência":           "origem_da_ocorrencia",
    "origem da solicitação":          "origem_da_ocorrencia",
    "num. ocorrência":                "num_ocorrencia",
    "tipo ocorrência":                "tipo_ocorrencia",
    "tipo de solicitação":            "tipo_ocorrencia",
    "data da reclamação":             "data_da_reclamacao",
    "hora reclamção":                 "hora_reclamcao",
    "prazo de atendimento":           "prazo_de_atendimento",
    "prioridade":                     "prioridade",
    "atraso":                         "atraso",
    # reclamante
    "reclamante":                     "reclamante",
    "medidor":                        "medidor",
    "número do documento":            "numero_do_documento",
    "telefone reclamante":            "telefone_reclamante",
    # materiais / valores
    "materiais":                      "materiais",
    "serviços":                       "servico",
    "serviço":                        "servico",
    "área":                           "area",
    "valor total de materiais":       "valor_total_de_materiais",
    "valor total de serviços":        "valor_total_de_servicos",
    "valor total de atendimentos":    "valor_total_de_atendimentos",
    # equipamentos
    "aparelho":                       "aparelho",
    "veículos":                       "veiculos",
    "obs":                            "obs",
    "número identificação":           "numero_identificacao",
    "nome parque serviço":            "nome_parque_servico",
    "distância (m)":                  "distancia_m",
}


def _normalize_col(col: str) -> str:
    """Lowercase + strip → lookup no mapa, senão snake_case genérico."""
    key = col.strip().lower()
    if key in COLUMN_MAP:
        return COLUMN_MAP[key]
    # fallback: snake_case
    name = re.sub(r"[^a-z0-9]+", "_", key).strip("_")
    return name


def _pick_sheet(sheet_names: list[str]) -> str:
    """Escolhe a sheet de atendimentos; prioriza nomes que contêm 'atendimento'."""
    for name in sheet_names:
        if "atendimento" in name.lower():
            return name
    return sheet_names[0]


def read_file(path: Path) -> pd.DataFrame:
    xl = pd.ExcelFile(path)
    sheet = _pick_sheet(xl.sheet_names)
    df = xl.parse(sheet)
    df.columns = [_normalize_col(c) for c in df.columns]
    df["arquivo_origem"] = path.name
    return df


def load_all() -> pd.DataFrame:
    files = sorted(ORIGINAL_DIR.glob("*.xlsx"))
    # ignora arquivos ocultos do macOS
    files = [f for f in files if not f.name.startswith("._")]
    frames = []
    for f in files:
        print(f"  Lendo {f.name}...")
        frames.append(read_file(f))
    df = pd.concat(frames, ignore_index=True)
    print(f"  Total de linhas: {len(df):,}")
    return df


def clean(df: pd.DataFrame) -> pd.DataFrame:
    # Remove linhas sem ID de atendimento
    if "atendimento" in df.columns:
        df = df.dropna(subset=["atendimento"])
        df["atendimento"] = df["atendimento"].astype(str).str.strip()

    # Converte datas
    for col in ["data_inicial_atendimento", "data_conclusao_atendimento", "data_reclamacao"]:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")

    # Converte numéricos
    for col in ["valor_total_de_materiais", "valor_total_de_servicos", "valor_total_de_atendimentos",
                "duracao_minutos", "quantidade_atendimento", "latitude", "longitude", "distancia_m"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # Remove colunas totalmente vazias
    df = df.dropna(axis=1, how="all")

    return df


def upload_to_bq(df: pd.DataFrame) -> None:
    try:
        from google.cloud import bigquery
    except ImportError:
        raise ImportError("Instale google-cloud-bigquery: pip install google-cloud-bigquery pyarrow")

    table_id = f"{BQ_PROJECT}.{BQ_DATASET}.{BQ_TABLE}"
    print(f"  Enviando para {table_id} ({BQ_WRITE_DISPOSITION})...")

    client = bigquery.Client(project=BQ_PROJECT)

    disposition_map = {
        "WRITE_APPEND":   bigquery.WriteDisposition.WRITE_APPEND,
        "WRITE_TRUNCATE": bigquery.WriteDisposition.WRITE_TRUNCATE,
    }

    job_config = bigquery.LoadJobConfig(
        write_disposition=disposition_map.get(BQ_WRITE_DISPOSITION, bigquery.WriteDisposition.WRITE_APPEND),
        autodetect=True,
    )

    job = client.load_table_from_dataframe(df, table_id, job_config=job_config)
    job.result()
    print(f"  OK — {job.output_rows} linhas carregadas.")


def main():
    print("=== Pipeline Furtos Rioluz ===")
    print("1. Extraindo XLSXs...")
    df = load_all()

    print("2. Limpando e normalizando...")
    df = clean(df)

    print("3. Upload para BigQuery...")
    upload_to_bq(df)

    print("=== Concluído ===")


if __name__ == "__main__":
    main()
