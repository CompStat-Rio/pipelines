"""Espia o andamento da coleta do ROWEB sem interferir nela.

Copia o CSV antes de ler (o Excel travaria o arquivo e um salvamento acidental
apagaria linhas gravadas depois da abertura). Uso:

    python espiar_dinamica.py            # resumo de todos os dias
    python espiar_dinamica.py 2026-03-15 # detalhe de um dia
"""
import glob, os, shutil, sys, tempfile
import pandas as pd

PASTA = "scrap_output_dynamic"

def ler(caminho):
    tmp = os.path.join(tempfile.gettempdir(), "_espia_" + os.path.basename(caminho))
    shutil.copy2(caminho, tmp)
    return pd.read_csv(tmp, sep=";", encoding="utf-8-sig", dtype=str)

arquivos = sorted(glob.glob(os.path.join(PASTA, "scrap_dinamica_*.csv")))
if not arquivos:
    sys.exit(f"nenhum CSV em {PASTA}/ ainda")

if len(sys.argv) > 1:
    alvo = [a for a in arquivos if sys.argv[1] in a]
    if not alvo:
        sys.exit(f"nenhum arquivo com {sys.argv[1]!r}")
    df = ler(alvo[0])
    print(f"{alvo[0]}: {len(df)} linhas, colunas: {list(df.columns)}\n")
    for _, r in df.tail(3).iterrows():
        print("-" * 60)
        for c in df.columns:
            v = str(r[c]).replace("\n", " | ")
            print(f"  {c:22}: {v[:110]}")
    sys.exit()

print(f"{'arquivo':52} {'linhas':>7} {'erros':>6}  done")
total = 0
for a in arquivos:
    df = ler(a)
    erros = df["erro_coleta"].notna().sum() if "erro_coleta" in df.columns else 0
    total += len(df)
    done = "sim" if os.path.exists(a + ".done") else "-"
    print(f"{os.path.basename(a):52} {len(df):>7} {erros:>6}  {done}")
print(f"{'TOTAL':52} {total:>7}")
