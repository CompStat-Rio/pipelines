"""
Pipeline: Furto de Semáforos — SIGOM → BigQuery
Extração via Selenium (headless) + processamento + BigQuery + backup Drive
"""
import glob
import io
import logging
import os
import re
import shutil
import sys
import time
import unicodedata
import pandas as pd
from datetime import date
from dotenv import load_dotenv
import google.auth
from google.cloud import bigquery
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

# ── Configurações ─────────────────────────────────────────────────────────────
PASTA_PROJETO = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(PASTA_PROJETO, '.env'))

SIGOM_URL   = os.environ['SIGOM_URL']
SIGOM_EMAIL = os.environ['SIGOM_EMAIL']
SIGOM_SENHA = os.environ['SIGOM_SENHA']

PROJECT_ID      = os.environ['BQ_PROJECT_ID']
DATASET_ID      = os.environ['BQ_DATASET_ID']
TABLE_ID        = os.environ['BQ_TABLE_ID']
CREDENCIAL_JSON = os.path.join(PASTA_PROJETO, os.environ['BQ_CREDENCIAL_JSON'])
TABELA_BQ       = f'{PROJECT_ID}.{DATASET_ID}.{TABLE_ID}'
DRIVE_FOLDER_ID = os.environ['DRIVE_FOLDER_ID']

PASTA_DATA_SRC     = os.path.join(PASTA_PROJETO, 'data_src_sigom')
PASTA_OUTPUT       = os.path.join(PASTA_PROJETO, 'output_pipeline')
PASTA_DOWNLOAD_TMP = os.path.join(PASTA_PROJETO, '_download_tmp')

DATA_INICIO = '15/07/2022'
DATA_FIM    = date.today().strftime('%d/%m/%Y')
NOME_ARQUIVO = f'Sigom_Consulta_Chamados_Furto_{date.today().strftime("%d%m%Y")}.xlsx'

_home = os.path.expanduser('~')
PASTAS_MONITORADAS = [
    PASTA_DOWNLOAD_TMP,
    os.path.join(_home, 'Downloads'),
    os.path.join(_home, 'Transferências'),
]

# ── Google Drive ──────────────────────────────────────────────────────────────
_SCOPES = ['https://www.googleapis.com/auth/drive',
           'https://www.googleapis.com/auth/cloud-platform']
if os.getenv('GOOGLE_APPLICATION_CREDENTIALS'):
    _drive_creds, _ = google.auth.default(scopes=_SCOPES)
else:
    _drive_creds = service_account.Credentials.from_service_account_file(
        CREDENCIAL_JSON, scopes=_SCOPES)
drive_service = build('drive', 'v3', credentials=_drive_creds)

def _get_or_create_subfolder(nome):
    res = drive_service.files().list(
        q=f"name='{nome}' and mimeType='application/vnd.google-apps.folder' and '{DRIVE_FOLDER_ID}' in parents and trashed=false",
        supportsAllDrives=True, includeItemsFromAllDrives=True,
        fields='files(id)',
    ).execute()
    if res['files']:
        return res['files'][0]['id']
    meta = {'name': nome, 'mimeType': 'application/vnd.google-apps.folder', 'parents': [DRIVE_FOLDER_ID]}
    return drive_service.files().create(body=meta, supportsAllDrives=True, fields='id').execute()['id']

def drive_upload(caminho_local, subfolder):
    folder_id = _get_or_create_subfolder(subfolder)
    nome = os.path.basename(caminho_local)
    mime = ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            if nome.endswith('.xlsx') else 'text/csv')
    res = drive_service.files().list(
        q=f"name='{nome}' and '{folder_id}' in parents and trashed=false",
        supportsAllDrives=True, includeItemsFromAllDrives=True,
        fields='files(id)',
    ).execute()
    media = MediaFileUpload(caminho_local, mimetype=mime, resumable=True)
    if res['files']:
        drive_service.files().update(
            fileId=res['files'][0]['id'], media_body=media, supportsAllDrives=True
        ).execute()
        log.info('Drive [UP] atualizado: %s/%s', subfolder, nome)
    else:
        meta = {'name': nome, 'parents': [folder_id]}
        drive_service.files().create(
            body=meta, media_body=media, supportsAllDrives=True, fields='id'
        ).execute()
        log.info('Drive [UP] criado: %s/%s', subfolder, nome)

# ── Extração Selenium ─────────────────────────────────────────────────────────
def _snapshot_mtimes():
    estado = {}
    for pasta in PASTAS_MONITORADAS:
        for f in glob.glob(os.path.join(pasta, '*.xlsx')) + glob.glob(os.path.join(pasta, '*.xls')):
            try:
                estado[f] = os.path.getmtime(f)
            except OSError:
                pass
    return estado

def _arquivos_completos_novos(antes, t_ref):
    resultado = []
    for pasta in PASTAS_MONITORADAS:
        for f in glob.glob(os.path.join(pasta, '*.xlsx')) + glob.glob(os.path.join(pasta, '*.xls')):
            if f.endswith('.crdownload') or f.endswith('.tmp'):
                continue
            try:
                mtime = os.path.getmtime(f)
            except OSError:
                continue
            if mtime >= t_ref or f not in antes or mtime > antes[f]:
                resultado.append(f)
    return resultado

def extrair_sigom():
    os.makedirs(PASTA_DOWNLOAD_TMP, exist_ok=True)

    download_dir = os.path.abspath(PASTA_DOWNLOAD_TMP)
    options = Options()
    options.add_argument('--headless=new')
    options.add_argument('--no-sandbox')
    options.add_argument('--disable-dev-shm-usage')
    options.add_argument('--disable-gpu')
    options.add_argument('--disable-extensions')
    options.add_argument('--disable-background-networking')
    options.add_experimental_option('prefs', {
        'download.default_directory': download_dir,
        'download.prompt_for_download': False,
        'download.directory_upgrade': True,
        'safebrowsing.enabled': False,
    })

    driver = webdriver.Chrome(
        service=Service(ChromeDriverManager().install()),
        options=options,
    )
    driver.set_page_load_timeout(30)
    driver.execute_cdp_cmd('Page.setDownloadBehavior', {
        'behavior'    : 'allow',
        'downloadPath': download_dir,
    })
    wait = WebDriverWait(driver, 60)

    def set_date_input(element, valor):
        dd, mm, aaaa = valor.split('/')
        driver.execute_script("arguments[0].value = arguments[1];", element, f'{aaaa}-{mm}-{dd}')

    destino = None
    try:
        log.info('[1/6] Acessando %s', SIGOM_URL)
        driver.get(SIGOM_URL)
        time.sleep(3)

        try:
            campo = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located(
                    (By.CSS_SELECTOR, 'input[type="email"], input[name="email"]')
                )
            )
            campo.clear()
            campo.send_keys(SIGOM_EMAIL)
            driver.find_element(By.CSS_SELECTOR, 'input[type="password"], input[name="password"]').send_keys(SIGOM_SENHA)
            driver.find_element(By.CSS_SELECTOR, 'button[type="submit"]').click()
            log.info('[2/6] Login realizado.')
            time.sleep(5)
        except Exception:
            log.info('[2/6] Sem tela de login — continuando.')

        wait.until(EC.element_to_be_clickable(
            (By.XPATH, '//*[contains(text(),"Chamados por Furto")]')
        )).click()
        log.info('[3/6] Navegando para "Chamados por Furto".')
        time.sleep(4)

        campos_data = WebDriverWait(driver, 20).until(
            EC.presence_of_all_elements_located((By.CSS_SELECTOR, 'input[type="date"]'))
        )
        set_date_input(campos_data[0], DATA_INICIO)
        set_date_input(campos_data[1], DATA_FIM)
        log.info('[4/6] Periodo: %s -> %s', DATA_INICIO, DATA_FIM)

        wait.until(EC.element_to_be_clickable(
            (By.XPATH, '//button[contains(translate(text(),"abcdefghijklmnopqrstuvwxyz","ABCDEFGHIJKLMNOPQRSTUVWXYZ"),"CONSULTAR")]')
        )).click()
        log.info('[5/6] Consultando... aguardando 20s.')
        time.sleep(20)

        antes    = _snapshot_mtimes()
        t_clique = time.time()

        botao_excel = None
        for by, sel in [
            (By.XPATH, '//*[self::button or self::a][contains(translate(normalize-space(.),"abcdefghijklmnopqrstuvwxyz","ABCDEFGHIJKLMNOPQRSTUVWXYZ"),"EXCEL")]'),
            (By.XPATH, '//*[contains(translate(normalize-space(.),"abcdefghijklmnopqrstuvwxyz","ABCDEFGHIJKLMNOPQRSTUVWXYZ"),"EXCEL")]'),
            (By.XPATH, '//*[contains(translate(normalize-space(.),"abcdefghijklmnopqrstuvwxyz","ABCDEFGHIJKLMNOPQRSTUVWXYZ"),"GERAR")]'),
        ]:
            try:
                botao_excel = WebDriverWait(driver, 5).until(EC.element_to_be_clickable((by, sel)))
                log.info('[6/6] Botao encontrado: "%s"', botao_excel.text.strip())
                break
            except Exception:
                continue

        if botao_excel is None:
            raise Exception('[6/6] Botao Excel nao encontrado.')

        botao_excel.click()
        log.info('[6/6] Download iniciado... aguardando ate 120s.')

        arquivo_baixado = None
        for i in range(120):
            time.sleep(1)
            encontrados = _arquivos_completos_novos(antes, t_clique)
            if encontrados:
                arquivo_baixado = max(encontrados, key=os.path.getmtime)
                log.info('  Concluido (%ds): %s', i + 1, arquivo_baixado)
                break

        if not arquivo_baixado:
            # Log de diagnóstico: mostrar o que existe nas pastas monitoradas e home
            for pasta in PASTAS_MONITORADAS + [os.path.expanduser('~'), '/tmp']:
                try:
                    arquivos = os.listdir(pasta)
                    log.info('  DIR %s: %s', pasta, arquivos)
                except Exception as e:
                    log.info('  DIR %s: erro - %s', pasta, e)
            raise FileNotFoundError('Download nao concluido em 120 segundos.')

        os.makedirs(PASTA_DATA_SRC, exist_ok=True)
        ext     = os.path.splitext(arquivo_baixado)[1]
        destino = os.path.join(PASTA_DATA_SRC, os.path.splitext(NOME_ARQUIVO)[0] + ext)
        shutil.move(arquivo_baixado, destino)
        log.info('Arquivo salvo: %s', destino)

    finally:
        driver.quit()
        if os.path.isdir(PASTA_DOWNLOAD_TMP) and not os.listdir(PASTA_DOWNLOAD_TMP):
            os.rmdir(PASTA_DOWNLOAD_TMP)

    return destino

# ── Processamento ─────────────────────────────────────────────────────────────
def processar(arquivo_xlsx):
    log.info('Lendo %s', arquivo_xlsx)
    df = pd.read_excel(arquivo_xlsx, header=0, dtype=str)
    log.info('Linhas lidas: %d', len(df))

    df = df.rename(columns={
        'Cadastro'              : 'data_hora_cadastro',
        'Origem'                : 'origem',
        'Chamado 1746'          : 'chamado_problema',
        'Problema/Serviço'      : 'problema',
        'Problema'              : 'problema',
        'Interseção'            : 'intersecao',
        'Código do controlador' : 'id_controlador',
        'CTRL'                  : 'id_controlador',
        'Int.Prioritária?'      : 'prioritaria',
        'Bairro'                : 'bairro',
        'Latitude'              : 'latitude',
        'Lat'                   : 'latitude',
        'Longitude'             : 'longitude',
        'Long'                  : 'longitude',
        'Ações'                 : 'acoes',
    })

    df['data_hora_cadastro'] = pd.to_datetime(df['data_hora_cadastro'], dayfirst=True, errors='coerce')
    df['latitude']  = df['latitude'].str.replace(',', '.', regex=False).astype(float, errors='ignore')
    df['longitude'] = df['longitude'].str.replace(',', '.', regex=False).astype(float, errors='ignore')

    DIAS_PT  = {0:'Segunda-feira',1:'Terça-feira',2:'Quarta-feira',3:'Quinta-feira',4:'Sexta-feira',5:'Sábado',6:'Domingo'}
    MESES_PT = {1:'Janeiro',2:'Fevereiro',3:'Março',4:'Abril',5:'Maio',6:'Junho',7:'Julho',8:'Agosto',9:'Setembro',10:'Outubro',11:'Novembro',12:'Dezembro'}

    dt = df['data_hora_cadastro']
    df['data_cadastro']   = dt.dt.date
    df['hora_cadastro']   = dt.dt.strftime('%H:%M:%S')
    df['faixa_hora']      = dt.dt.strftime('%H').astype('Int64')
    df['id_dia_semana']   = dt.dt.day_of_week + 1
    df['dia_semana']      = dt.dt.day_of_week.map(DIAS_PT)
    df['id_mes_cadastro'] = dt.dt.month.astype('Int64')
    df['mes_cadastro']    = dt.dt.month.map(MESES_PT)
    df['ano_cadastro']    = dt.dt.year.astype('Int64')

    # Sanitiza nomes de colunas restantes para BigQuery
    def _bq_col(name):
        name = unicodedata.normalize('NFKD', str(name)).encode('ascii', 'ignore').decode()
        return re.sub(r'\W+', '_', name).strip('_').lower() or 'col'
    df.columns = [_bq_col(c) for c in df.columns]

    df = df.reset_index(drop=True)
    df.insert(0, 'id_cadastro', df.index + 1)

    def make_wkt(row):
        try:
            lat, lon = float(row['latitude']), float(row['longitude'])
            if pd.notna(lat) and pd.notna(lon):
                return f'POINT({lon} {lat})'
        except (ValueError, TypeError):
            pass
        return None

    df['geometry'] = df.apply(make_wkt, axis=1)
    log.info('Shape final: %s', df.shape)
    return df

# ── BigQuery ──────────────────────────────────────────────────────────────────
def carregar_bigquery(df):
    if os.getenv('GOOGLE_APPLICATION_CREDENTIALS'):
        credentials, _ = google.auth.default(
            scopes=['https://www.googleapis.com/auth/cloud-platform'])
    else:
        credentials = service_account.Credentials.from_service_account_file(
            CREDENCIAL_JSON, scopes=['https://www.googleapis.com/auth/cloud-platform'])
    client = bigquery.Client(project=PROJECT_ID, credentials=credentials)
    schema = [
        bigquery.SchemaField('id_cadastro',        'INTEGER'),
        bigquery.SchemaField('data_hora_cadastro', 'TIMESTAMP'),
        bigquery.SchemaField('origem',             'STRING'),
        bigquery.SchemaField('chamado_problema',   'STRING'),
        bigquery.SchemaField('problema',           'STRING'),
        bigquery.SchemaField('intersecao',         'STRING'),
        bigquery.SchemaField('id_controlador',     'STRING'),
        bigquery.SchemaField('bairro',             'STRING'),
        bigquery.SchemaField('latitude',           'FLOAT'),
        bigquery.SchemaField('longitude',          'FLOAT'),
        bigquery.SchemaField('data_cadastro',      'DATE'),
        bigquery.SchemaField('hora_cadastro',      'STRING'),
        bigquery.SchemaField('faixa_hora',         'INTEGER'),
        bigquery.SchemaField('id_dia_semana',      'INTEGER'),
        bigquery.SchemaField('dia_semana',         'STRING'),
        bigquery.SchemaField('id_mes_cadastro',    'INTEGER'),
        bigquery.SchemaField('mes_cadastro',       'STRING'),
        bigquery.SchemaField('ano_cadastro',       'INTEGER'),
        bigquery.SchemaField('geometry',           'STRING'),
    ]
    job_config = bigquery.LoadJobConfig(
        schema=schema,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )
    job = client.load_table_from_dataframe(df, TABELA_BQ, job_config=job_config)
    job.result()
    tabela = client.get_table(TABELA_BQ)
    log.info('Tabela atualizada: %s — %d linhas', TABELA_BQ, tabela.num_rows)

# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    log.info('=== Pipeline Furtos de Semaforos iniciada ===')

    # 1. Extração
    xlsx = extrair_sigom()
    drive_upload(xlsx, 'data_src_sigom')

    # 2. Processamento
    df = processar(xlsx)

    # 3. CSV local
    os.makedirs(PASTA_OUTPUT, exist_ok=True)
    csv_path = os.path.join(PASTA_OUTPUT, f'chamados_furtos_{date.today().strftime("%d%m%Y")}.csv')
    df.to_csv(csv_path, index=False, encoding='utf-8-sig')
    log.info('CSV salvo: %s', csv_path)

    # 4. BigQuery
    carregar_bigquery(df)

    # 5. Backup Drive
    drive_upload(csv_path, 'output_pipeline')

    log.info('=== Pipeline concluida com sucesso ===')

if __name__ == '__main__':
    main()
